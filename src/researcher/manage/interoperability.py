"""Zotero 与 source 的绑定审计及受控互通实现。"""

from __future__ import annotations

import json
import re
import urllib.parse
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from researcher.extensions.zotero.items import is_top_level, item_kind, item_year, zotero_record
from researcher.paths import local_input, wiki_path
from researcher.wiki.frontmatter import frontmatter
from researcher.wiki.notes import atomic_write
from researcher.wiki.validation import select_pages


CHILD_TYPES = {"attachment", "note", "annotation"}
KEY_RE = re.compile(r"^[A-Z0-9]{8}$")
DOI_RE = re.compile(r"(?:doi:\s*|https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/[-._;()/:<>a-z0-9]+)", re.I)
ARXIV_RE = re.compile(r"(?:arxiv:\s*)?((?:\d{4}\.\d{4,5}|[a-z-]+/\d{7})(?:v\d+)?)", re.I)
PMID_RE = re.compile(r"(?:pmid:\s*)?(\d{1,10})", re.I)
ISBN_RE = re.compile(r"(?:isbn(?:-1[03])?:?\s*)?([0-9Xx][0-9Xx -]{8,20}[0-9Xx])")
WIKILINK_RE = re.compile(r"!?(?:\[\[)([^\]|#]+)")
ARXIV_CANDIDATE_RE = re.compile(r"\barxiv:\s*([^\s,;]+)", re.I)
PMID_CANDIDATE_RE = re.compile(r"\bpmid:\s*(\d{1,10})", re.I)
ISBN_CANDIDATE_RE = re.compile(r"\bisbn(?:-1[03])?:?\s*([0-9Xx][0-9Xx -]{8,20}[0-9Xx])", re.I)


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def clean(value: object) -> str:
    return str(value or "").strip()


def normalize_key(value: object) -> str:
    return re.sub(r"\s+", "", clean(value)).upper()


def normalize_doi(value: object) -> str:
    text = clean(value).lower()
    text = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", text)
    text = text.split("?", 1)[0].rstrip(".,;:)]}>\"'")
    match = DOI_RE.search(text)
    return match.group(1).lower().rstrip(".,;:)]}>\"'") if match else ""


def normalize_arxiv(value: object) -> str:
    text = clean(value).lower().replace("arxiv:", "").strip()
    return re.sub(r"v\d+$", "", text)


def normalize_pmid(value: object) -> str:
    return "".join(re.findall(r"\d", clean(value)))


def normalize_isbn(value: object) -> str:
    text = re.sub(r"[^0-9Xx]", "", clean(value)).upper()
    if len(text) == 10:
        total = sum((10 - i) * (10 if char == "X" else int(char)) for i, char in enumerate(text))
        return text if total % 11 == 0 else ""
    if len(text) == 13 and text.isdigit():
        total = sum(int(char) * (1 if i % 2 == 0 else 3) for i, char in enumerate(text))
        return text if total % 10 == 0 else ""
    return ""


def normalize_issn(value: object) -> str:
    text = re.sub(r"[^0-9Xx]", "", clean(value)).upper()
    if len(text) != 8:
        return ""
    total = sum((8 - i) * int(char) for i, char in enumerate(text[:7]))
    check = (11 - total % 11) % 11
    expected = "X" if check == 10 else str(check)
    return f"{text[:4]}-{text[4:7]}{text[7]}" if text[7] == expected else ""


def normalize_issns(value: object) -> list[str]:
    parts = re.split(r"[;,|]", clean(value))
    return sorted({issn for part in parts if (issn := normalize_issn(part))})


def normalize_title(value: object) -> str:
    text = clean(value).casefold()
    text = re.sub(r"[\W_]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def identifiers(metadata: dict, body: str = "") -> dict[str, str]:
    """仅返回结构化身份；正文命中只能作为候选，不能触发写入。"""
    source_ids = metadata.get("sourceIds") or []
    if isinstance(source_ids, str):
        source_ids = [source_ids]
    text = "\n".join([clean(metadata.get("zotero_doi")), *map(str, source_ids)])
    doi = normalize_doi(metadata.get("zotero_doi")) or next((normalize_doi(m.group(0)) for m in DOI_RE.finditer(text)), "")
    arxiv = normalize_arxiv(metadata.get("arxiv")) or next((normalize_arxiv(str(x).split("/", 1)[-1]) for x in source_ids if str(x).lower().startswith("arxiv/")), "")
    pmid = normalize_pmid(metadata.get("pmid"))
    isbn = normalize_isbn(metadata.get("isbn"))
    if not isbn:
        match = ISBN_RE.search(text)
        isbn = normalize_isbn(match.group(1)) if match else ""
    return {"doi": doi, "arxiv": arxiv, "pmid": pmid, "isbn": isbn, "citekey": clean(metadata.get("zotero_citekey"))}


class InteroperabilityManager:
    """在不改变 source 人工正文的前提下审计 Zotero 绑定并受控写入。"""

    def __init__(self, manager):
        self.m = manager
        self.items = manager.zotero_items
        self.client = self.items.client

    def binding_sources(self) -> list[dict]:
        """读取绑定字段；只检查题录中的明确来源性质行以识别非学术豁免。"""
        rows: list[dict] = []
        for path in self.m.files(self.m.sources_dir):
            meta, body = frontmatter(path.read_text(encoding="utf-8-sig", errors="ignore"))
            raw_key = clean(meta.get("zotero_item_key"))
            bibliography = re.search(r"(?ms)^##\s*题录\s*\n(.*?)(?=^##\s|\Z)", body)
            non_academic_declaration = bool(
                bibliography
                and re.search(r"(?m)^\s*-\s*来源性质\s*[：:].*非学术文献\s*$", bibliography.group(1))
            )
            binding_exempt = (
                not normalize_key(raw_key)
                and not clean(meta.get("zotero_type"))
                and non_academic_declaration
            )
            rows.append({
                "file": self.m.rel(path),
                "id": clean(meta.get("id")),
                "zotero_item_key": normalize_key(raw_key),
                "raw_zotero_item_key": raw_key,
                "binding_exempt": binding_exempt,
            })
        return rows

    @staticmethod
    def _wiki_source_tags(item: dict) -> list[str]:
        tags = {clean(tag.get("tag") if isinstance(tag, dict) else tag) for tag in item.get("tags", [])}
        return sorted(tag for tag in tags if tag.startswith("wiki:source."))

    def sources(self) -> list[dict]:
        rows: list[dict] = []
        for path in self.m.files(self.m.sources_dir):
            text = path.read_text(encoding="utf-8-sig", errors="ignore")
            meta, body = frontmatter(text)
            rows.append({
                "file": self.m.rel(path), "path": path, "id": clean(meta.get("id")),
                "title": clean(meta.get("title")), "zotero_item_key": normalize_key(meta.get("zotero_item_key")),
                "metadata": meta, "body": body, "identifiers": identifiers(meta, body),
                "year": item_year(meta.get("year") or meta.get("date")),
                "first_author": self._first_author(meta),
            })
        return rows

    def syntheses(self, source_by_key: dict[str, list[dict]] | None = None) -> list[dict]:
        rows: list[dict] = []
        for path in self.m.files(self.m.syntheses_dir):
            text = path.read_text(encoding="utf-8-sig", errors="ignore")
            meta, body = frontmatter(text)
            body_offset = text.find(body) if body else len(text)
            citations: list[dict] = []
            for ref in meta.get("zotero_refs") or []:
                ref = ref if isinstance(ref, dict) else {"key": ref}
                key = normalize_key(ref.get("key"))
                matches = (source_by_key or {}).get(key, [])
                source_file = matches[0]["file"].removesuffix(".md") if len(matches) == 1 else ""
                citations.append(self._citation(path, text, "zotero_refs", key=key, citekey=ref.get("citekey"), source_file=source_file, raw=json.dumps(ref, ensure_ascii=False)))
            for sid in meta.get("sourceIds") or []:
                citations.append(self._citation(path, text, "sourceIds", raw=str(sid), **self._id_from_text(str(sid))))
            for match in WIKILINK_RE.finditer(body):
                target = match.group(1).replace("\\", "/").strip()
                if target.startswith("sources/"):
                    citations.append(self._citation(path, text, "wikilink", raw=match.group(0), source_file=target.removesuffix(".md"), offset=body_offset + match.start()))
            for match in DOI_RE.finditer(body):
                citations.append(self._citation(path, text, "doi", raw=match.group(0), doi=normalize_doi(match.group(0)), offset=body_offset + match.start()))
            for kind, pattern, normalizer in (
                ("arxiv", ARXIV_CANDIDATE_RE, normalize_arxiv),
                ("pmid", PMID_CANDIDATE_RE, normalize_pmid),
                ("isbn", ISBN_CANDIDATE_RE, normalize_isbn),
            ):
                for match in pattern.finditer(body):
                    citations.append(self._citation(path, text, kind, raw=match.group(0), offset=body_offset + match.start(), **{kind: normalizer(match.group(1))}))
            rows.append({"file": self.m.rel(path), "id": clean(meta.get("id")), "title": clean(meta.get("title")), "citations": citations})
        return rows

    def audit(self, scope: str = "all", collection_key: str | None = None, report: str | None = None, paths: list[str] | None = None, item_keys: list[str] | None = None, detailed: bool = False) -> dict:
        if report:
            try:
                wiki_path(self.m.wiki_root, report, "reports", suffixes={".md"})
            except ValueError as exc:
                return self._result("audit", scope, False, errors=[{"code": "invalid-path", "message": str(exc)}])
        subset = bool(paths or item_keys)
        include_details = detailed or subset
        if paths:
            try:
                selected_files = {self.m.rel(path) for path in select_pages(self.m.wiki_root, paths, {"sources"})}
            except ValueError as exc:
                return self._result("audit", "subset", False, errors=[{"code": "invalid-path", "message": str(exc)}])
        else:
            selected_files = set()
        selected_keys = {normalize_key(key) for key in item_keys or []}
        if any(not KEY_RE.fullmatch(key) for key in selected_keys):
            return self._result("audit", "subset", False, errors=[{"code": "invalid-item-key", "message": "item key must contain 8 letters or digits"}])
        all_sources = self.binding_sources()
        if subset:
            sources = [source for source in all_sources if source["file"] in selected_files or source["zotero_item_key"] in selected_keys]
            active_keys = selected_keys | {source["zotero_item_key"] for source in sources if source["zotero_item_key"] and KEY_RE.fullmatch(source["zotero_item_key"])}
            zotero = []
            try:
                for key in sorted(active_keys):
                    item = self.items.zotero_item(key, strict=True)
                    if item and (not collection_key or collection_key in (item.get("data") or {}).get("collections", [])):
                        zotero.append(item)
            except Exception as exc:
                return self._result("audit", "subset", False, errors=[{"code": "blocked", "message": str(exc)}], stats={"zotero_access": "blocked", "coverage": "subset"})
            snapshot = {
                "zotero_access": "web" if active_keys else "not-requested",
                "zotero_lookup": "item-key",
                "zotero_requested": len(active_keys),
                "zotero_resolved": len(zotero),
                "collection_key": collection_key,
            }
        else:
            try:
                zotero, snapshot = self.items.zotero_inventory(collection_key=collection_key)
            except RuntimeError as exc:
                return self._result("audit", scope, False, errors=[{"code": "blocked", "message": str(exc)}], stats={"zotero_access": "blocked"})
            by_key = {item["key"]: item for item in zotero}
            sources = [source for source in all_sources if source["zotero_item_key"] in by_key] if collection_key else all_sources
        zotero_by_key: dict[str, list[dict]] = {}
        for item in zotero:
            zotero_by_key.setdefault(item["key"], []).append(item)
        by_key = {key: rows[0] for key, rows in zotero_by_key.items()}
        global_source_by_key: dict[str, list[dict]] = {}
        for source in all_sources:
            if source["zotero_item_key"]:
                global_source_by_key.setdefault(source["zotero_item_key"], []).append(source)
        source_by_key: dict[str, list[dict]] = {}
        source_by_id: dict[str, list[dict]] = {}
        for source in sources:
            if source["zotero_item_key"]:
                source_by_key.setdefault(source["zotero_item_key"], []).append(source)
            if source["id"]:
                source_by_id.setdefault(source["id"], []).append(source)
        items: list[dict] = []
        conflicts: list[dict] = []
        bindings: list[dict] = []
        missing_wiki_tags: list[dict] = []
        missing_source_items: list[dict] = []
        for key, rows in zotero_by_key.items():
            if len(rows) > 1:
                conflicts.append(self._issue("duplicate", "duplicate-zotero-inventory-key", key=key, count=len(rows), recommendation="核对 Zotero 分页快照与库范围"))
        for key, rows in source_by_key.items():
            if len(rows) > 1:
                conflicts.append(self._issue("duplicate", "duplicate-zotero-item-key", key=key, sources=[r["file"] for r in rows], recommendation="人工选择唯一 source 绑定"))
        for source_id, rows in source_by_id.items():
            if len(rows) > 1:
                conflicts.append(self._issue("duplicate", "duplicate-source-id", source_id=source_id, sources=[r["file"] for r in rows], recommendation="为每个 source 保留唯一 id"))
        if subset:
            for key in source_by_key:
                global_rows = global_source_by_key[key]
                if len(global_rows) > len(source_by_key[key]):
                    conflicts.append(self._issue("duplicate", "duplicate-zotero-item-key", key=key, sources=[row["file"] for row in global_rows], recommendation="人工选择唯一 source 绑定"))
            for source_id in source_by_id:
                global_rows = [row for row in all_sources if row["id"] == source_id]
                if len(global_rows) > len(source_by_id[source_id]):
                    conflicts.append(self._issue("duplicate", "duplicate-source-id", source_id=source_id, sources=[row["file"] for row in global_rows], recommendation="为每个 source 保留唯一 id"))
            for key in sorted(selected_keys - by_key.keys()):
                items.append(self._issue("invalid", "requested-item-key-not-found", key=key, recommendation="核对 Zotero item key 与所选库"))
        for source in sources:
            key = source["zotero_item_key"]
            raw_key = source.get("raw_zotero_item_key", key)
            zotero_count = len(zotero_by_key.get(key, [])) if key else 0
            source_count = len(global_source_by_key.get(key, [])) if key else 0
            key_format_valid = bool(KEY_RE.fullmatch(raw_key)) if key else False
            binding_exempt = bool(source.get("binding_exempt")) and not key
            status = ("not-applicable" if binding_exempt else "missing-key" if not key else "invalid-key-format" if not key_format_valid else "not-found" if zotero_count == 0 else "duplicate-zotero-item" if zotero_count > 1 else "duplicate-source-binding" if source_count > 1 else "matched")
            bindings.append({
                "file": source["file"], "source_id": source["id"], "zotero_item_key": raw_key,
                "binding_required": not binding_exempt,
                "zotero_match_count": zotero_count, "source_binding_count": source_count,
                "exists_in_zotero": zotero_count > 0, "unique_in_zotero": zotero_count == 1,
                "unique_source_binding": source_count == 1, "status": status,
            })
            item = by_key.get(key)
            if not key:
                if binding_exempt:
                    continue
                items.append(self._issue("missing-zotero", "source-missing-item-key", file=source["file"], source_id=source["id"], recommendation="核验来源性质后使用 bind 或 publish"))
                continue
            if not key_format_valid:
                conflicts.append(self._issue("conflict", "invalid-source-item-key-format", file=source["file"], source_id=source["id"], key=raw_key, recommendation="使用 Zotero 原始 8 位 item key"))
            if not item:
                items.append(self._issue("invalid", "source-item-key-not-found", file=source["file"], source_id=source["id"], key=key, recommendation="核验后 bind 或 publish"))
                continue
            if not re.fullmatch(r"source\.[^\s.]+(?:\.[^\s.]+)*", source["id"]):
                conflicts.append(self._issue("conflict", "invalid-source-id-for-tag", file=source["file"], source_id=source["id"], key=item["key"], recommendation="先修正 source id 再检查反向 tag"))
                continue
            tag = f"wiki:source.{source['id'].removeprefix('source.')}"
            wiki_tags = self._wiki_source_tags(item)
            if len(wiki_tags) > 1:
                conflicts.append(self._issue("conflict", "multiple-wiki-source-tags", file=source["file"], source_id=source["id"], key=item["key"], evidence={"tags": wiki_tags}, recommendation="人工确认唯一 source 后再维护 tag"))
                continue
            if wiki_tags and tag not in wiki_tags:
                conflicts.append(self._issue("conflict", "wiki-source-tag-mismatch", file=source["file"], source_id=source["id"], key=item["key"], evidence={"expected": tag, "actual": wiki_tags[0]}, recommendation="核对 source id 与 Zotero tag"))
            elif not wiki_tags:
                missing_wiki_tags.append(self._issue("confirmed", "missing-wiki-tag", file=source["file"], source_id=source["id"], key=item["key"], recommendation="如需反向链接，可使用 tag 补充"))
        if include_details:
            items.extend(missing_wiki_tags)
        for item in zotero:
            if item["key"] not in source_by_key:
                missing_source_items.append(self._issue("missing-source", "zotero-item-without-source", key=item["key"], recommendation="使用 backfill 预览并创建 source"))
                wiki_tags = self._wiki_source_tags(item)
                if wiki_tags:
                    conflicts.append(self._issue("conflict", "orphan-wiki-source-tag", key=item["key"], evidence={"tags": wiki_tags}, recommendation="核对反向 tag 或补建绑定 source"))
        if include_details:
            items.extend(missing_source_items)
        issue_rows = [*items, *conflicts]
        consistent = not missing_source_items and not any(row["status"] in {"missing-zotero", "invalid", "conflict", "duplicate", "unresolved"} for row in issue_rows)
        returned_bindings = bindings if include_details else [row for row in bindings if row["status"] not in {"matched", "not-applicable"}]
        result = self._result("audit", "subset" if subset else scope, True, consistent=consistent, items=items, conflicts=conflicts, stats={"zotero_items": len(zotero), "sources": len(sources), "sources_scanned": len(all_sources), "source_keys_found": sum(row["exists_in_zotero"] for row in bindings), "source_keys_unique_in_zotero": sum(row["unique_in_zotero"] for row in bindings), "source_bindings_unique": sum(row["status"] == "matched" for row in bindings), "source_binding_exemptions": sum(not row["binding_required"] for row in bindings), "missing_source_count": len(missing_source_items), "missing_wiki_source_tags": len(missing_wiki_tags), "binding_details_included": include_details, "bindings_returned": len(returned_bindings), "coverage": "subset" if subset else "all", **snapshot})
        result["bindings"] = returned_bindings
        if report:
            report_items = items if include_details else [*items, *missing_source_items, *missing_wiki_tags]
            report_result = result | {"bindings": bindings, "items": report_items}
            result["report_path"] = self._write_report(report, report_result)
        return result

    def backfill(self, scope: str = "all", collection_key: str | None = None, from_report: str | None = None, dry_run: bool = True, yes: bool = False) -> dict:
        audit = self.audit(scope=scope, collection_key=collection_key, detailed=True)
        if not audit["success"]:
            return audit | {"action": "backfill", "dry_run": dry_run}
        keys = {row.get("key") for row in audit["items"] if row.get("status") == "missing-source" and row.get("key")}
        keys |= self._keys_from_report(from_report)
        if not dry_run and not yes:
            return self._result("backfill", scope, False, dry_run=False, errors=[{"code": "confirmation-required", "message": "写入前必须使用 --yes"}])
        rows = []
        for key in sorted(keys):
            try:
                rows.append(self.items.add(key, dry_run=dry_run))
            except Exception as exc:
                rows.append({"success": False, "key": key, "error": str(exc)})
        return self._result("backfill", scope, all(row.get("success") for row in rows), dry_run=dry_run, items=rows, stats={"planned": len(keys)})

    def bind(self, source_file: str, item_key: str, dry_run: bool = True, yes: bool = False) -> dict:
        source = self._source_file(source_file)
        if source.get("success") is False:
            return source | {"action": "bind", "dry_run": dry_run}
        item = self.items.zotero_item(item_key)
        if not item:
            return self._result("bind", "source", False, dry_run=dry_run, errors=[{"code": "invalid-item-key", "message": item_key}])
        conflicts = self._metadata_conflicts(source, item)
        if conflicts:
            return self._result("bind", "source", False, dry_run=dry_run, conflicts=[self._issue("conflict", "bind-metadata-conflict", source=source, key=item["key"], evidence=conflicts)])
        if not dry_run and not yes:
            return self._result("bind", "source", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "写入前必须使用 --yes"}])
        changes = self._zotero_fields(item, source)
        if not dry_run:
            self._update_source(source["path"], changes)
        return self._result("bind", "source", True, dry_run=dry_run, items=[{"file": source["file"], "changes": changes}])

    def reparent(
        self,
        attachment_key: str,
        from_parent_item_key: str,
        parent_item_key: str,
        dry_run: bool = True,
        yes: bool = False,
    ) -> dict:
        """Move one existing Zotero attachment between verified top-level items."""
        attachment_key = normalize_key(attachment_key)
        from_key = normalize_key(from_parent_item_key)
        parent_key = normalize_key(parent_item_key)
        keys = (attachment_key, from_key, parent_key)
        if any(not KEY_RE.fullmatch(key) for key in keys) or len(set(keys)) != 3:
            return self._result("reparent", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "invalid-item-keys", "message": "必须提供三个不同的 8 位 Zotero key"}])
        if not dry_run and not yes:
            return self._result("reparent", "zotero-attachments", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "改挂附件前必须显式使用 --yes"}])

        try:
            attachment = self.client.zotero_web_get(f"/items/{urllib.parse.quote(attachment_key)}")
            data = attachment.get("data", attachment) if isinstance(attachment, dict) else {}
            if not data or data.get("itemType") != "attachment":
                return self._result("reparent", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "not-an-attachment", "message": f"{attachment_key} 不是 Zotero 附件"}])
            current_parent = normalize_key(data.get("parentItem"))
            if current_parent != from_key:
                return self._result("reparent", "zotero-attachments", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "attachment-parent-mismatch", "attachment_key": attachment_key, "expected_parent_item_key": from_key, "actual_parent_item_key": current_parent}])

            old_parent = self.items.zotero_item(from_key, strict=True)
            new_parent = self.items.zotero_item(parent_key, strict=True)
            if not old_parent or not new_parent:
                return self._result("reparent", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "parent-item-not-found", "message": "当前父项或目标父项不存在、已删除或不是顶层书目"}])
            version = attachment.get("version") if isinstance(attachment, dict) else None
            if version is None:
                return self._result("reparent", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "attachment-version-missing", "message": "附件缺少版本号，无法执行并发安全更新"}])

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
                return self._result("reparent", "zotero-attachments", True, dry_run=True, consistent=True, items=[preview])

            self.client.zotero_web_patch(
                f"/items/{urllib.parse.quote(attachment_key)}",
                {"parentItem": parent_key},
                version=version,
            )
            updated = self.client.zotero_web_get(f"/items/{urllib.parse.quote(attachment_key)}")
            updated_data = updated.get("data", updated) if isinstance(updated, dict) else {}
            actual_parent = normalize_key(updated_data.get("parentItem"))
            if actual_parent != parent_key:
                return self._result("reparent", "zotero-attachments", False, dry_run=False, consistent=False, items=[preview | {"actual_parent_item_key": actual_parent}], errors=[{"code": "readback-mismatch", "message": "Zotero 回读的附件父项与目标不一致；请人工检查，不要重复提交"}])
            return self._result("reparent", "zotero-attachments", True, dry_run=False, consistent=True, items=[preview | {"verified_parent_item_key": actual_parent}])
        except Exception as exc:
            return self._result("reparent", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "reparent-failed", "message": str(exc)}])

    def detach(
        self,
        attachment_key: str,
        from_parent_item_key: str,
        dry_run: bool = True,
        yes: bool = False,
    ) -> dict:
        """Detach one verified file attachment from its current top-level item."""
        attachment_key = normalize_key(attachment_key)
        from_key = normalize_key(from_parent_item_key)
        if not KEY_RE.fullmatch(attachment_key) or not KEY_RE.fullmatch(from_key) or attachment_key == from_key:
            return self._result("detach", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "invalid-item-keys", "message": "必须提供不同的 8 位 Zotero 附件 key 和当前父项 key"}])
        if not dry_run and not yes:
            return self._result("detach", "zotero-attachments", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "解绑附件前必须显式使用 --yes"}])

        try:
            attachment = self.client.zotero_web_get(f"/items/{urllib.parse.quote(attachment_key)}")
            data = attachment.get("data", attachment) if isinstance(attachment, dict) else {}
            if not data or data.get("itemType") != "attachment":
                return self._result("detach", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "not-an-attachment", "message": f"{attachment_key} 不是 Zotero 附件"}])

            link_mode = data.get("linkMode")
            is_file = link_mode in {"imported_file", "linked_file"}
            is_pdf_snapshot = link_mode == "imported_url" and str(data.get("contentType") or "").lower() == "application/pdf"
            if not (is_file or is_pdf_snapshot):
                return self._result("detach", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "unsupported-top-level-attachment", "message": "仅支持 Zotero 可作为顶层项的文件附件或 PDF 导入快照"}])

            current_parent_value = data.get("parentItem")
            current_parent = "" if current_parent_value is None or current_parent_value is False or current_parent_value == "" else normalize_key(current_parent_value)
            if current_parent != from_key:
                return self._result("detach", "zotero-attachments", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "attachment-parent-mismatch", "attachment_key": attachment_key, "expected_parent_item_key": from_key, "actual_parent_item_key": current_parent or None}])

            old_parent = self.items.zotero_item(from_key, strict=True)
            if not old_parent:
                return self._result("detach", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "parent-item-not-found", "message": "当前父项不存在、已删除或不是顶层书目"}])
            version = attachment.get("version") if isinstance(attachment, dict) else None
            if version is None:
                return self._result("detach", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "attachment-version-missing", "message": "附件缺少版本号，无法执行并发安全更新"}])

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
                return self._result("detach", "zotero-attachments", True, dry_run=True, consistent=True, items=[preview])

            self.client.zotero_web_patch(
                f"/items/{urllib.parse.quote(attachment_key)}",
                {"parentItem": False},
                version=version,
            )
            updated = self.client.zotero_web_get(f"/items/{urllib.parse.quote(attachment_key)}")
            updated_data = updated.get("data", updated) if isinstance(updated, dict) else {}
            parent_value = updated_data.get("parentItem")
            actual_parent = "" if parent_value is None or parent_value is False or parent_value == "" else normalize_key(parent_value)
            if actual_parent:
                return self._result("detach", "zotero-attachments", False, dry_run=False, consistent=False, items=[preview | {"actual_parent_item_key": actual_parent}], errors=[{"code": "readback-mismatch", "message": "Zotero 回读的附件仍有关联父项；请人工检查，不要重复提交"}])
            return self._result("detach", "zotero-attachments", True, dry_run=False, consistent=True, items=[preview | {"verified_parent_item_key": None}])
        except Exception as exc:
            return self._result("detach", "zotero-attachments", False, dry_run=dry_run, errors=[{"code": "detach-failed", "message": str(exc)}])

    def remove(self, keep_item_key: str, remove_item_key: str, dry_run: bool = True, yes: bool = False) -> dict:
        """按版本条件删除已证明重复且无依赖的单条 Zotero 记录。"""
        keep_key, remove_key = normalize_key(keep_item_key), normalize_key(remove_item_key)
        if not KEY_RE.fullmatch(keep_key) or not KEY_RE.fullmatch(remove_key) or keep_key == remove_key:
            return self._result("remove", "zotero-items", False, dry_run=dry_run, errors=[{"code": "invalid-item-keys", "message": "必须提供两个不同的 8 位 Zotero item key"}])
        if not dry_run and not yes:
            return self._result("remove", "zotero-items", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "删除前必须显式使用 --yes"}])

        try:
            keep = self.items.zotero_item(keep_key, strict=True)
            remove = self.items.zotero_item(remove_key, strict=True)
            if not keep or not remove:
                raise RuntimeError("一条或两条 item 不存在、已删除或不是顶层书目")
            keep_data, remove_data = keep["data"], remove["data"]
            keep_ids = self._record_identifiers(keep_data)
            remove_ids = self._record_identifiers(remove_data)
            shared = {key: value for key, value in keep_ids.items() if value and value == remove_ids.get(key)}
            if not shared:
                return self._result("remove", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "no-shared-strong-identifier", "keep_item_key": keep_key, "remove_item_key": remove_key}])
            if any(keep_ids.get(key) and remove_ids.get(key) and keep_ids[key] != remove_ids[key] for key in ("doi", "arxiv", "pmid", "isbn")):
                return self._result("remove", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "strong-identifier-mismatch", "keep_item_key": keep_key, "remove_item_key": remove_key}])

            ignored = {"key", "version", "dateAdded", "dateModified"}
            keep_fields = {key: value for key, value in keep_data.items() if key not in ignored}
            remove_fields = {key: value for key, value in remove_data.items() if key not in ignored}
            if keep_fields != remove_fields:
                differing = sorted(key for key in set(keep_fields) | set(remove_fields) if keep_fields.get(key) != remove_fields.get(key))
                return self._result("remove", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "editable-fields-differ", "keep_item_key": keep_key, "remove_item_key": remove_key, "evidence": {"fields": differing}}])

            children = self.client.zotero_web_get(f"/items/{urllib.parse.quote(remove_key)}/children")
            if not isinstance(children, list) or children:
                return self._result("remove", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "remove-item-has-children", "remove_item_key": remove_key, "evidence": {"child_count": len(children) if isinstance(children, list) else None}}])

            bound_sources = [row["file"] for row in self.binding_sources() if row["zotero_item_key"] == remove_key]
            if bound_sources:
                return self._result("remove", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "remove-item-still-source-bound", "remove_item_key": remove_key, "evidence": {"sources": bound_sources}}])

            plan = {"keep_item_key": keep_key, "remove_item_key": remove_key, "shared_identifiers": shared, "version": remove.get("version"), "operation": "delete"}
            if dry_run:
                return self._result("remove", "zotero-items", True, dry_run=True, items=[plan])
            self.client.zotero_web_delete(f"/items/{urllib.parse.quote(remove_key)}", remove.get("version"))
            active = self.client.zotero_web_get(f"/items?itemKey={urllib.parse.quote(remove_key)}")
            active_keys = {normalize_key(row.get("key") or row.get("data", {}).get("key")) for row in active} if isinstance(active, list) else set()
            deleted = self.client.zotero_web_get("/deleted?since=0")
            deleted_keys = {normalize_key(key) for key in (deleted.get("items") or [])} if isinstance(deleted, dict) else set()
            if remove_key in active_keys or remove_key not in deleted_keys:
                raise RuntimeError("Zotero 删除回读未能确认活动项已移除且删除记录已登记")
            return self._result("remove", "zotero-items", True, dry_run=False, items=[plan | {"verified_deleted": True}])
        except Exception as exc:
            return self._result("remove", "zotero-items", False, dry_run=dry_run, errors=[{"code": "duplicate-preflight-failed", "message": str(exc)}])

    def merge(
        self,
        keep_item_key: str,
        remove_item_key: str,
        prefer_keep_fields: list[str] | None = None,
        prefer_remove_fields: list[str] | None = None,
        dry_run: bool = True,
        yes: bool = False,
    ) -> dict:
        """合并明确指定的两个重复顶层条目，再按版本条件删除重复项。"""
        keep_key, remove_key = normalize_key(keep_item_key), normalize_key(remove_item_key)
        if not KEY_RE.fullmatch(keep_key) or not KEY_RE.fullmatch(remove_key) or keep_key == remove_key:
            return self._result("merge", "zotero-items", False, dry_run=dry_run, errors=[{"code": "invalid-item-keys", "message": "必须提供两个不同的 8 位 Zotero item key"}])
        if not dry_run and not yes:
            return self._result("merge", "zotero-items", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "合并与删除前必须显式使用 --yes"}])

        prefer_keep = set(prefer_keep_fields or [])
        prefer_remove = set(prefer_remove_fields or [])
        if prefer_keep & prefer_remove:
            return self._result("merge", "zotero-items", False, dry_run=dry_run, errors=[{"code": "field-resolution-conflict", "message": "同一字段不能同时选择保留项和移除项"}])

        try:
            keep = self.items.zotero_item(keep_key, strict=True)
            remove = self.items.zotero_item(remove_key, strict=True)
            if not keep or not remove:
                raise RuntimeError("一条或两条 item 不存在、已删除或不是顶层书目")
            keep_data, remove_data = keep["data"], remove["data"]
            if keep_data.get("itemType") != remove_data.get("itemType"):
                return self._result("merge", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "item-type-mismatch", "keep_item_key": keep_key, "remove_item_key": remove_key, "evidence": {"keep": keep_data.get("itemType"), "remove": remove_data.get("itemType")}}])

            keep_ids = self._record_identifiers(keep_data)
            remove_ids = self._record_identifiers(remove_data)
            shared = {key: value for key, value in keep_ids.items() if value and value == remove_ids.get(key)}
            if any(keep_ids.get(key) and remove_ids.get(key) and keep_ids[key] != remove_ids[key] for key in ("doi", "arxiv", "pmid", "isbn")):
                return self._result("merge", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "strong-identifier-mismatch", "keep_item_key": keep_key, "remove_item_key": remove_key}])
            if not shared:
                return self._result("merge", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "no-shared-strong-identifier", "keep_item_key": keep_key, "remove_item_key": remove_key}])

            children = self.client.zotero_web_get(f"/items/{urllib.parse.quote(remove_key)}/children")
            if not isinstance(children, list) or children:
                return self._result("merge", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "merge-item-has-children", "remove_item_key": remove_key, "evidence": {"child_count": len(children) if isinstance(children, list) else None}}])
            bound_sources = [row["file"] for row in self.binding_sources() if row["zotero_item_key"] == remove_key]
            if bound_sources:
                return self._result("merge", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "merge-item-still-source-bound", "remove_item_key": remove_key, "evidence": {"sources": bound_sources}}])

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
                return self._result("merge", "zotero-items", False, dry_run=dry_run, errors=[{"code": "unused-field-resolution", "message": f"指定的字段不是待裁定冲突字段：{', '.join(sorted(unused_preferences))}"}])
            if conflicts:
                return self._result("merge", "zotero-items", False, dry_run=dry_run, conflicts=[{"status": "conflict", "issue": "merge-field-resolution-required", "keep_item_key": keep_key, "remove_item_key": remove_key, "evidence": {"fields": conflicts}, "recommendation": "逐个使用 --prefer-keep-field 或 --prefer-remove-field 指定字段取值"}])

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
                return self._result("merge", "zotero-items", True, dry_run=True, items=[plan], stats={"fields_merged": len(patch), "written": False})
            if patch:
                keep_version = keep.get("version") or keep_data.get("version")
                if keep_version is None:
                    return self._result("merge", "zotero-items", False, dry_run=True, errors=[{"code": "missing-keep-version", "message": "保留 item 缺少版本号，禁止合并写入"}], items=[plan])
                self.client.zotero_web_patch(f"/items/{urllib.parse.quote(keep_key)}", patch, version=keep_version)
                kept_after = self.client.zotero_web_get(f"/items/{urllib.parse.quote(keep_key)}")
                kept_data = kept_after.get("data", kept_after) if isinstance(kept_after, dict) else {}
                mismatches = [field for field, value in patch.items() if kept_data.get(field) != value]
                if mismatches:
                    return self._result("merge", "zotero-items", False, dry_run=False, items=[plan | {"keep_updated": True, "verified_merged": False, "mismatch_fields": mismatches, "remove_deleted": False}], errors=[{"code": "merge-readback-mismatch", "message": "保留项字段回读不一致；重复项未删除"}])

            remove_version = remove.get("version") or remove_data.get("version")
            if remove_version is None:
                return self._result("merge", "zotero-items", False, dry_run=False, items=[plan | {"keep_updated": bool(patch), "verified_merged": True, "remove_deleted": False}], errors=[{"code": "missing-remove-version", "message": "移除 item 缺少版本号；保留项已合并，重复项未删除"}])
            self.client.zotero_web_delete(f"/items/{urllib.parse.quote(remove_key)}", remove_version)
            active = self.client.zotero_web_get(f"/items?itemKey={urllib.parse.quote(remove_key)}")
            active_keys = {normalize_key(row.get("key") or row.get("data", {}).get("key")) for row in active} if isinstance(active, list) else set()
            deleted = self.client.zotero_web_get("/deleted?since=0")
            deleted_keys = {normalize_key(key) for key in (deleted.get("items") or [])} if isinstance(deleted, dict) else set()
            if remove_key in active_keys or remove_key not in deleted_keys:
                return self._result("merge", "zotero-items", False, dry_run=False, items=[plan | {"keep_updated": bool(patch), "verified_merged": True, "remove_deleted": False}], errors=[{"code": "merge-delete-readback-failed", "message": "主项合并已回读，重复项删除状态未能验证"}])
            return self._result("merge", "zotero-items", True, dry_run=False, items=[plan | {"keep_updated": bool(patch), "verified_merged": True, "verified_deleted": True}], stats={"fields_merged": len(patch), "written": bool(patch)})
        except Exception as exc:
            return self._result("merge", "zotero-items", False, dry_run=dry_run, errors=[{"code": "merge-preflight-or-write-failed", "message": str(exc)}])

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
            merged = InteroperabilityManager._merge_creators(keep_value, remove_value)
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
            left_identity = (clean(left.get("creatorType")), normalize_title(left.get("lastName") or left.get("name")))
            right_identity = (clean(right.get("creatorType")), normalize_title(right.get("lastName") or right.get("name")))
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

    def refresh(self, source_file: str | None = None, item_key: str | None = None, from_report: str | None = None, dry_run: bool = True, yes: bool = False) -> dict:
        targets = [self._source_file(source_file)] if source_file else [row for row in self.sources() if not item_key or row["zotero_item_key"] == normalize_key(item_key)]
        if from_report:
            wanted = self._keys_from_report(from_report)
            targets = [row for row in self.sources() if row["zotero_item_key"] in wanted]
        targets = [row for row in targets if not isinstance(row, dict) or "success" not in row]
        if not targets:
            return self._result("refresh", "source", False, dry_run=dry_run, errors=[{"code": "source-not-found", "message": "未找到待刷新 source"}])
        if not dry_run and not yes:
            return self._result("refresh", "source", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "写入前必须使用 --yes"}])
        rows = []
        for source in targets:
            item = self.items.zotero_item(source["zotero_item_key"])
            if not item:
                rows.append({"file": source["file"], "success": False, "error": "invalid zotero item"})
                continue
            changes = self._zotero_fields(item, source)
            if not dry_run:
                self._update_source(source["path"], changes)
            rows.append({"file": source["file"], "success": True, "changes": changes})
        return self._result("refresh", "source", all(x["success"] for x in rows), dry_run=dry_run, items=rows)

    def publish(self, source_file: str, ris: str | None = None, bibtex: str | None = None, dry_run: bool = True, yes: bool = False) -> dict:
        source = self._source_file(source_file)
        if source.get("success") is False:
            return source | {"action": "publish", "dry_run": dry_run}
        if source["zotero_item_key"] and self.items.zotero_item(source["zotero_item_key"]):
            return self._result("publish", "source", False, dry_run=dry_run, conflicts=[self._issue("duplicate", "source-already-has-valid-zotero-item", source=source, key=source["zotero_item_key"], recommendation="无需重复创建；如需修复请使用 refresh 或 bind")])
        if not (ris or bibtex):
            return self._result("publish", "source", False, dry_run=dry_run, errors=[{"code": "verified-metadata-required", "message": "publish 需要经核验的 RIS 或 BibTeX；正文候选标识符不能创建 Zotero 条目"}])
        external = self._parse_exchange(ris, bibtex)
        if not external.get("itemType"):
            return self._result("publish", "source", False, dry_run=dry_run, errors=[{"code": "unsupported-item-type", "message": "无法识别 RIS/BibTeX 文献类型，已阻止创建 Zotero 条目"}])
        exchange_conflicts = self._exchange_conflicts(source, external)
        if exchange_conflicts:
            return self._result("publish", "source", False, dry_run=dry_run, conflicts=[self._issue("conflict", "source-exchange-metadata-conflict", source=source, evidence=exchange_conflicts, recommendation="更换与 source 一致的 RIS/BibTeX，或先修正 source 元数据")])
        ids = source["identifiers"] | external["identifiers"]
        strong = next((ids[k] for k in ("doi", "arxiv", "pmid", "isbn") if ids.get(k)), "")
        if not strong:
            return self._result("publish", "source", False, dry_run=dry_run, errors=[{"code": "strong-identifier-required", "message": "需要 DOI、arXiv、PMID、ISBN 或正式 RIS/BibTeX"}])
        try:
            duplicate = self._find_duplicate_item(ids)
        except Exception as exc:
            return self._result("publish", "source", False, dry_run=dry_run, errors=[{"code": "duplicate-check-failed", "message": f"Zotero 强标识符重复检查失败，已阻止创建：{exc}"}])
        if duplicate:
            return self._result("publish", "source", False, dry_run=dry_run, conflicts=[self._issue("duplicate", "zotero-identifier-exists", source=source, key=duplicate["key"], recommendation="使用 bind 绑定既有条目")])
        payload = self._zotero_payload(source, external)
        if not dry_run and not yes:
            return self._result("publish", "source", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "写入前必须使用 --yes"}], items=[{"payload": payload}])
        if dry_run:
            return self._result("publish", "source", True, dry_run=True, items=[{"file": source["file"], "payload": payload}])
        created = self.items.zotero_create_item(payload)
        key = normalize_key(created.get("key"))
        if not key:
            return self._result("publish", "source", False, dry_run=False, errors=[{"code": "zotero-create-no-key", "message": "Zotero 已响应但未返回 item key", "response": created}])
        item = self.items.zotero_item(key)
        try:
            self._update_source(source["path"], self._zotero_fields(item, source))
        except Exception as exc:
            return self._result("publish", "source", False, dry_run=False, errors=[{"code": "source-write-failed", "message": str(exc), "created_item_key": key}])
        return self._result("publish", "source", True, dry_run=False, items=[{"file": source["file"], "zotero_item_key": key}])

    def _find_duplicate_item(self, ids: dict) -> dict | None:
        """按强标识符查询 Zotero；搜索或分页异常时由调用方阻止创建。"""
        for field in ("doi", "arxiv", "pmid", "isbn"):
            identifier = clean(ids.get(field))
            if not identifier:
                continue
            start = 0
            seen_pages: set[tuple[str, ...]] = set()
            while True:
                query = urllib.parse.urlencode({"q": identifier, "qmode": "everything", "limit": 100, "start": start})
                rows = self.client.zotero_web_get(f"/items?{query}")
                if not isinstance(rows, list):
                    raise RuntimeError(f"Zotero 对 {field} 查询返回了非列表数据")
                keys = tuple(clean(row.get("key")) for row in rows if isinstance(row, dict))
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

    def tag(self, from_report: str | None = None, dry_run: bool = True, yes: bool = False) -> dict:
        audit = self.audit(detailed=True)
        if not audit["success"]:
            return audit | {"action": "tag", "dry_run": dry_run}
        keys = self._keys_from_report(from_report)
        rows = [row for row in audit["items"] if row.get("issue") == "missing-wiki-tag" and (not keys or row.get("key") in keys)]
        if not dry_run and not yes:
            return self._result("tag", "all", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "写入前必须使用 --yes"}], items=rows)
        output = []
        for row in rows:
            source = next((x for x in self.sources() if x["file"] == row["file"]), None)
            tag = f"wiki:source.{source['id'].removeprefix('source.')}" if source else ""
            if not dry_run:
                self.items.zotero_add_tag(row["key"], tag)
            output.append({"success": True, "key": row["key"], "tag": tag})
        return self._result("tag", "all", True, dry_run=dry_run, items=output)

    def _resolve_citation(self, citation, synthesis, source_by_file, source_by_identifier, by_key, zotero_by_identifier, by_citekey, items, conflicts):
        source_matches = [source_by_file[citation["source_file"]]] if citation.get("source_file") in source_by_file else []
        for field in ("doi", "arxiv", "pmid", "isbn"):
            source_matches.extend(source_by_identifier[field].get(citation.get(field), []))
        source_keys = {row["file"] for row in source_matches}
        source = source_matches[0] if len(source_keys) == 1 else None
        if len(source_keys) > 1:
            conflicts.append(self._issue("conflict", "synthesis-citation-sources-disagree", evidence={"synthesis": synthesis["file"], **citation, "source_files": sorted(source_keys)}, recommendation="人工核验引文的强标识符与 source 绑定"))
            return
        resolved = []
        if citation.get("key") and by_key.get(normalize_key(citation["key"])): resolved.append(by_key[normalize_key(citation["key"])])
        for field in ("doi", "arxiv", "pmid", "isbn"):
            resolved.extend(zotero_by_identifier[field].get(citation.get(field), []))
        if citation.get("citekey"): resolved.extend(by_citekey.get(citation["citekey"], []))
        if source and source["zotero_item_key"] in by_key: resolved.append(by_key[source["zotero_item_key"]])
        keys = {row["key"] for row in resolved}
        if len(keys) > 1:
            conflicts.append(self._issue("conflict", "synthesis-citation-identities-disagree", source=source, evidence={"synthesis": synthesis["file"], **citation, "resolved_item_keys": sorted(keys)}, recommendation="人工核验 source link、DOI、item key 与 citekey"))
            return
        item = resolved[0] if resolved else None
        if source and item:
            linked = by_key.get(source["zotero_item_key"])
            identities = {row["key"] for row in (item, linked) if row}
            if len(identities) == 1:
                return
            conflicts.append(self._issue("conflict", "synthesis-citation-identities-disagree", source=source, evidence={"synthesis": synthesis["file"], **citation, "resolved_item_keys": sorted(identities)}, recommendation="人工核验 source link、DOI、item key 与 citekey"))
            return
        evidence = {"synthesis": synthesis["file"], **citation}
        if item and not source:
            items.append(self._issue("missing-source", "synthesis-citation-without-source", key=item["key"], evidence=evidence, recommendation="使用 backfill 创建 source"))
        elif source and not item:
            items.append(self._issue("missing-zotero", "synthesis-source-without-zotero", source=source, evidence=evidence, recommendation="核验后 publish 或 bind"))
        else:
            items.append(self._issue("unresolved", "synthesis-citation-unresolved", evidence=evidence, recommendation="补充强标识符或 source wikilink"))

    def _metadata_conflicts(self, source, item):
        issues = []
        left, right = source["identifiers"], item["identifiers"]
        for field in ("doi", "arxiv", "pmid", "isbn"):
            if left.get(field) and right.get(field) and left[field] != right[field]:
                issues.append({"field": field, "source": left[field], "zotero": right[field]})
        aliases = {normalize_title(value) for value in source["metadata"].get("aliases") or []}
        if normalize_title(source["title"]) and normalize_title(item["title"]) and normalize_title(source["title"]) != normalize_title(item["title"]) and normalize_title(item["title"]) not in aliases:
            issues.append({"field": "title", "source": source["title"], "zotero": item["title"]})
        return issues

    def _source_file(self, file):
        if not file:
            return self._result("source", "source", False, errors=[{"code": "source-file-required", "message": "需要 --source-file"}])
        try:
            path = wiki_path(self.m.wiki_root, file, "sources", suffixes={".md"})
            if not path.is_file():
                raise ValueError("来源页不存在")
        except ValueError:
            return self._result("source", "source", False, errors=[{"code": "source-not-found", "message": "需要 sources/ 中的普通 Markdown 文件"}])
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
        meta, body = frontmatter(text)
        return {"file": self.m.rel(path), "path": path, "id": clean(meta.get("id")), "title": clean(meta.get("title")), "zotero_item_key": normalize_key(meta.get("zotero_item_key")), "metadata": meta, "body": body, "identifiers": identifiers(meta, body), "year": item_year(meta.get("year") or meta.get("date")), "first_author": self._first_author(meta)}

    def _update_source(self, path, changes):
        path = wiki_path(self.m.wiki_root, path, "sources", suffixes={".md"})
        text = path.read_text(encoding="utf-8-sig")
        meta, body = frontmatter(text)
        changes = dict(changes)
        meta.update({key: value for key, value in changes.items() if value not in (None, "", [])})
        meta["updatedAt"] = now()
        ordered_meta = {}
        for key in ("title", "pageType", "id", "createdAt", "updatedAt", "zotero_item_key", "zotero_type", "raw_path"):
            if key in meta:
                ordered_meta[key] = meta[key]
        ordered_meta.update({key: value for key, value in meta.items() if key not in ordered_meta})
        front = yaml.safe_dump(ordered_meta, allow_unicode=True, sort_keys=False, default_flow_style=False).strip()
        atomic_write(self.m.wiki_root, Path(path), f"---\n{front}\n---\n{body.lstrip(chr(10))}")
        verified, _ = frontmatter(Path(path).read_text(encoding="utf-8-sig"))
        if verified.get("zotero_item_key") != meta.get("zotero_item_key"):
            raise RuntimeError("source frontmatter write verification failed")

    def _zotero_fields(self, item, source=None):
        data = item.get("data", item)
        ids = item["identifiers"]
        item_type = data.get("itemType")
        kind = item_kind(item_type)
        existing = clean((source or {}).get("metadata", {}).get("zotero_type"))
        compatible = {
            "journalArticle": {"paper", "review", "meta-analysis"},
            "dataset": {"dataset"},
            "report": {"report", "lecture-notes", "dataset"},
            "manuscript": {"paper", "review", "meta-analysis", "preprint", "lecture-notes", "report", "thesis"},
        }
        if existing in compatible.get(item_type, set()):
            kind = existing
        result = {"title": item["title"], "zotero_item_key": item["key"], "zotero_citekey": item.get("citekey"), "zotero_doi": ids.get("doi")}
        if kind is not None:
            result["zotero_type"] = kind
        return result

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

    def _citation(self, path, text, kind, raw, key="", citekey="", doi="", arxiv="", pmid="", isbn="", source_file="", offset=0):
        line = text[:offset].count("\n") + 1 if offset else next((i for i, line in enumerate(text.splitlines(), 1) if raw in line), 1)
        return {"kind": kind, "raw": raw, "line": line, "key": normalize_key(key), "citekey": clean(citekey), "doi": normalize_doi(doi), "arxiv": normalize_arxiv(arxiv), "pmid": normalize_pmid(pmid), "isbn": normalize_isbn(isbn), "source_file": source_file}

    def _id_from_text(self, value):
        lower = value.lower()
        raw = value.split("/", 1)[-1] if "/" in value else value
        return {
            "doi": normalize_doi(value) if "doi/" in lower or "10." in value else "",
            "arxiv": normalize_arxiv(raw) if lower.startswith("arxiv/") else "",
            "pmid": normalize_pmid(raw) if lower.startswith("pmid/") else "",
            "isbn": normalize_isbn(raw) if lower.startswith("isbn/") else "",
            "key": "", "citekey": "",
        }

    def _index(self, rows, field):
        result = {}
        for row in rows:
            value = row.get(field) or row.get("identifiers", {}).get(field)
            if value:
                result.setdefault(value, []).append(row)
        return result

    def _first_author(self, meta):
        creators = meta.get("creators") or []
        if creators and isinstance(creators[0], dict):
            return clean(creators[0].get("lastName") or creators[0].get("name"))
        return ""

    def _issue(self, status, issue, source=None, **extra):
        result = {"status": status, "issue": issue}
        if source:
            result.update({"file": source["file"], "source_id": source["id"], "title": source["title"], "identifiers": source["identifiers"]})
        result.update(extra)
        return result

    def _result(self, action, scope, success, dry_run=False, consistent=None, items=None, conflicts=None, errors=None, stats=None):
        return {"success": success, "action": action, "dry_run": dry_run, "snapshot_at": now(), "scope": scope, "consistent": consistent, "stats": stats or {}, "items": items or [], "conflicts": conflicts or [], "errors": errors or [], "report_path": None}

    def _write_report(self, report, result):
        path = wiki_path(self.m.wiki_root, report, "reports", suffixes={".md"})
        path.parent.mkdir(parents=True, exist_ok=True)
        timestamp = now()
        rows = ["---", "title: Researcher Zotero 与 source 绑定审计", "pageType: report", f"id: report.researcher-zotero-audit-{datetime.now().strftime('%Y%m%d')}", f'createdAt: "{timestamp}"', f'updatedAt: "{timestamp}"', "scope: zotero-sources-binding", "---", "", "# Researcher Zotero 与 source 绑定审计", "", f"快照：{result['snapshot_at']}", f"一致性：{'通过' if result['consistent'] else '存在问题'}", "", "## 统计", "", "```json", json.dumps(result["stats"], ensure_ascii=False, indent=2), "```", "", "## Source item key 核对", "", "| Source | Zotero item key | Zotero 匹配数 | Source 绑定数 | 状态 |", "|---|---|---:|---:|---|"]
        for row in result.get("bindings", []):
            source_file = row["file"].replace("|", "\\|")
            rows.append(f"| {source_file} | {row['zotero_item_key']} | {row['zotero_match_count']} | {row['source_binding_count']} | {row['status']} |")
        rows.extend(["", "## 问题与证据", "", "| 状态 | 问题 | 文件/Key | 证据 | 建议 |", "|---|---|---|---|---|"])
        for row in [*result["items"], *result["conflicts"]]:
            evidence = json.dumps(row.get("evidence") or row.get("identifiers") or {}, ensure_ascii=False).replace("|", "\\|")
            rows.append(f"| {row.get('status')} | {row.get('issue')} | {row.get('file') or row.get('key') or ''} | {evidence} | {row.get('recommendation', '')} |")
        rows.extend(["", "## 操作错误", ""])
        if result["errors"]:
            for error in result["errors"]:
                rows.append(f"- `{error.get('code', 'error')}`：{error.get('message', '')}")
        else:
            rows.append("- 无。")
        rows.extend(["", "## 限制", "", "- 本报告仅记录 API 快照时可见的绑定关系，不核验题录或正文。"])
        path.write_text("\n".join(rows), encoding="utf-8")
        return self.m.rel(path)

    def _keys_from_report(self, report):
        if not report: return set()
        path = wiki_path(self.m.wiki_root, report, "reports", suffixes={".md", ".json"})
        if not path.exists(): return set()
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
        if path.suffix.lower() == ".json":
            try:
                data = json.loads(text)
                return {normalize_key(row.get("key")) for row in [*(data.get("items") or []), *(data.get("conflicts") or [])] if normalize_key(row.get("key"))}
            except json.JSONDecodeError:
                return set()
        return {match.group(1) for match in re.finditer(r"\b([A-Z0-9]{8})\b", text.upper())}
