"""读写 Zotero 题录、全文和附件关系，生成来源页并核验受控的条目变更。"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any
import urllib.parse

from researcher.extensions.zotero.client import ZoteroClient, ZoteroNotFoundError
from researcher.paths import local_input, wiki_path
from researcher.transport import ServiceConfigurationError
from researcher.wiki.frontmatter import clean as clean_wiki_value
from researcher.wiki.notes import atomic_write, slug as note_slug
from researcher.wiki.query import list_sources

if TYPE_CHECKING:
    from researcher.extensions.zotero.bindings import Bindings


KEY_RE = re.compile(r"^[A-Z0-9]{8}$")
DOI_RE = re.compile(r"(?:doi:\s*|https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/[-._;()/:<>a-z0-9]+)", re.I)


def zotero_text(value: object) -> str:
    """保留 Zotero 里的非空字面值，包括 wiki 清洗时视为空值的 pending 和 n/a。"""
    return str(value or "").strip()


def normalize_key(value: object) -> str:
    return re.sub(r"\s+", "", zotero_text(value)).upper()


def normalize_doi(value: object) -> str:
    text = zotero_text(value).lower()
    text = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", text)
    text = text.split("?", 1)[0].rstrip(".,;:)]}>\"'")
    match = DOI_RE.search(text)
    return match.group(1).lower().rstrip(".,;:)]}>\"'") if match else ""


def normalize_arxiv(value: object) -> str:
    text = zotero_text(value).lower().replace("arxiv:", "").strip()
    return re.sub(r"v\d+$", "", text)


def normalize_pmid(value: object) -> str:
    return "".join(re.findall(r"\d", zotero_text(value)))


def normalize_isbn(value: object) -> str:
    text = re.sub(r"[^0-9Xx]", "", zotero_text(value)).upper()
    if len(text) == 10:
        total = sum((10 - i) * (10 if char == "X" else int(char)) for i, char in enumerate(text))
        return text if total % 11 == 0 else ""
    if len(text) == 13 and text.isdigit():
        total = sum(int(char) * (1 if i % 2 == 0 else 3) for i, char in enumerate(text))
        return text if total % 10 == 0 else ""
    return ""


def normalize_issn(value: object) -> str:
    text = re.sub(r"[^0-9Xx]", "", zotero_text(value)).upper()
    if len(text) != 8:
        return ""
    total = sum((8 - i) * int(char) for i, char in enumerate(text[:7]))
    check = (11 - total % 11) % 11
    expected = "X" if check == 10 else str(check)
    return f"{text[:4]}-{text[4:7]}{text[7]}" if text[7] == expected else ""


def normalize_issns(value: object) -> list[str]:
    parts = re.split(r"[;,|]", zotero_text(value))
    return sorted({issn for part in parts if (issn := normalize_issn(part))})


def normalize_title(value: object) -> str:
    text = zotero_text(value).casefold()
    text = re.sub(r"[\W_]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def issue_row(status: str, issue: str, source: dict | None = None, **extra) -> dict:
    result = {"status": status, "issue": issue}
    if source:
        result.update({"file": source["file"], "source_id": source["id"], "title": source["title"], "identifiers": source["identifiers"]})
    result.update(extra)
    return result


def operation_result(
    action: str,
    scope: str,
    success: bool,
    dry_run: bool = False,
    consistent: bool | None = None,
    items: list | None = None,
    conflicts: list | None = None,
    errors: list | None = None,
    stats: dict | None = None,
) -> dict:
    return {
        "success": success, "action": action, "dry_run": dry_run, "snapshot_at": now(),
        "scope": scope, "consistent": consistent, "stats": stats or {}, "items": items or [],
        "conflicts": conflicts or [], "errors": errors or [], "report_path": None,
    }


def quote(value: object) -> str:
    text = str(value or "").replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def item_kind(item_type: str | None, existing: str = "") -> str | None:
    """保留来源页已经核实的细分类型。"""
    compatible = {
        "journalArticle": {"paper", "review", "meta-analysis"},
        "dataset": {"dataset"},
        "report": {"report", "lecture-notes", "dataset"},
        "manuscript": {"paper", "review", "meta-analysis", "preprint", "lecture-notes", "report", "thesis"},
    }
    if existing in compatible.get(item_type, set()):
        return existing
    mapping = {
        "journalArticle": "paper",
        "dataset": "dataset",
        "preprint": "preprint",
        "book": "book",
        "bookSection": "book-chapter",
        "conferencePaper": "paper",
        "thesis": "thesis",
        "report": "report",
    }
    return mapping.get(item_type or "")


def item_year(raw: object) -> str | None:
    match = re.search(r"\d{4}", str(raw or ""))
    return match.group(0) if match else None


def bibliographic_type(value: object) -> bool:
    """只接受符合 Zotero 类型命名的书目项，排除附件、笔记与批注。"""
    return (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", value) is not None
        and value.casefold() not in {"attachment", "note", "annotation"}
    )


def item_version(item: dict) -> int | None:
    """只使用明确的正整数版本。内外层同时提供时必须一致。"""
    versions = [
        row["version"] for row in (item, item.get("data"))
        if isinstance(row, dict) and "version" in row
    ]
    if not versions or any(type(v) is not int or v <= 0 or v != versions[0] for v in versions):
        return None
    return versions[0]


def check_item(item: object, key: str) -> tuple[dict, list[str]]:
    """首次读取和写后回读均核对外层键、数据键和顶层书目身份。"""
    if not isinstance(item, dict):
        return {}, ["key"]
    data = item.get("data", item)
    if not isinstance(data, dict):
        return {}, ["data"]
    issues = []
    keys = [normalize_key(obj["key"]) for obj in (item, data) if "key" in obj]
    if not keys or any(value != key for value in keys):
        issues.append("key")
    item_type = data.get("itemType")
    if not bibliographic_type(item_type):
        issues.append("itemType")
    if item.get("parentItem") or data.get("parentItem"):
        issues.append("parentItem")
    if item.get("deleted") or data.get("deleted"):
        issues.append("deleted")
    return data, issues


def check_attachment(item: object, key: str) -> tuple[dict, str | None]:
    """只接受键与请求一致、未删除且父项信息自洽的附件。"""
    data = item.get("data", item) if isinstance(item, dict) else None
    keys = [obj["key"] for obj in (item, data) if isinstance(obj, dict) and "key" in obj]
    if not isinstance(data, dict) or not keys or any(value != key for value in keys):
        return {}, "Zotero 返回的附件标识不符"
    if (data.get("itemType") != "attachment" or ("itemType" in item and item["itemType"] != "attachment")
            or item.get("deleted") or data.get("deleted")):
        return {}, f"not a Zotero attachment: {key}"
    if "parentItem" in item and item["parentItem"] != data.get("parentItem", False):
        return {}, "Zotero 返回的附件父项信息不一致"
    return data, None


def is_top_level(item: dict) -> bool:
    data = item.get("data", item) if isinstance(item, dict) else {}
    return bool(data) and data.get("itemType") not in {"attachment", "note", "annotation"} and not data.get("deleted")


def zotero_record(item: dict) -> dict:
    data = item.get("data", item)
    doi = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", str(data.get("DOI") or "").strip(), flags=re.I).lower().rstrip(".,;:)]}")
    return {
        "key": str(item.get("key") or data.get("key") or "").upper(),
        "version": item.get("version", data.get("version")),
        "data": data,
        "title": str(data.get("title") or "").strip(),
        "citekey": str(data.get("citationKey") or data.get("citekey") or "").strip(),
        "tags": data.get("tags") or [],
        "identifiers": {
            "doi": doi,
            "arxiv": re.sub(r"v\d+$", "", str(data.get("arXiv") or "").replace("arXiv:", "").strip().lower()),
            "pmid": "".join(re.findall(r"\d", str(data.get("PMID") or ""))),
            "isbn": re.sub(r"[^0-9Xx]", "", str(data.get("ISBN") or "")).upper(),
            "citekey": str(data.get("citationKey") or data.get("citekey") or "").strip(),
        },
    }


class ZoteroItems:
    def __init__(self, root: Path, client: ZoteroClient):
        self.root = root
        self.client = client
        self.sources_dir = root / "sources"

    def zotero_item(self, item_key: str, strict: bool = False, *, verify_binding: bool = False) -> dict | None:
        """读取顶层书目。发布前核对已有绑定时，只有 GET 404 能证明条目缺失。"""
        if not re.fullmatch(r"[A-Za-z0-9]{8}", item_key):
            raise ValueError("Zotero item key 必须为 8 位字母或数字")
        path = f"/items/{item_key}"
        try:
            item = self.client.zotero_web_get(path)
        except ZoteroNotFoundError:
            return None
        except ServiceConfigurationError:
            raise
        except RuntimeError as exc:
            if verify_binding or (strict and not str(exc).startswith("Zotero Web API GET failed: HTTP 404:")):
                raise
            return None
        if item == {} and not verify_binding:
            return None
        # 规范化只保留书目字段，先检查响应外层和 data 内的键、归属及删除标记。
        data, issues = check_item(item, item_key.upper())
        if not issues:
            return zotero_record(item)
        ignored_child = "key" not in issues and data.get("itemType") in ("attachment", "note", "annotation")
        if verify_binding or (strict and not ignored_child):
            raise RuntimeError("Zotero 响应未能确认同一顶层书目条目")
        return None

    def zotero_inventory(self, collection_key: str | None = None) -> tuple[list[dict], dict]:
        """通过 Zotero Web API 分页读取全部顶层书目。"""
        if collection_key and not re.fullmatch(r"[A-Za-z0-9]{8}", collection_key):
            raise ValueError("Zotero collection key 必须为 8 位字母或数字")
        base_path = f"/collections/{collection_key}/items/top" if collection_key else "/items/top"
        try:
            records: list[dict] = []
            excluded = {"attachment": 0, "note": 0, "annotation": 0, "deleted": 0}
            total = 0
            for payload, total in self.client.inventory_pages(base_path):
                for item in payload:
                    data = item.get("data", item)
                    reason = "deleted" if data.get("deleted") else data.get("itemType")
                    if reason in excluded:
                        excluded[reason] += 1
                    elif is_top_level(item):
                        records.append(zotero_record(item))
            return records, {
                "zotero_access": "web", "zotero_total": len(records), "zotero_api_total": total,
                "zotero_excluded": excluded, "collection_key": collection_key,
            }
        except (OSError, ValueError, TypeError, AttributeError):
            raise RuntimeError("Zotero inventory blocked: invalid response") from None

    def zotero_create_item(self, payload: dict) -> dict:
        """创建顶层书目并返回真实 item key，不在此处吞掉部分失败信息。"""
        response = self.client.zotero_web_post("/items", [payload])
        if isinstance(response, dict):
            for result_field in ("success", "successful"):
                results = response.get(result_field)
                if not isinstance(results, dict):
                    continue
                created = results.get("0") or next(iter(results.values()), None)
                key = created.get("key") if isinstance(created, dict) else created
                if isinstance(key, str) and re.fullmatch(r"[23456789ABCDEFGHIJKLMNPQRSTUVWXYZ]{8}", key):
                    return {"key": key, "response": response}
            key = response.get("key")
            if isinstance(key, str) and re.fullmatch(r"[23456789ABCDEFGHIJKLMNPQRSTUVWXYZ]{8}", key):
                return {"key": key, "response": response}
            failures = response.get("failed")
            if failures:
                invalid = any(isinstance(row, dict) and row.get("message") == "Invalid field"
                              for row in failures.values()) if isinstance(failures, dict) else False
                detail = "Invalid field" if invalid else "request rejected"
                raise RuntimeError(f"Zotero item creation failed: {detail}")
        raise RuntimeError("Zotero item creation returned no item key or successful result")

    def zotero_add_tag(self, item_key: str, tag: str) -> dict:
        """只添加缺失 wiki 标签，保留 Zotero 中其他标签。"""
        current = self.zotero_item(item_key)
        if not current:
            raise RuntimeError(f"invalid Zotero item key: {item_key}")
        version = item_version(current)
        if version is None:
            raise RuntimeError("Zotero 条目版本号缺失、无效或不一致，无法更新标签")
        data = dict(current["data"])
        tags = list(data.get("tags") or [])
        if tag not in {str(row.get("tag") if isinstance(row, dict) else row) for row in tags}:
            tags.append({"tag": tag})
        data["tags"] = tags
        return self.client.zotero_web_put(f"/items/{urllib.parse.quote(item_key)}", data, version=version)

    def pdf(self, item_key: str) -> dict | None:
        try:
            children = self.client.zotero_web_get(f"/items/{urllib.parse.quote(item_key)}/children")
        except RuntimeError:
            return None
        for child in children:
            data = child.get("data", child)
            if data.get("itemType") == "attachment" and "pdf" in str(data.get("contentType", "")).lower():
                return {"key": child.get("key") or data.get("key"), "title": data.get("title") or "PDF"}
        return None

    def text(self, attachment_key: str, slug: str, dry_run: bool = False) -> tuple[str | None, int | None]:
        try:
            data = self.client.zotero_web_get(f"/items/{urllib.parse.quote(attachment_key)}/fulltext")
        except RuntimeError:
            return None, None
        content = data.get("content", "") if isinstance(data, dict) else ""
        if not content:
            return None, 0
        rel = f"raw/{slug}-zotero-fulltext.txt"
        if not dry_run:
            path = wiki_path(self.root, rel, "raw")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return rel, len(content)

    def add(
        self,
        item_key: str,
        slug: str | None = None,
        title: str | None = None,
        note_title: str | None = None,
        fulltext: bool = True,
        overwrite: bool = False,
        dry_run: bool = False,
    ) -> dict:
        """将单个 Zotero 条目写入来源页。"""
        item = self.zotero_item(item_key)
        if not item:
            return {"success": False, "error": f"Zotero Web API item unavailable: {item_key}"}
        data = item.get("data", item)
        if not data or data.get("itemType") in {"attachment", "note"}:
            return {"success": False, "error": f"not a top-level Zotero item: {item_key}"}
        item_type = item_kind(data.get("itemType"))
        if item_type is None:
            return {
                "success": False,
                "error": f"unsupported Zotero item type: {data.get('itemType') or 'unknown'}",
                "code": "unsupported-zotero-item-type",
            }

        zotero_key = item.get("key") or data.get("key") or item_key
        existing = next((s for s in list_sources(self.root) if s.get("zotero_item_key") == zotero_key), None)
        if existing and not overwrite:
            return {
                "success": False,
                "error": "zotero item already has a source",
                "file": f"sources/{existing['file']}",
                "source_id": existing["id"],
                "zotero_item_key": zotero_key,
            }
        paper_title = title or data.get("title") or note_title or zotero_key
        year = item_year(data.get("date"))
        creators = self.names(data.get("creators", []))
        first_creator = self.family(creators[0]) if creators else "source"
        page_slug = slug or note_slug(f"{first_creator}-{year or 'n-d'}-{paper_title}")
        source_id = f"source.{page_slug}"
        if not page_slug or "/" in page_slug or "\\" in page_slug:
            raise ValueError("来源页文件名必须为单一名称")
        path = wiki_path(self.root, self.sources_dir / f"{page_slug}.md", "sources")
        if path.exists() and not overwrite:
            return {
                "success": False,
                "error": "source already exists",
                "file": path.relative_to(self.root).as_posix(),
                "source_id": source_id,
            }

        citekey = clean_wiki_value(data.get("citationKey")) or None
        doi = clean_wiki_value(data.get("DOI")) or None
        attachment = self.pdf(zotero_key)
        raw_path = None
        fulltext_chars = None
        if fulltext and attachment:
            raw_path, fulltext_chars = self.text(attachment["key"], page_slug, dry_run=dry_run)

        content = self.source(
            source_id=source_id,
            page_title=paper_title,
            paper_title=paper_title,
            alias_titles=[value for value in (self.note(creators, year, paper_title), note_title) if value and value != paper_title],
            item_key=zotero_key,
            citekey=citekey,
            attachment=attachment,
            item_type=item_type,
            doi=doi,
            raw_path=raw_path,
            creators=creators,
            year=year,
            publication=data.get("publicationTitle") or data.get("bookTitle"),
            volume=data.get("volume"),
            issue=data.get("issue"),
            pages=data.get("pages"),
            abstract=data.get("abstractNote"),
            url=data.get("url"),
        )

        if not dry_run:
            self.sources_dir.mkdir(parents=True, exist_ok=True)
            if overwrite and path.exists():
                atomic_write(self.root, path, content)
            else:
                with path.open("x", encoding="utf-8") as page:
                    page.write(content)

        return {
            "success": True,
            "dry_run": dry_run,
            "file": path.relative_to(self.root).as_posix(),
            "source_id": source_id,
            "title": paper_title,
            "zotero_item_key": zotero_key,
            "zotero_citekey": citekey,
            "zotero_attachment_key": attachment["key"] if attachment else None,
            "raw_path": raw_path,
            "fulltext_chars": fulltext_chars,
        }

    def names(self, creators: list[dict]) -> list[str]:
        names: list[str] = []
        for creator in creators or []:
            name = creator.get("name") or " ".join(
                part for part in [creator.get("firstName"), creator.get("lastName")] if part
            )
            if name:
                names.append(name)
        return names

    def family(self, name: str) -> str:
        return re.split(r"\s+", name.strip())[-1] if name.strip() else "source"

    def note(self, creators: list[str], year: str | None, paper_title: str) -> str:
        if creators:
            if len(creators) == 1:
                prefix = self.family(creators[0])
            elif len(creators) == 2:
                prefix = f"{self.family(creators[0])} & {self.family(creators[1])}"
            else:
                prefix = f"{self.family(creators[0])} et al."
            return f"{prefix} {year or ''} - {paper_title}".strip()
        return paper_title

    def source(
        self,
        source_id: str,
        page_title: str,
        paper_title: str,
        item_key: str,
        citekey: str | None,
        attachment: dict | None,
        item_type: str,
        doi: str | None,
        raw_path: str | None,
        creators: list[str],
        year: str | None,
        publication: str | None,
        volume: str | None,
        issue: str | None,
        pages: str | None,
        abstract: str | None,
        url: str | None,
        alias_titles: list[str] | None = None,
    ) -> str:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        lines = [
            "---",
            f"title: {quote(page_title)}",
            "pageType: source",
            f"id: {source_id}",
            f'createdAt: "{now}"',
            f'updatedAt: "{now}"',
            f"zotero_item_key: {item_key}",
        ]
        if citekey:
            lines.append(f"zotero_citekey: {citekey}")
        if attachment:
            lines.append(f"zotero_attachment_key: {attachment['key']}")
        lines.append(f"zotero_type: {item_type}")
        if doi:
            lines.append(f"zotero_doi: {doi}")
        if raw_path:
            lines.append(f"raw_path: {raw_path}")
        lines.append("aliases:")
        lines.extend(f"  - {quote(alias)}" for alias in dict.fromkeys(alias_titles or [paper_title]))
        lines.extend(["---", ""])
        lines.extend([
            "## 题录",
            "",
            f"- 标题：{paper_title}",
            f"- 作者：{', '.join(creators) if creators else '待补'}",
            f"- 年份：{year or '待补'}",
        ])
        if publication:
            lines.append(f"- 出处：{publication}")
        if volume or issue or pages:
            volume_issue = str(volume or "")
            if issue:
                volume_issue = f"{volume_issue}({issue})" if volume_issue else f"({issue})"
            details = f"{volume_issue}, {pages}" if volume_issue and pages else volume_issue or str(pages or "")
            lines.append(f"- 卷期与页码/文章号：{details}")
        if doi:
            lines.append(f"- DOI/ISSN 等识别码：DOI {doi}")
        lines.extend([
            "",
            "## 一句话总结",
            "",
            "尚未根据可核验摘要或原文完成总结；请在核验来源后补写。",
            "",
            "## 关键内容",
            "",
        ])
        if abstract:
            lines.append(f"- Zotero 摘要：{abstract.strip()}")
        else:
            lines.append("- Zotero 条目暂无摘要；需核验原文后补充关键内容。")
        lines.extend([
            "",
            "## 待确认",
            "",
            "- [ ] 研究问题与理论背景",
            "- [ ] 样本、材料与方法",
            "- [ ] 主要发现与统计证据",
            "- [ ] 局限与可迁移边界",
            "- [ ] 与本 wiki 既有概念、综合页的链接",
            "",
            "## 相关链接",
        ])
        if raw_path:
            lines.extend(["", f"- [Zotero 全文索引](../{raw_path})"])
        if doi:
            lines.extend(["", f"- [DOI](https://doi.org/{doi})"])
        elif url:
            lines.extend(["", f"- [来源记录]({url})"])
        return "\n".join(lines) + "\n"

    def reparent(
        self,
        attachment_key: str,
        from_parent_item_key: str,
        parent_item_key: str,
        dry_run: bool = True,
        yes: bool = False,
    ) -> dict:
        """检查当前父项和目标父项后改挂单个附件。"""
        attachment_key = normalize_key(attachment_key)
        from_key = normalize_key(from_parent_item_key)
        parent_key = normalize_key(parent_item_key)
        keys = (attachment_key, from_key, parent_key)
        if any(not KEY_RE.fullmatch(key) for key in keys) or len(set(keys)) != 3:
            return operation_result("reparent", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "invalid-item-keys", "message": "必须提供三个不同的 8 位 Zotero key"}])
        if not dry_run and not yes:
            return operation_result("reparent", "zotero-attachments", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "改挂附件前必须显式使用 --yes"}])

        try:
            attachment = self.client.zotero_web_get(f"/items/{urllib.parse.quote(attachment_key)}")
            data, error = check_attachment(attachment, attachment_key)
            if error:
                return operation_result("reparent", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "not-an-attachment", "message": error}])
            current_parent = normalize_key(data.get("parentItem"))
            if current_parent != from_key:
                return operation_result("reparent", "zotero-attachments", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "attachment-parent-mismatch", "attachment_key": attachment_key, "expected_parent_item_key": from_key, "actual_parent_item_key": current_parent}])

            old_parent = self.zotero_item(from_key, strict=True)
            new_parent = self.zotero_item(parent_key, strict=True)
            if not old_parent or not new_parent:
                return operation_result("reparent", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "parent-item-not-found", "message": "当前父项或目标父项不存在、已删除或不是顶层书目"}])
            version = item_version(attachment)
            if version is None:
                return operation_result("reparent", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "attachment-version-missing", "message": "附件版本号缺失、无效或不一致，无法执行并发安全更新"}])

            preview = {
                "attachment_key": attachment_key,
                "attachment_title": data.get("title"),
                "link_mode": data.get("linkMode"),
                "from_parent_item_key": from_key,
                "from_parent_title": old_parent.get("title"),
                "parent_item_key": parent_key,
                "parent_title": new_parent.get("title"),
                "version": version,
            }
            if dry_run:
                return operation_result("reparent", "zotero-attachments", True, dry_run=True, consistent=True, items=[preview])

            self.client.zotero_web_patch(
                f"/items/{urllib.parse.quote(attachment_key)}",
                {"parentItem": parent_key},
                version=version,
            )
            updated = self.client.zotero_web_get(f"/items/{urllib.parse.quote(attachment_key)}")
            updated_data, error = check_attachment(updated, attachment_key)
            actual_parent = normalize_key(updated_data.get("parentItem"))
            if error or actual_parent != parent_key:
                return operation_result("reparent", "zotero-attachments", False, dry_run=False, consistent=False, items=[preview | {"actual_parent_item_key": actual_parent}], errors=[{"code": "readback-mismatch", "message": "Zotero 回读的附件身份或父项与目标不一致，请人工检查，不要重复提交"}])
            return operation_result("reparent", "zotero-attachments", True, dry_run=False, consistent=True, items=[preview | {"verified_parent_item_key": actual_parent}])
        except Exception as exc:
            return operation_result("reparent", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "reparent-failed", "message": str(exc)}])

    def detach(
        self,
        attachment_key: str,
        from_parent_item_key: str,
        dry_run: bool = True,
        yes: bool = False,
    ) -> dict:
        """检查文件类型和当前父项后解绑单个附件。"""
        attachment_key = normalize_key(attachment_key)
        from_key = normalize_key(from_parent_item_key)
        if not KEY_RE.fullmatch(attachment_key) or not KEY_RE.fullmatch(from_key) or attachment_key == from_key:
            return operation_result("detach", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "invalid-item-keys", "message": "必须提供不同的 8 位 Zotero 附件 key 和当前父项 key"}])
        if not dry_run and not yes:
            return operation_result("detach", "zotero-attachments", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "解绑附件前必须显式使用 --yes"}])

        try:
            attachment = self.client.zotero_web_get(f"/items/{urllib.parse.quote(attachment_key)}")
            data, error = check_attachment(attachment, attachment_key)
            if error:
                return operation_result("detach", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "not-an-attachment", "message": error}])

            link_mode = data.get("linkMode")
            is_file = link_mode in {"imported_file", "linked_file"}
            is_pdf_snapshot = link_mode == "imported_url" and str(data.get("contentType") or "").lower() == "application/pdf"
            if not (is_file or is_pdf_snapshot):
                return operation_result("detach", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "unsupported-top-level-attachment", "message": "仅支持 Zotero 可作为顶层项的文件附件或 PDF 导入快照"}])

            current_parent_value = data.get("parentItem")
            current_parent = "" if current_parent_value is None or current_parent_value is False or current_parent_value == "" else normalize_key(current_parent_value)
            if current_parent != from_key:
                return operation_result("detach", "zotero-attachments", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "attachment-parent-mismatch", "attachment_key": attachment_key, "expected_parent_item_key": from_key, "actual_parent_item_key": current_parent or None}])

            old_parent = self.zotero_item(from_key, strict=True)
            if not old_parent:
                return operation_result("detach", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "parent-item-not-found", "message": "当前父项不存在、已删除或不是顶层书目"}])
            version = item_version(attachment)
            if version is None:
                return operation_result("detach", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "attachment-version-missing", "message": "附件版本号缺失、无效或不一致，无法执行并发安全更新"}])

            preview = {
                "attachment_key": attachment_key,
                "attachment_title": data.get("title"),
                "link_mode": link_mode,
                "from_parent_item_key": from_key,
                "from_parent_title": old_parent.get("title"),
                "parent_item_key": None,
                "version": version,
            }
            if dry_run:
                return operation_result("detach", "zotero-attachments", True, dry_run=True, consistent=True, items=[preview])

            self.client.zotero_web_patch(
                f"/items/{urllib.parse.quote(attachment_key)}",
                {"parentItem": False},
                version=version,
            )
            updated = self.client.zotero_web_get(f"/items/{urllib.parse.quote(attachment_key)}")
            updated_data, error = check_attachment(updated, attachment_key)
            parent_value = updated_data.get("parentItem")
            detached = parent_value is None or parent_value is False or parent_value == ""
            if error or not detached:
                actual_parent = normalize_key(parent_value)
                return operation_result("detach", "zotero-attachments", False, dry_run=False, consistent=False, items=[preview | {"actual_parent_item_key": actual_parent}], errors=[{"code": "readback-mismatch", "message": "Zotero 回读的附件身份不符或仍有关联父项，请人工检查，不要重复提交"}])
            return operation_result("detach", "zotero-attachments", True, dry_run=False, consistent=True, items=[preview | {"verified_parent_item_key": None}])
        except Exception as exc:
            return operation_result("detach", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "detach-failed", "message": str(exc)}])

    def _duplicate_items(self, keep_key: str, remove_key: str) -> tuple[dict, dict]:
        """合并或删除前核对两条书目，即使保留项无需补充字段。"""
        keep = self.zotero_item(keep_key, strict=True)
        remove = self.zotero_item(remove_key, strict=True)
        if not keep or not remove:
            raise RuntimeError("一条或两条 item 不存在、已删除或不是顶层书目")
        for item, key in ((keep, keep_key), (remove, remove_key)):
            _, issues = check_item(item, key)
            if issues:
                raise RuntimeError("重复项核查未能确认同一顶层书目，已阻止写入")
        return keep, remove

    def _delete_and_verify(self, key: str, version: int) -> bool:
        """仅删除给定版本，并从活动项及删除记录双向核对结果。"""
        self.client.zotero_web_delete(f"/items/{urllib.parse.quote(key)}", version)
        active = self.client.zotero_web_get(f"/items?itemKey={urllib.parse.quote(key)}")
        active_keys = {
            normalize_key(row.get("key") or row.get("data", {}).get("key")) for row in active
        } if isinstance(active, list) else set()
        deleted = self.client.zotero_web_get("/deleted?since=0")
        deleted_keys = {normalize_key(value) for value in (deleted.get("items") or [])} if isinstance(deleted, dict) else set()
        return key not in active_keys and key in deleted_keys

    def remove(
        self,
        keep_item_key: str,
        remove_item_key: str,
        dry_run: bool = True,
        yes: bool = False,
        *,
        bindings: Bindings,
    ) -> dict:
        """按版本条件删除已证明重复且无依赖的单条 Zotero 记录。"""
        keep_key, remove_key = normalize_key(keep_item_key), normalize_key(remove_item_key)
        if not KEY_RE.fullmatch(keep_key) or not KEY_RE.fullmatch(remove_key) or keep_key == remove_key:
            return operation_result("remove", "zotero-items", False, dry_run=dry_run, errors=[{"code": "invalid-item-keys", "message": "必须提供两个不同的 8 位 Zotero item key"}])
        if not dry_run and not yes:
            return operation_result("remove", "zotero-items", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "删除前必须显式使用 --yes"}])

        try:
            keep, remove = self._duplicate_items(keep_key, remove_key)
            keep_data, remove_data = keep["data"], remove["data"]
            keep_ids = self._record_identifiers(keep_data)
            remove_ids = self._record_identifiers(remove_data)
            shared = {key: value for key, value in keep_ids.items() if value and value == remove_ids.get(key)}
            if not shared:
                return operation_result("remove", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "no-shared-strong-identifier", "keep_item_key": keep_key, "remove_item_key": remove_key}])
            if any(keep_ids.get(key) and remove_ids.get(key) and keep_ids[key] != remove_ids[key] for key in ("doi", "arxiv", "pmid", "isbn")):
                return operation_result("remove", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "strong-identifier-mismatch", "keep_item_key": keep_key, "remove_item_key": remove_key}])

            ignored = {"key", "version", "dateAdded", "dateModified"}
            keep_fields = {key: value for key, value in keep_data.items() if key not in ignored}
            remove_fields = {key: value for key, value in remove_data.items() if key not in ignored}
            if keep_fields != remove_fields:
                differing = sorted(key for key in set(keep_fields) | set(remove_fields) if keep_fields.get(key) != remove_fields.get(key))
                return operation_result("remove", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "editable-fields-differ", "keep_item_key": keep_key, "remove_item_key": remove_key, "evidence": {"fields": differing}}])

            children = self.client.zotero_web_get(f"/items/{urllib.parse.quote(remove_key)}/children")
            if not isinstance(children, list) or children:
                return operation_result("remove", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "remove-item-has-children", "remove_item_key": remove_key, "evidence": {"child_count": len(children) if isinstance(children, list) else None}}])

            bound_sources = bindings.bound_files(remove_key)
            if bound_sources:
                return operation_result("remove", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "remove-item-still-source-bound", "remove_item_key": remove_key, "evidence": {"sources": bound_sources}}])

            plan = {"keep_item_key": keep_key, "remove_item_key": remove_key, "shared_identifiers": shared, "version": remove.get("version"), "operation": "delete"}
            if dry_run:
                return operation_result("remove", "zotero-items", True, dry_run=True, items=[plan])
            version = item_version(remove)
            if version is None:
                raise RuntimeError("移除 item 版本号缺失、无效或不一致，禁止删除")
            if not self._delete_and_verify(remove_key, version):
                raise RuntimeError("Zotero 删除回读未能确认活动项已移除且删除记录已登记")
            return operation_result("remove", "zotero-items", True, dry_run=False, items=[plan | {"verified_deleted": True}])
        except Exception as exc:
            return operation_result("remove", "zotero-items", False, dry_run=dry_run, errors=[{"code": "duplicate-preflight-failed", "message": str(exc)}])

    def merge(
        self,
        keep_item_key: str,
        remove_item_key: str,
        prefer_keep_fields: list[str] | None = None,
        prefer_remove_fields: list[str] | None = None,
        dry_run: bool = True,
        yes: bool = False,
        *,
        bindings: Bindings,
    ) -> dict:
        """合并明确指定的两个重复顶层条目，再按版本条件删除重复项。"""
        keep_key, remove_key = normalize_key(keep_item_key), normalize_key(remove_item_key)
        if not KEY_RE.fullmatch(keep_key) or not KEY_RE.fullmatch(remove_key) or keep_key == remove_key:
            return operation_result("merge", "zotero-items", False, dry_run=dry_run, errors=[{"code": "invalid-item-keys", "message": "必须提供两个不同的 8 位 Zotero item key"}])
        if not dry_run and not yes:
            return operation_result("merge", "zotero-items", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "合并与删除前必须显式使用 --yes"}])

        prefer_keep = set(prefer_keep_fields or [])
        prefer_remove = set(prefer_remove_fields or [])
        if prefer_keep & prefer_remove:
            return operation_result("merge", "zotero-items", False, dry_run=dry_run, errors=[{"code": "field-resolution-conflict", "message": "同一字段不能同时选择保留项和移除项"}])

        try:
            keep, remove = self._duplicate_items(keep_key, remove_key)
            keep_data, remove_data = keep["data"], remove["data"]
            if keep_data.get("itemType") != remove_data.get("itemType"):
                return operation_result("merge", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "item-type-mismatch", "keep_item_key": keep_key, "remove_item_key": remove_key, "evidence": {"keep": keep_data.get("itemType"), "remove": remove_data.get("itemType")}}])

            keep_ids = self._record_identifiers(keep_data)
            remove_ids = self._record_identifiers(remove_data)
            shared = {key: value for key, value in keep_ids.items() if value and value == remove_ids.get(key)}
            if any(keep_ids.get(key) and remove_ids.get(key) and keep_ids[key] != remove_ids[key] for key in ("doi", "arxiv", "pmid", "isbn")):
                return operation_result("merge", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "strong-identifier-mismatch", "keep_item_key": keep_key, "remove_item_key": remove_key}])
            if not shared:
                return operation_result("merge", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "no-shared-strong-identifier", "keep_item_key": keep_key, "remove_item_key": remove_key}])

            children = self.client.zotero_web_get(f"/items/{urllib.parse.quote(remove_key)}/children")
            if not isinstance(children, list) or children:
                return operation_result("merge", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "merge-item-has-children", "remove_item_key": remove_key, "evidence": {"child_count": len(children) if isinstance(children, list) else None}}])
            bound_sources = bindings.bound_files(remove_key)
            if bound_sources:
                return operation_result("merge", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "merge-item-still-source-bound", "remove_item_key": remove_key, "evidence": {"sources": bound_sources}}])

            ignored = {"key", "version", "dateAdded", "dateModified", "itemType"}
            fields = (set(keep_data) | set(remove_data)) - ignored
            merged = {}
            conflicts = []
            used_preferences = set()
            for field in sorted(fields):
                left, right = keep_data.get(field), remove_data.get(field)
                value, issue = self._merge_field(field, left, right)
                if issue:
                    if field in prefer_keep:
                        value = deepcopy(left)
                        used_preferences.add(field)
                    elif field in prefer_remove:
                        value = deepcopy(right)
                        used_preferences.add(field)
                    else:
                        conflicts.append({"field": field, "keep": left, "remove": right})
                        continue
                merged[field] = value

            unused_preferences = (prefer_keep | prefer_remove) - used_preferences
            if unused_preferences:
                return operation_result("merge", "zotero-items", False, dry_run=dry_run, errors=[{"code": "unused-field-resolution", "message": f"指定的字段不是待裁定冲突字段：{', '.join(sorted(unused_preferences))}"}])
            if conflicts:
                return operation_result("merge", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "merge-field-resolution-required", "keep_item_key": keep_key, "remove_item_key": remove_key, "evidence": {"fields": conflicts}, "recommendation": "逐个使用 --prefer-keep-field 或 --prefer-remove-field 指定字段取值"}])

            patch = {field: value for field, value in merged.items() if value != keep_data.get(field)}
            plan = {
                "keep_item_key": keep_key,
                "remove_item_key": remove_key,
                "shared_identifiers": shared,
                "keep_version": keep.get("version"),
                "remove_version": remove.get("version"),
                "patch": patch,
                "operation": "merge-then-delete",
            }
            if dry_run:
                return operation_result("merge", "zotero-items", True, dry_run=True, items=[plan], stats={"fields_merged": len(patch), "written": False})
            remove_version = item_version(remove)
            if remove_version is None:
                return operation_result("merge", "zotero-items", False, dry_run=True, items=[plan], errors=[{
                    "code": "missing-remove-version", "message": "移除 item 版本号缺失、无效或不一致，禁止合并写入",
                }])
            if patch:
                keep_version = item_version(keep)
                if keep_version is None:
                    return operation_result("merge", "zotero-items", False, dry_run=True, items=[plan], errors=[{
                        "code": "missing-keep-version", "message": "保留 item 版本号缺失、无效或不一致，禁止合并写入",
                    }])
                self.client.zotero_web_patch(f"/items/{urllib.parse.quote(keep_key)}", patch, version=keep_version)
                kept_after = self.client.zotero_web_get(f"/items/{urllib.parse.quote(keep_key)}")
                kept_data, mismatches = check_item(kept_after, keep_key)
                if not mismatches and kept_data.get("itemType") != keep_data.get("itemType"):
                    mismatches.append("itemType")
                if not mismatches:
                    mismatches = [field for field, value in patch.items() if kept_data.get(field) != value]
                if mismatches:
                    return operation_result("merge", "zotero-items", False, dry_run=False, items=[plan | {
                        "keep_updated": True, "verified_merged": False, "mismatch_fields": mismatches, "remove_deleted": False,
                    }], errors=[{"code": "merge-readback-mismatch", "message": "保留项身份或字段回读不一致；重复项未删除"}])

            if not self._delete_and_verify(remove_key, remove_version):
                return operation_result("merge", "zotero-items", False, dry_run=False, items=[plan | {"keep_updated": bool(patch), "verified_merged": True, "remove_deleted": False}], errors=[{"code": "merge-delete-readback-failed", "message": "主项合并已回读，重复项删除状态未能验证"}])
            return operation_result("merge", "zotero-items", True, dry_run=False, items=[plan | {"keep_updated": bool(patch), "verified_merged": True, "verified_deleted": True}], stats={"fields_merged": len(patch), "written": bool(patch)})
        except Exception as exc:
            return operation_result("merge", "zotero-items", False, dry_run=dry_run, errors=[{"code": "merge-preflight-or-write-failed", "message": str(exc)}])

    @staticmethod
    def _merge_field(field: str, keep_value: Any, remove_value: Any) -> tuple[Any, bool]:
        empty = (None, "", [], {})
        if keep_value in empty:
            return deepcopy(remove_value), False
        if remove_value in empty or keep_value == remove_value:
            return deepcopy(keep_value), False
        if field in {"tags", "collections"}:
            values = []
            seen = set()
            for row in [*(keep_value or []), *(remove_value or [])]:
                marker = json.dumps(row, ensure_ascii=False, sort_keys=True) if isinstance(row, dict) else str(row)
                if marker not in seen:
                    values.append(deepcopy(row))
                    seen.add(marker)
            return values, False
        if field == "relations" and isinstance(keep_value, dict) and isinstance(remove_value, dict):
            merged = deepcopy(keep_value)
            for relation, values in remove_value.items():
                left = merged.get(relation, [])
                left = left if isinstance(left, list) else [left]
                right = values if isinstance(values, list) else [values]
                merged[relation] = list(dict.fromkeys([*left, *right]))
            return merged, False
        if field == "extra":
            lines = list(dict.fromkeys([*str(keep_value).splitlines(), *str(remove_value).splitlines()]))
            return "\n".join(line for line in lines if line.strip()), False
        if field == "title" and normalize_title(keep_value) == normalize_title(remove_value):
            return deepcopy(keep_value), False
        if field == "date":
            keep_year = re.search(r"\b\d{4}\b", str(keep_value))
            remove_year = re.search(r"\b\d{4}\b", str(remove_value))
            if keep_year and remove_year and keep_year.group(0) == remove_year.group(0):
                return deepcopy(keep_value if len(str(keep_value)) >= len(str(remove_value)) else remove_value), False
        if field == "creators" and isinstance(keep_value, list) and isinstance(remove_value, list):
            merged = ZoteroItems._merge_creators(keep_value, remove_value)
            if merged is not None:
                return merged, False
        return deepcopy(keep_value), True

    @staticmethod
    def _merge_creators(keep_creators: list[dict], remove_creators: list[dict]) -> list[dict] | None:
        if len(keep_creators) != len(remove_creators):
            return None
        merged = []
        for left, right in zip(keep_creators, remove_creators):
            if not isinstance(left, dict) or not isinstance(right, dict):
                return None
            left_identity = (zotero_text(left.get("creatorType")), normalize_title(left.get("lastName") or left.get("name")))
            right_identity = (zotero_text(right.get("creatorType")), normalize_title(right.get("lastName") or right.get("name")))
            if left_identity != right_identity:
                return None
            row = deepcopy(left)
            for field, value in right.items():
                if row.get(field) in (None, ""):
                    row[field] = deepcopy(value)
                elif field == "firstName" and value and row[field] != value:
                    short, full = sorted((str(row[field]), str(value)), key=len)
                    short_norm = re.sub(r"[^\w]", "", short, flags=re.UNICODE).casefold()
                    full_norm = re.sub(r"[^\w]", "", full, flags=re.UNICODE).casefold()
                    if not short_norm or not full_norm.startswith(short_norm):
                        return None
                    row[field] = full
                elif row[field] != value:
                    return None
            merged.append(row)
        return merged

    @staticmethod
    def _record_identifiers(data: dict) -> dict[str, str]:
        return {
            "doi": normalize_doi(data.get("DOI")),
            "arxiv": normalize_arxiv(data.get("arXiv")),
            "pmid": normalize_pmid(data.get("PMID")),
            "isbn": normalize_isbn(data.get("ISBN")),
        }

    def publish(
        self,
        source_file: str,
        ris: str | None = None,
        bibtex: str | None = None,
        dry_run: bool = True,
        yes: bool = False,
        *,
        bindings: Bindings,
    ) -> dict:
        """验证来源页与交换题录，创建条目后将读回的元数据交给绑定服务。"""
        source = bindings.source_file(source_file)
        if source.get("success") is False:
            return source | {"action": "publish", "dry_run": dry_run}
        if source["zotero_item_key"] and self.zotero_item(source["zotero_item_key"], verify_binding=True):
            return operation_result("publish", "source", False, dry_run=dry_run, conflicts=[issue_row("duplicate", "source-already-has-valid-zotero-item", source=source, key=source["zotero_item_key"], recommendation="无需重复创建；如需修复请使用 refresh 或 bind")])
        if not (ris or bibtex):
            return operation_result("publish", "source", False, dry_run=dry_run, errors=[{"code": "verified-metadata-required", "message": "publish 需要经核验的 RIS 或 BibTeX；正文候选标识符不能创建 Zotero 条目"}])
        external = self._parse_exchange(ris, bibtex)
        if not external.get("itemType"):
            return operation_result("publish", "source", False, dry_run=dry_run, errors=[{"code": "unsupported-item-type", "message": "无法识别 RIS/BibTeX 文献类型，已阻止创建 Zotero 条目"}])
        exchange_conflicts = self._exchange_conflicts(source, external)
        if exchange_conflicts:
            return operation_result("publish", "source", False, dry_run=dry_run, conflicts=[issue_row("conflict", "source-exchange-metadata-conflict", source=source, evidence=exchange_conflicts, recommendation="更换与 source 一致的 RIS/BibTeX，或先修正 source 元数据")])
        ids = source["identifiers"] | external["identifiers"]
        strong = next((ids[k] for k in ("doi", "arxiv", "pmid", "isbn") if ids.get(k)), "")
        if not strong:
            return operation_result("publish", "source", False, dry_run=dry_run, errors=[{"code": "strong-identifier-required", "message": "需要 DOI、arXiv、PMID、ISBN 或正式 RIS/BibTeX"}])
        try:
            duplicate = self._find_duplicate_item(ids)
        except Exception as exc:
            return operation_result("publish", "source", False, dry_run=dry_run, errors=[{"code": "duplicate-check-failed", "message": f"Zotero 强标识符重复检查失败，已阻止创建：{exc}"}])
        if duplicate:
            return operation_result("publish", "source", False, dry_run=dry_run, conflicts=[issue_row("duplicate", "zotero-identifier-exists", source=source, key=duplicate["key"], recommendation="使用 bind 绑定既有条目")])
        payload = self._zotero_payload(source, external)
        if not dry_run and not yes:
            return operation_result("publish", "source", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "写入前必须使用 --yes"}], items=[{"payload": payload}])
        if dry_run:
            return operation_result("publish", "source", True, dry_run=True, items=[{"file": source["file"], "payload": payload}])
        created = self.zotero_create_item(payload)
        key = normalize_key(created.get("key"))
        if not key:
            return operation_result("publish", "source", False, dry_run=False, errors=[{"code": "zotero-create-no-key", "message": "Zotero 已响应但未返回 item key", "response": created}])
        item = self.zotero_item(key)
        try:
            bindings.apply_binding(source, item, dry_run=False)
        except Exception as exc:
            return operation_result("publish", "source", False, dry_run=False, errors=[{"code": "source-write-failed", "message": str(exc), "created_item_key": key}])
        return operation_result("publish", "source", True, dry_run=False, items=[{"file": source["file"], "zotero_item_key": key}])

    def _find_duplicate_item(self, ids: dict) -> dict | None:
        """按强标识符查询 Zotero；搜索或分页异常时由调用方阻止创建。"""
        for field in ("doi", "arxiv", "pmid", "isbn"):
            identifier = zotero_text(ids.get(field))
            if not identifier:
                continue
            start = 0
            seen_pages: set[tuple[str, ...]] = set()
            while True:
                query = urllib.parse.urlencode({"q": identifier, "qmode": "everything", "limit": 100, "start": start})
                rows = self.client.zotero_web_get(f"/items?{query}")
                if not isinstance(rows, list):
                    raise RuntimeError(f"Zotero 对 {field} 查询返回了非列表数据")
                keys = tuple(zotero_text(row.get("key")) for row in rows if isinstance(row, dict))
                if keys and keys in seen_pages:
                    raise RuntimeError(f"Zotero 对 {field} 查询分页重复，无法确认无重复项")
                seen_pages.add(keys)
                for row in rows:
                    if not isinstance(row, dict) or not is_top_level(row):
                        continue
                    record = zotero_record(row)
                    if record["identifiers"].get(field) == identifier:
                        return record
                if len(rows) < 100:
                    break
                start += len(rows)
        return None

    def _zotero_payload(self, source, external):
        ids = source["identifiers"] | external["identifiers"]
        payload = {
            "itemType": external.get("itemType") or "journalArticle",
            "title": external.get("title") or source["title"],
            "DOI": ids.get("doi", ""),
            "ISBN": ids.get("isbn", ""),
            "date": external.get("year") or source.get("year") or "",
            "creators": external.get("creators") or [],
        }
        for key in ("publicationTitle", "volume", "issue", "pages", "numPages", "abstractNote", "url", "publisher", "place", "edition", "series"):
            if external.get(key):
                payload[key] = external[key]
        if external.get("issn"):
            payload["ISSN"] = external["issn"]
        return payload

    def _parse_exchange(self, ris, bibtex):
        text = local_input(ris or bibtex).read_text(encoding="utf-8-sig", errors="ignore") if (ris or bibtex) else ""
        def values(pattern):
            return [match.group(1).strip() for match in re.finditer(pattern, text, re.M | re.I)]

        def one(*patterns):
            for pattern in patterns:
                found = values(pattern)
                if found:
                    return found[0]
            return ""

        ris_type = one(r"^TY\s*-\s*(.+)$").upper()
        bibtex_type = one(r"@\s*([a-zA-Z]+)\s*[\{\(]").lower()
        item_types = {
            "BOOK": "book",
            "JOUR": "journalArticle",
            "CHAP": "bookSection",
            "CONF": "conferencePaper",
            "THES": "thesis",
            "RPRT": "report",
            "MGZN": "magazineArticle",
            "NEWS": "newspaperArticle",
        }
        bibtex_item_types = {
            "article": "journalArticle",
            "book": "book",
            "inbook": "bookSection",
            "incollection": "bookSection",
            "inproceedings": "conferencePaper",
            "conference": "conferencePaper",
            "phdthesis": "thesis",
            "mastersthesis": "thesis",
            "techreport": "report",
        }
        item_type = item_types.get(ris_type) or bibtex_item_types.get(bibtex_type)
        raw_authors = values(r"^(?:AU|A1)\s*-\s*(.+)$") or values(r"author\s*=\s*[\{\"](.+?)[\}\"]")
        creators = []
        for chunk in raw_authors:
            for name in re.split(r"\s+and\s+|;\s*", chunk):
                name = name.strip()
                if not name:
                    continue
                if "," in name:
                    last, _, first = name.partition(",")
                    creators.append({"creatorType": "author", "firstName": first.strip(), "lastName": last.strip()})
                else:
                    creators.append({"creatorType": "author", "name": name})
        raw_translators = values(r"translator\s*=\s*[\{\"](.+?)[\}\"]")
        for chunk in raw_translators:
            for name in re.split(r"\s+and\s+|;\s*", chunk):
                name = name.strip()
                if not name:
                    continue
                if "," in name:
                    last, _, first = name.partition(",")
                    creators.append({"creatorType": "translator", "firstName": first.strip(), "lastName": last.strip()})
                else:
                    creators.append({"creatorType": "translator", "name": name})
        standard_numbers = values(r"^SN\s*-\s*(.+)$")
        explicit_issns = values(r"^ISN\s*-\s*(.+)$") + values(r"issn\s*=\s*[\{\"](.+?)[\}\"]")
        explicit_isbns = values(r"^ISBN\s*-\s*(.+)$") + values(r"isbn\s*=\s*[\{\"](.+?)[\}\"]")
        issns = sorted({issn for value in [*standard_numbers, *explicit_issns] if (issn := normalize_issn(value))})
        isbns = [isbn for value in [*standard_numbers, *explicit_isbns] if (isbn := normalize_isbn(value))]
        start_page = one(r"^SP\s*-\s*(.+)$")
        end_page = one(r"^EP\s*-\s*(.+)$")
        bibtex_pages = one(r"pages\s*=\s*[\{\"](.+?)[\}\"]")
        pages = bibtex_pages or start_page
        if start_page and end_page and not re.search(r"[-–—]", start_page):
            pages = f"{start_page}-{end_page}"
        num_pages = one(r"^N1\s*-\s*(.+)$", r"pagetotal\s*=\s*[\{\"](.+?)[\}\"]")
        if item_type == "book":
            num_pages = num_pages or pages
            pages = ""
        return {
            "title": one(r"^(?:TI|T1)\s*-\s*(.+)$", r"title\s*=\s*[\{\"](.+?)[\}\"]"),
            "year": one(r"^PY\s*-\s*(\d{4})", r"year\s*=\s*[\{\"](\d{4})"),
            "itemType": item_type,
            "creators": creators,
            "publicationTitle": one(r"^(?:T2|JO|JF)\s*-\s*(.+)$", r"journal\s*=\s*[\{\"](.+?)[\}\"]"),
            "volume": one(r"^VL\s*-\s*(.+)$", r"volume\s*=\s*[\{\"](.+?)[\}\"]"),
            "issue": one(r"^IS\s*-\s*(.+)$", r"number\s*=\s*[\{\"](.+?)[\}\"]"),
            "pages": pages,
            "numPages": num_pages,
            "abstractNote": one(r"^AB\s*-\s*(.+)$", r"abstract\s*=\s*[\{\"](.+?)[\}\"]"),
            "url": one(r"^UR\s*-\s*(.+)$", r"url\s*=\s*[\{\"](.+?)[\}\"]"),
            "publisher": one(r"^PB\s*-\s*(.+)$", r"publisher\s*=\s*[\{\"](.+?)[\}\"]"),
            "place": one(r"^CY\s*-\s*(.+)$", r"address\s*=\s*[\{\"](.+?)[\}\"]"),
            "edition": one(r"^ET\s*-\s*(.+)$", r"edition\s*=\s*[\{\"](.+?)[\}\"]"),
            "series": one(r"^T3\s*-\s*(.+)$", r"series\s*=\s*[\{\"](.+?)[\}\"]"),
            "issn": "; ".join(issns),
            "identifiers": {
                "doi": normalize_doi(one(r"^(?:DO)\s*-\s*(.+)$", r"doi\s*=\s*[\{\"](.+?)[\}\"]")),
                "isbn": isbns[0] if isbns else "",
                "arxiv": normalize_arxiv(one(r"^(?:AR)\s*-\s*(.+)$", r"eprint\s*=\s*[\{\"](.+?)[\}\"]")),
                "pmid": normalize_pmid(one(r"^(?:PMID)\s*-\s*(.+)$", r"pmid\s*=\s*[\{\"](.+?)[\}\"]")),
                "citekey": "",
            },
        }

    def _exchange_conflicts(self, source, external):
        issues = []
        for field in ("doi", "arxiv", "pmid", "isbn"):
            left, right = source["identifiers"].get(field), external["identifiers"].get(field)
            if left and right and left != right: issues.append({"field": field, "source": left, "exchange": right})
        source_issns = normalize_issns(source["metadata"].get("zotero_issn"))
        exchange_issns = normalize_issns(external.get("issn"))
        if source_issns and exchange_issns and source_issns != exchange_issns:
            issues.append({"field": "issn", "source": source_issns, "exchange": exchange_issns})
        aliases = {normalize_title(value) for value in source["metadata"].get("aliases") or []}
        if source["title"] and external["title"] and normalize_title(source["title"]) != normalize_title(external["title"]) and normalize_title(external["title"]) not in aliases:
            issues.append({"field": "title", "source": source["title"], "exchange": external["title"]})
        if source.get("year") and external.get("year") and source["year"] != external["year"]:
            issues.append({"field": "year", "source": source["year"], "exchange": external["year"]})
        return issues
