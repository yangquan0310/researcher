"""Zotero 与 source 的绑定审计及受控互通实现。"""

from __future__ import annotations

import json
import re
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from scripts.utils import frontmatter


CHILD_TYPES = {"attachment", "note", "annotation"}
KEY_RE = re.compile(r"^[A-Z0-9]{8}$")
DOI_RE = re.compile(r"(?:doi:\s*|https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/[-._;()/:a-z0-9]+)", re.I)
ARXIV_RE = re.compile(r"(?:arxiv:\s*)?((?:\d{4}\.\d{4,5}|[a-z-]+/\d{7})(?:v\d+)?)", re.I)
PMID_RE = re.compile(r"(?:pmid:\s*)?(\d{4,10})", re.I)
ISBN_RE = re.compile(r"(?:isbn(?:-1[03])?:?\s*)?([0-9Xx][0-9Xx -]{8,20}[0-9Xx])")
WIKILINK_RE = re.compile(r"!?(?:\[\[)([^\]|#]+)")
ARXIV_CANDIDATE_RE = re.compile(r"\barxiv:\s*([^\s,;]+)", re.I)
PMID_CANDIDATE_RE = re.compile(r"\bpmid:\s*(\d{4,10})", re.I)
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

    def binding_sources(self) -> list[dict]:
        """审计只读取 source 的关联字段，不提取题录或正文。"""
        rows: list[dict] = []
        for path in self.m.files(self.m.sources_dir):
            meta, _ = frontmatter(path.read_text(encoding="utf-8-sig", errors="ignore"))
            raw_key = clean(meta.get("zotero_item_key"))
            rows.append({
                "file": self.m.rel(path),
                "id": clean(meta.get("id")),
                "zotero_item_key": normalize_key(raw_key),
                "raw_zotero_item_key": raw_key,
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
                "year": self.m.year(meta.get("year") or meta.get("date")),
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

    def audit(self, scope: str = "all", collection_key: str | None = None, report: str | None = None, paths: list[str] | None = None, item_keys: list[str] | None = None) -> dict:
        subset = bool(paths or item_keys)
        if paths:
            try:
                selected_files = {self.m.rel(path) for path in self.m.select_pages(paths, {"sources"})}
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
                    item = self.m.zotero_item(key, strict=True)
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
                zotero, snapshot = self.m.zotero_inventory(collection_key=collection_key)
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
            status = ("missing-key" if not key else "invalid-key-format" if not key_format_valid else "not-found" if zotero_count == 0 else "duplicate-zotero-item" if zotero_count > 1 else "duplicate-source-binding" if source_count > 1 else "matched")
            bindings.append({
                "file": source["file"], "source_id": source["id"], "zotero_item_key": raw_key,
                "zotero_match_count": zotero_count, "source_binding_count": source_count,
                "exists_in_zotero": zotero_count > 0, "unique_in_zotero": zotero_count == 1,
                "unique_source_binding": source_count == 1, "status": status,
            })
            item = by_key.get(key)
            if not key:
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
                items.append(self._issue("confirmed", "missing-wiki-tag", file=source["file"], source_id=source["id"], key=item["key"], recommendation="如需反向链接，可使用 tag 补充"))
        for item in zotero:
            if item["key"] not in source_by_key:
                items.append(self._issue("missing-source", "zotero-item-without-source", key=item["key"], recommendation="使用 backfill 预览并创建 source"))
                wiki_tags = self._wiki_source_tags(item)
                if wiki_tags:
                    conflicts.append(self._issue("conflict", "orphan-wiki-source-tag", key=item["key"], evidence={"tags": wiki_tags}, recommendation="核对反向 tag 或补建绑定 source"))
        issue_rows = [*items, *conflicts]
        consistent = not any(row["status"] in {"missing-source", "missing-zotero", "invalid", "conflict", "duplicate", "unresolved"} for row in issue_rows)
        result = self._result("audit", "subset" if subset else scope, True, consistent=consistent, items=items, conflicts=conflicts, stats={"zotero_items": len(zotero), "sources": len(sources), "sources_scanned": len(all_sources), "source_keys_found": sum(row["exists_in_zotero"] for row in bindings), "source_keys_unique_in_zotero": sum(row["unique_in_zotero"] for row in bindings), "source_bindings_unique": sum(row["status"] == "matched" for row in bindings), "coverage": "subset" if subset else "all", **snapshot})
        result["bindings"] = bindings
        if report:
            result["report_path"] = self._write_report(report, result)
        return result

    def backfill(self, scope: str = "all", collection_key: str | None = None, from_report: str | None = None, dry_run: bool = True, yes: bool = False) -> dict:
        audit = self.audit(scope=scope, collection_key=collection_key)
        if not audit["success"]:
            return audit | {"action": "backfill", "dry_run": dry_run}
        keys = {row.get("key") for row in audit["items"] if row.get("status") == "missing-source" and row.get("key")}
        keys |= self._keys_from_report(from_report)
        if not dry_run and not yes:
            return self._result("backfill", scope, False, dry_run=False, errors=[{"code": "confirmation-required", "message": "写入前必须使用 --yes"}])
        rows = []
        for key in sorted(keys):
            try:
                rows.append(self.m.add(key, dry_run=dry_run))
            except Exception as exc:
                rows.append({"success": False, "key": key, "error": str(exc)})
        return self._result("backfill", scope, all(row.get("success") for row in rows), dry_run=dry_run, items=rows, stats={"planned": len(keys)})

    @staticmethod
    def _creator_identity(creators: list[dict]) -> list[tuple[str, str, str]]:
        result = []
        for creator in creators or []:
            role = clean(creator.get("creatorType")).casefold()
            if creator.get("name"):
                name = normalize_title(creator.get("name"))
                result.append((role, "name", name))
                continue
            family = normalize_title(creator.get("lastName"))
            given = clean(creator.get("firstName"))
            if re.search(r"[A-Za-z]", given):
                given_signature = "".join(token[0] for token in re.findall(r"[A-Za-z]+", given)).casefold()
            else:
                given_signature = normalize_title(given)
            result.append((role, family, given_signature))
        return result

    @staticmethod
    def _has_value(value: Any) -> bool:
        if value is None or value == "":
            return False
        if isinstance(value, (list, dict, set, tuple)):
            return bool(value)
        return True

    def _remove_identity_conflicts(self, keep: dict, remove: dict) -> tuple[list[dict], dict]:
        keep_data = keep.get("data") or {}
        remove_data = remove.get("data") or {}
        checks = {
            "itemType": (clean(keep_data.get("itemType")), clean(remove_data.get("itemType"))),
            "title": (normalize_title(keep_data.get("title")), normalize_title(remove_data.get("title"))),
            "doi": (normalize_doi(keep_data.get("DOI")), normalize_doi(remove_data.get("DOI"))),
            "year": (self.m.year(keep_data.get("date")), self.m.year(remove_data.get("date"))),
            "creators": (self._creator_identity(keep_data.get("creators") or []), self._creator_identity(remove_data.get("creators") or [])),
        }
        conflicts = []
        for field, (left, right) in checks.items():
            if not left or left != right:
                conflicts.append({"field": field, "keep": left, "remove": right})
        if not checks["doi"][0]:
            conflicts.append({"field": "doi", "reason": "exact DOI required for duplicate deletion"})
        keep_creators = keep_data.get("creators") or []
        remove_creators = remove_data.get("creators") or []
        for index, (keep_creator, remove_creator) in enumerate(zip(keep_creators, remove_creators)):
            if keep_creator.get("name") or remove_creator.get("name"):
                continue
            keep_first = re.sub(r"[^A-Za-z]", "", clean(keep_creator.get("firstName")))
            remove_first = re.sub(r"[^A-Za-z]", "", clean(remove_creator.get("firstName")))
            if keep_first and remove_first and len(remove_first) > len(keep_first):
                conflicts.append({"field": "creators", "index": index, "reason": "removing item contains more detailed given-name metadata"})

        ignored_fields = {"key", "version", "dateAdded", "dateModified", "itemType", "title", "DOI", "date", "creators", "tags", "collections"}
        for field, value in remove_data.items():
            if field in ignored_fields or not self._has_value(value):
                continue
            keep_value = keep_data.get(field)
            if not self._has_value(keep_value) or keep_value != value:
                conflicts.append({"field": field, "keep": keep_value, "remove": value, "reason": "metadata would be lost or changed"})

        for field in ("tags", "collections"):
            keep_values = keep_data.get(field) or []
            remove_values = remove_data.get(field) or []
            if field == "tags":
                keep_values = {clean(row.get("tag") if isinstance(row, dict) else row) for row in keep_values}
                remove_values = {clean(row.get("tag") if isinstance(row, dict) else row) for row in remove_values}
            else:
                keep_values, remove_values = set(keep_values), set(remove_values)
            missing = sorted(remove_values - keep_values)
            if missing:
                conflicts.append({"field": field, "remove_only": missing, "reason": "metadata would be lost"})

        identity = {
            "itemType": checks["itemType"][0],
            "title": keep_data.get("title"),
            "doi": checks["doi"][0],
            "year": checks["year"][0],
            "creator_count": len(checks["creators"][0]),
            "creator_identity_match": checks["creators"][0] == checks["creators"][1],
        }
        return conflicts, identity

    def remove(self, keep_item_key: str, remove_item_key: str, dry_run: bool = True, yes: bool = False) -> dict:
        keep_key, remove_key = normalize_key(keep_item_key), normalize_key(remove_item_key)
        if not KEY_RE.fullmatch(keep_key) or not KEY_RE.fullmatch(remove_key):
            return self._result("remove", "zotero", False, dry_run=dry_run, errors=[{"code": "invalid-item-key", "message": "item keys must contain 8 letters or digits"}])
        if keep_key == remove_key:
            return self._result("remove", "zotero", False, dry_run=dry_run, errors=[{"code": "same-item-key", "message": "保留 key 与删除 key 必须不同"}])
        try:
            keep = self.m.zotero_item(keep_key, strict=True)
            remove = self.m.zotero_item(remove_key, strict=True)
        except Exception as exc:
            return self._result("remove", "zotero", False, dry_run=dry_run, errors=[{"code": "zotero-read-failed", "message": str(exc)}])
        if not keep or not remove:
            return self._result("remove", "zotero", False, dry_run=dry_run, errors=[{"code": "item-not-found", "message": "保留项和删除项都必须是当前库中存在的顶层 item"}])

        identity_conflicts, identity = self._remove_identity_conflicts(keep, remove)
        conflicts = []
        if identity_conflicts:
            identity_fields = {"itemType", "title", "doi", "year", "creators"}
            identity_mismatch = any(row.get("field") in identity_fields and row.get("reason") != "removing item contains more detailed given-name metadata" for row in identity_conflicts)
            issue = "remove-identity-mismatch" if identity_mismatch else "remove-item-has-unmerged-metadata"
            conflicts.append(self._issue("conflict", issue, key=remove_key, keep_key=keep_key, evidence=identity_conflicts, recommendation="只在全部强身份字段一致且待删除项无独有元数据时继续"))

        source_rows = self.binding_sources()
        remove_bindings = [row["file"] for row in source_rows if row["zotero_item_key"] == remove_key]
        keep_bindings = [row["file"] for row in source_rows if row["zotero_item_key"] == keep_key]
        if remove_bindings:
            conflicts.append(self._issue("conflict", "remove-item-has-source-binding", key=remove_key, evidence={"sources": remove_bindings}, recommendation="先人工迁移并核验 source 绑定；此命令不会改 wiki"))
        if len(keep_bindings) > 1:
            conflicts.append(self._issue("conflict", "keep-item-has-duplicate-source-bindings", key=keep_key, evidence={"sources": keep_bindings}, recommendation="先解决保留项的 source 重复绑定"))

        try:
            children = self.m.zotero_web_get(f"/items/{urllib.parse.quote(remove_key)}/children")
        except Exception as exc:
            return self._result("remove", "zotero", False, dry_run=dry_run, conflicts=conflicts, errors=[{"code": "children-check-failed", "message": str(exc)}])
        if not isinstance(children, list):
            return self._result("remove", "zotero", False, dry_run=dry_run, conflicts=conflicts, errors=[{"code": "children-check-failed", "message": "Zotero 子项检查返回非列表结果，已阻止删除"}])
        if children:
            conflicts.append(self._issue("conflict", "remove-item-has-children", key=remove_key, evidence={"children": [{"key": row.get("key"), "itemType": (row.get("data") or {}).get("itemType")} for row in children]}, recommendation="先将附件、笔记和批注迁移到保留项，再重新检查"))
        if conflicts:
            return self._result("remove", "zotero", False, dry_run=dry_run, consistent=False, conflicts=conflicts)
        if dry_run:
            delete_version = remove.get("version") or (remove.get("data") or {}).get("version")
            return self._result("remove", "zotero", True, dry_run=True, consistent=True, items=[{"keep_item_key": keep_key, "remove_item_key": remove_key, "identity": identity, "children": 0, "remove_source_bindings": 0, "keep_source_bindings": keep_bindings, "delete_version": delete_version, "planned": "delete-duplicate-item-only"}])
        if not yes:
            return self._result("remove", "zotero", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "删除 Zotero 条目必须使用 --yes"}])
        version = remove.get("version") or (remove.get("data") or {}).get("version")
        if version is None:
            return self._result("remove", "zotero", False, dry_run=False, errors=[{"code": "item-version-missing", "message": "未取得待删除 item 的版本号，不能安全删除"}])
        try:
            deleted = self.m.zotero_web_delete(f"/items/{urllib.parse.quote(remove_key)}", version=version)
            if deleted.get("status") != 204:
                return self._result("remove", "zotero", False, dry_run=False, errors=[{"code": "delete-unexpected-status", "message": f"Zotero DELETE 返回 HTTP {deleted.get('status')}，未确认删除"}])
            keep_after = self.m.zotero_item(keep_key, strict=True)
            remove_after = self.m.zotero_item(remove_key, strict=True)
        except Exception as exc:
            return self._result("remove", "zotero", False, dry_run=False, errors=[{"code": "delete-verification-failed", "message": str(exc)}], items=[{"keep_item_key": keep_key, "remove_item_key": remove_key, "delete_accepted": True}])
        if not keep_after or remove_after:
            return self._result("remove", "zotero", False, dry_run=False, errors=[{"code": "delete-verification-failed", "message": "删除后回读未能确认保留项存在且删除项不可读取"}], items=[{"keep_item_key": keep_key, "remove_item_key": remove_key, "delete_accepted": True, "keep_item_present": bool(keep_after), "remove_item_still_present": bool(remove_after)}])
        return self._result("remove", "zotero", True, dry_run=False, consistent=True, items=[{"keep_item_key": keep_key, "remove_item_key": remove_key, "identity": identity, "verification": "deleted-and-keep-item-present", "last_modified_version": deleted.get("last_modified_version")}])

    def bind(self, source_file: str, item_key: str, dry_run: bool = True, yes: bool = False) -> dict:
        source = self._source_file(source_file)
        if source.get("success") is False:
            return source | {"action": "bind", "dry_run": dry_run}
        item = self.m.zotero_item(item_key)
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
            item = self.m.zotero_item(source["zotero_item_key"])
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
        if source["zotero_item_key"] and self.m.zotero_item(source["zotero_item_key"]):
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
        created = self.m.zotero_create_item(payload)
        key = normalize_key(created.get("key"))
        if not key:
            return self._result("publish", "source", False, dry_run=False, errors=[{"code": "zotero-create-no-key", "message": "Zotero 已响应但未返回 item key", "response": created}])
        item = self.m.zotero_item(key)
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
                rows = self.m.zotero_web_get(f"/items?{query}")
                if not isinstance(rows, list):
                    raise RuntimeError(f"Zotero 对 {field} 查询返回了非列表数据")
                keys = tuple(clean(row.get("key")) for row in rows if isinstance(row, dict))
                if keys and keys in seen_pages:
                    raise RuntimeError(f"Zotero 对 {field} 查询分页重复，无法确认无重复项")
                seen_pages.add(keys)
                for row in rows:
                    if not isinstance(row, dict) or not self.m._top_level(row):
                        continue
                    record = self.m._zotero_record(row)
                    if record["identifiers"].get(field) == identifier:
                        return record
                if len(rows) < 100:
                    break
                start += len(rows)
        return None

    def tag(self, from_report: str | None = None, dry_run: bool = True, yes: bool = False) -> dict:
        audit = self.audit()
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
                self.m.zotero_add_tag(row["key"], tag)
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
        path = Path(file)
        if not path.is_absolute():
            path = self.m.wiki_root / path
        if not path.exists() or self.m.sources_dir not in path.parents:
            return self._result("source", "source", False, errors=[{"code": "source-not-found", "message": str(file)}])
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
        meta, body = frontmatter(text)
        return {"file": self.m.rel(path), "path": path, "id": clean(meta.get("id")), "title": clean(meta.get("title")), "zotero_item_key": normalize_key(meta.get("zotero_item_key")), "metadata": meta, "body": body, "identifiers": identifiers(meta, body), "year": self.m.year(meta.get("year") or meta.get("date")), "first_author": self._first_author(meta)}

    def _update_source(self, path, changes):
        text = Path(path).read_text(encoding="utf-8-sig")
        meta, body = frontmatter(text)
        changes = dict(changes)
        meta.update({key: value for key, value in changes.items() if value not in (None, "", [])})
        meta["updatedAt"] = now()
        front = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, default_flow_style=False).strip()
        self.m.atomic_write(Path(path), f"---\n{front}\n---\n{body.lstrip(chr(10))}")
        verified, _ = frontmatter(Path(path).read_text(encoding="utf-8-sig"))
        if verified.get("zotero_item_key") != meta.get("zotero_item_key"):
            raise RuntimeError("source frontmatter write verification failed")

    def _zotero_fields(self, item, source=None):
        data = item.get("data", item)
        ids = item["identifiers"]
        item_type = data.get("itemType")
        kind = self.m.kind(item_type)
        existing = clean((source or {}).get("metadata", {}).get("zotero_type"))
        compatible = {
            "journalArticle": {"paper", "review", "meta-analysis"},
            "report": {"report", "lecture-notes"},
            "manuscript": {"paper", "review", "meta-analysis", "preprint", "lecture-notes", "report", "thesis"},
        }
        if existing in compatible.get(item_type, set()):
            kind = existing
        return {"title": item["title"], "zotero_item_key": item["key"], "zotero_citekey": item.get("citekey"), "zotero_type": kind, "zotero_doi": ids.get("doi")}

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
        for key in ("publicationTitle", "volume", "issue", "pages", "abstractNote", "url", "publisher", "place", "edition", "series"):
            if external.get(key):
                payload[key] = external[key]
        if external.get("issn"):
            payload["ISSN"] = external["issn"]
        return payload

    def _parse_exchange(self, ris, bibtex):
        text = Path(ris or bibtex).read_text(encoding="utf-8-sig", errors="ignore") if (ris or bibtex) else ""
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
        return {
            "title": one(r"^(?:TI|T1)\s*-\s*(.+)$", r"title\s*=\s*[\{\"](.+?)[\}\"]"),
            "year": one(r"^PY\s*-\s*(\d{4})", r"year\s*=\s*[\{\"](\d{4})"),
            "itemType": item_type,
            "creators": creators,
            "publicationTitle": one(r"^(?:T2|JO|JF)\s*-\s*(.+)$", r"journal\s*=\s*[\{\"](.+?)[\}\"]"),
            "volume": one(r"^VL\s*-\s*(.+)$", r"volume\s*=\s*[\{\"](.+?)[\}\"]"),
            "issue": one(r"^IS\s*-\s*(.+)$", r"number\s*=\s*[\{\"](.+?)[\}\"]"),
            "pages": pages,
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
        path = Path(report)
        if not path.is_absolute(): path = self.m.wiki_root / path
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
        demand_reports = sorted(self.m.reports_dir.glob("*researcher-zotero-sources-互通功能需求报告-2026-09-20.md"))
        rows.extend(["", "## 限制", "", "- 本报告仅记录 API 快照时可见的绑定关系，不核验题录或正文。"])
        if demand_reports:
            rows.extend(["", "## 相关链接", "", f"- [[reports/{demand_reports[0].stem}]]"])
        path.write_text("\n".join(rows), encoding="utf-8")
        return self.m.rel(path)

    def _keys_from_report(self, report):
        if not report: return set()
        path = Path(report)
        if not path.is_absolute(): path = self.m.wiki_root / path
        if not path.exists(): return set()
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
        if path.suffix.lower() == ".json":
            try:
                data = json.loads(text)
                return {normalize_key(row.get("key")) for row in [*(data.get("items") or []), *(data.get("conflicts") or [])] if normalize_key(row.get("key"))}
            except json.JSONDecodeError:
                return set()
        return {match.group(1) for match in re.finditer(r"\b([A-Z0-9]{8})\b", text.upper())}
