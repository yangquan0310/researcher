"""读取、规范化 Zotero 题录和全文信息，生成本地来源页。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
import urllib.parse

from researcher.extensions.zotero.client import ZoteroClient
from researcher.paths import wiki_path
from researcher.transport import ServiceConfigurationError
from researcher.wiki.frontmatter import clean
from researcher.wiki.notes import atomic_write, slug as note_slug
from researcher.wiki.query import list_sources


def quote(value: object) -> str:
    text = str(value or "").replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def item_kind(item_type: str | None) -> str | None:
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


def is_top_level(item: dict) -> bool:
    data = item.get("data", item) if isinstance(item, dict) else {}
    return bool(data) and data.get("itemType") not in {"attachment", "note", "annotation"} and not data.get("deleted")


def zotero_record(item: dict) -> dict:
    data = item.get("data", item)
    doi = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", str(data.get("DOI") or "").strip(), flags=re.I).lower().rstrip(".,;:)]}")
    return {
        "key": str(item.get("key") or data.get("key") or "").upper(),
        "version": item.get("version") or data.get("version"),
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

    def zotero_item(self, item_key: str, strict: bool = False) -> dict | None:
        """通过 Zotero Web API 读取单个顶层条目。"""
        if not re.fullmatch(r"[A-Za-z0-9]{8}", item_key):
            raise ValueError("Zotero item key 必须为 8 位字母或数字")
        path = f"/items/{item_key}"
        try:
            item = self.client.zotero_web_get(path)
            data = item.get("data", item) if isinstance(item, dict) else {}
            if data and data.get("itemType") not in {"attachment", "note", "annotation"}:
                return zotero_record(item)
        except ServiceConfigurationError:
            raise
        except RuntimeError as exc:
            if strict and not str(exc).startswith("Zotero Web API GET failed: HTTP 404:"):
                raise
            return None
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
        data = dict(current["data"])
        tags = list(data.get("tags") or [])
        if tag not in {str(row.get("tag") if isinstance(row, dict) else row) for row in tags}:
            tags.append({"tag": tag})
        data["tags"] = tags
        version = current.get("version") or data.get("version")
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

        citekey = clean(data.get("citationKey")) or None
        doi = clean(data.get("DOI")) or None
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
