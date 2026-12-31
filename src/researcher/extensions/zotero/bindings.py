"""递归核查 Zotero 与来源页的一对一绑定并维护本地属性和反向标签。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import re

import yaml

from researcher.extensions.zotero.items import (
    DOI_RE, KEY_RE, ZoteroItems, issue_row, item_kind, item_year, normalize_arxiv,
    normalize_doi, normalize_isbn, normalize_key, normalize_pmid, normalize_title,
    now, operation_result, zotero_text,
)
from researcher.paths import wiki_files, wiki_path
from researcher.wiki.frontmatter import frontmatter
from researcher.wiki.notes import atomic_write
from researcher.wiki.validation import select_pages


ISBN_RE = re.compile(r"(?:isbn(?:-1[03])?:?\s*)?([0-9Xx][0-9Xx -]{8,20}[0-9Xx])")
WIKILINK_RE = re.compile(r"!?(?:\[\[)([^\]|#]+)")
ARXIV_CANDIDATE_RE = re.compile(r"\barxiv:\s*([^\s,;]+)", re.I)
PMID_CANDIDATE_RE = re.compile(r"\bpmid:\s*(\d{1,10})", re.I)
ISBN_CANDIDATE_RE = re.compile(r"\bisbn(?:-1[03])?:?\s*([0-9Xx][0-9Xx -]{8,20}[0-9Xx])", re.I)


def identifiers(metadata: dict) -> dict[str, str]:
    """仅返回结构化身份；正文命中只能作为候选，不能触发写入。"""
    source_ids = metadata.get("sourceIds") or []
    if isinstance(source_ids, str):
        source_ids = [source_ids]
    text = "\n".join([zotero_text(metadata.get("zotero_doi")), *map(str, source_ids)])
    doi = normalize_doi(metadata.get("zotero_doi")) or next((normalize_doi(m.group(0)) for m in DOI_RE.finditer(text)), "")
    arxiv = normalize_arxiv(metadata.get("arxiv")) or next((normalize_arxiv(str(x).split("/", 1)[-1]) for x in source_ids if str(x).lower().startswith("arxiv/")), "")
    pmid = normalize_pmid(metadata.get("pmid"))
    isbn = normalize_isbn(metadata.get("isbn"))
    if not isbn:
        match = ISBN_RE.search(text)
        isbn = normalize_isbn(match.group(1)) if match else ""
    return {"doi": doi, "arxiv": arxiv, "pmid": pmid, "isbn": isbn, "citekey": zotero_text(metadata.get("zotero_citekey"))}


@dataclass(frozen=True)
class SourceYaml:
    """按原始分隔行划分来源页。渲染时沿用同一次读取的边界和正文。"""

    opening: str
    front: str
    suffix: str

    @classmethod
    def read(cls, path: Path) -> SourceYaml:
        text = path.read_bytes().decode("utf-8")
        opening = re.match(r"\A\ufeff?---[ \t]*\r?\n", text)
        if not opening:
            body = text.removeprefix("\ufeff")
            if body.startswith("---"):
                raise ValueError("来源页的 YAML 起始分隔符无效")
            # 绑定原本没有 YAML 的页面时，保留完整正文。
            bom = "\ufeff" if text.startswith("\ufeff") else ""
            eol = "\r\n" if "\r\n" in text else "\n"
            return cls(bom + "---" + eol, "", "---" + eol + body)

        # 只检查首个以 --- 开头的候选行，不能跳过歧义行继续搜索正文水平线。
        closing = re.compile(r"^---[^\n]*", re.M).search(text, opening.end())
        if not closing or not re.fullmatch(r"---[ \t]*\r?", closing[0]):
            raise ValueError("来源页的 YAML 结束分隔符缺失或不明确")
        front = text[opening.end():closing.start()].replace("\r\n", "\n").removesuffix("\n")
        return cls(opening[0], front, text[closing.start():])

    def metadata(self) -> dict:
        meta, _ = frontmatter(f"---\n{self.front}\n---\n")
        if self.front.strip() and not meta:
            raise ValueError("来源页的 YAML 属性无效")
        return meta

    def write(self, root: Path, path: Path, front: str) -> None:
        eol = "\r\n" if self.opening.endswith("\r\n") else "\n"
        output = self.opening + front.replace("\n", eol) + eol + self.suffix
        atomic_write(root, path, output, newline="")


class Bindings:
    """扫描所有层级的来源页，维护 Zotero 绑定。"""

    def __init__(self, items: ZoteroItems):
        self.items = items
        self.root = items.root

    def _pages(self, area: str) -> list[Path]:
        return [
            path for path in wiki_files(self.root, self.root / area)
            if path.name != "index.md" and not path.name.startswith("_")
        ]

    def bound_files(self, key: str) -> list[str]:
        return [row["file"] for row in self.binding_sources() if row["zotero_item_key"] == key]

    def binding_sources(self) -> list[dict]:
        """读取绑定字段；只检查题录中的明确来源性质行以识别非学术豁免。"""
        rows: list[dict] = []
        for path in self._pages("sources"):
            meta, body = frontmatter(path.read_text(encoding="utf-8-sig", errors="ignore"))
            raw_key = zotero_text(meta.get("zotero_item_key"))
            bibliography = re.search(r"(?ms)^##\s*题录\s*\n(.*?)(?=^##\s|\Z)", body)
            non_academic_declaration = bool(
                bibliography
                and re.search(r"(?m)^\s*-\s*来源性质\s*[：:].*非学术文献\s*$", bibliography.group(1))
            )
            binding_exempt = (
                not normalize_key(raw_key)
                and not zotero_text(meta.get("zotero_type"))
                and non_academic_declaration
            )
            rows.append({
                "file": path.relative_to(self.root).as_posix(),
                "id": zotero_text(meta.get("id")),
                "zotero_item_key": normalize_key(raw_key),
                "raw_zotero_item_key": raw_key,
                "binding_exempt": binding_exempt,
            })
        return rows

    @staticmethod
    def _wiki_source_tags(item: dict) -> list[str]:
        tags = {zotero_text(tag.get("tag") if isinstance(tag, dict) else tag) for tag in item.get("tags", [])}
        return sorted(tag for tag in tags if tag.startswith("wiki:source."))

    def _read_source(self, path: Path) -> dict:
        document = SourceYaml.read(path)
        meta = document.metadata()
        return {
            "file": path.relative_to(self.root).as_posix(), "path": path, "id": zotero_text(meta.get("id")),
            "title": zotero_text(meta.get("title")), "zotero_item_key": normalize_key(meta.get("zotero_item_key")),
            "metadata": meta, "identifiers": identifiers(meta),
            "year": item_year(meta.get("year") or meta.get("date")),
        }

    def _selected_sources(self, selected: list[tuple[str, str, str]]) -> list[dict] | dict:
        """筛选后仅严格解析目标页。整组选中页核对完成后才能开始写入。"""
        targets = []
        for file, key, source_id in selected:
            source = self.source_file(file)
            if source.get("success") is False:
                return source
            if source["zotero_item_key"] != key or source["id"] != source_id:
                return operation_result("source", "source", False, errors=[{
                    "code": "item-key-mismatch", "message": "筛选后来源页绑定已变化，请重新预览",
                }])
            targets.append(source)
        return targets

    def audit(
        self,
        scope: str = "all",
        collection_key: str | None = None,
        report: str | None = None,
        paths: list[str] | None = None,
        item_keys: list[str] | None = None,
        detailed: bool = False,
    ) -> dict:
        if report:
            try:
                wiki_path(self.root, report, "reports", suffixes={".md"})
            except ValueError as exc:
                return operation_result("audit", scope, False, errors=[{"code": "invalid-path", "message": str(exc)}])
        subset = bool(paths or item_keys)
        include_details = detailed or subset
        if paths:
            try:
                selected_files = {path.relative_to(self.root).as_posix() for path in select_pages(self.root, paths, {"sources"})}
            except ValueError as exc:
                return operation_result("audit", "subset", False, errors=[{"code": "invalid-path", "message": str(exc)}])
        else:
            selected_files = set()
        selected_keys = {normalize_key(key) for key in item_keys or []}
        if any(not KEY_RE.fullmatch(key) for key in selected_keys):
            return operation_result("audit", "subset", False, errors=[{"code": "invalid-item-key", "message": "item key must contain 8 letters or digits"}])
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
                return operation_result("audit", "subset", False, errors=[{"code": "blocked", "message": str(exc)}], stats={"zotero_access": "blocked", "coverage": "subset"})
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
                return operation_result("audit", scope, False, errors=[{"code": "blocked", "message": str(exc)}], stats={"zotero_access": "blocked"})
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
                conflicts.append(issue_row("duplicate", "duplicate-zotero-inventory-key", key=key, count=len(rows), recommendation="核对 Zotero 分页快照与库范围"))
        for key, rows in source_by_key.items():
            if len(rows) > 1:
                conflicts.append(issue_row("duplicate", "duplicate-zotero-item-key", key=key, sources=[r["file"] for r in rows], recommendation="人工选择唯一 source 绑定"))
        for source_id, rows in source_by_id.items():
            if len(rows) > 1:
                conflicts.append(issue_row("duplicate", "duplicate-source-id", source_id=source_id, sources=[r["file"] for r in rows], recommendation="为每个 source 保留唯一 id"))
        if subset:
            for key in source_by_key:
                global_rows = global_source_by_key[key]
                if len(global_rows) > len(source_by_key[key]):
                    conflicts.append(issue_row("duplicate", "duplicate-zotero-item-key", key=key, sources=[row["file"] for row in global_rows], recommendation="人工选择唯一 source 绑定"))
            for source_id in source_by_id:
                global_rows = [row for row in all_sources if row["id"] == source_id]
                if len(global_rows) > len(source_by_id[source_id]):
                    conflicts.append(issue_row("duplicate", "duplicate-source-id", source_id=source_id, sources=[row["file"] for row in global_rows], recommendation="为每个 source 保留唯一 id"))
            for key in sorted(selected_keys - by_key.keys()):
                items.append(issue_row("invalid", "requested-item-key-not-found", key=key, recommendation="核对 Zotero item key 与所选库"))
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
                items.append(issue_row("missing-zotero", "source-missing-item-key", file=source["file"], source_id=source["id"], recommendation="核验来源性质后使用 bind 或 publish"))
                continue
            if not key_format_valid:
                conflicts.append(issue_row("conflict", "invalid-source-item-key-format", file=source["file"], source_id=source["id"], key=raw_key, recommendation="使用 Zotero 原始 8 位 item key"))
            if not item:
                items.append(issue_row("invalid", "source-item-key-not-found", file=source["file"], source_id=source["id"], key=key, recommendation="核验后 bind 或 publish"))
                continue
            if not re.fullmatch(r"source\.[^\s.]+(?:\.[^\s.]+)*", source["id"]):
                conflicts.append(issue_row("conflict", "invalid-source-id-for-tag", file=source["file"], source_id=source["id"], key=item["key"], recommendation="先修正 source id 再检查反向 tag"))
                continue
            tag = f"wiki:source.{source['id'].removeprefix('source.')}"
            wiki_tags = self._wiki_source_tags(item)
            if len(wiki_tags) > 1:
                conflicts.append(issue_row("conflict", "multiple-wiki-source-tags", file=source["file"], source_id=source["id"], key=item["key"], evidence={"tags": wiki_tags}, recommendation="人工确认唯一 source 后再维护 tag"))
                continue
            if wiki_tags and tag not in wiki_tags:
                conflicts.append(issue_row("conflict", "wiki-source-tag-mismatch", file=source["file"], source_id=source["id"], key=item["key"], evidence={"expected": tag, "actual": wiki_tags[0]}, recommendation="核对 source id 与 Zotero tag"))
            elif not wiki_tags:
                missing_wiki_tags.append(issue_row("confirmed", "missing-wiki-tag", file=source["file"], source_id=source["id"], key=item["key"], recommendation="如需反向链接，可使用 tag 补充"))
        if include_details:
            items.extend(missing_wiki_tags)
        for item in zotero:
            if item["key"] not in source_by_key:
                missing_source_items.append(issue_row("missing-source", "zotero-item-without-source", key=item["key"], recommendation="使用 backfill 预览并创建 source"))
                wiki_tags = self._wiki_source_tags(item)
                if wiki_tags:
                    conflicts.append(issue_row("conflict", "orphan-wiki-source-tag", key=item["key"], evidence={"tags": wiki_tags}, recommendation="核对反向 tag 或补建绑定 source"))
        if include_details:
            items.extend(missing_source_items)
        issue_rows = [*items, *conflicts]
        consistent = not missing_source_items and not any(row["status"] in {"missing-zotero", "invalid", "conflict", "duplicate", "unresolved"} for row in issue_rows)
        returned_bindings = bindings if include_details else [row for row in bindings if row["status"] not in {"matched", "not-applicable"}]
        result = operation_result("audit", "subset" if subset else scope, True, consistent=consistent, items=items, conflicts=conflicts, stats={"zotero_items": len(zotero), "sources": len(sources), "sources_scanned": len(all_sources), "source_keys_found": sum(row["exists_in_zotero"] for row in bindings), "source_keys_unique_in_zotero": sum(row["unique_in_zotero"] for row in bindings), "source_bindings_unique": sum(row["status"] == "matched" for row in bindings), "source_binding_exemptions": sum(not row["binding_required"] for row in bindings), "missing_source_count": len(missing_source_items), "missing_wiki_source_tags": len(missing_wiki_tags), "binding_details_included": include_details, "bindings_returned": len(returned_bindings), "coverage": "subset" if subset else "all", **snapshot})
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
            return operation_result("backfill", scope, False, dry_run=False, errors=[{"code": "confirmation-required", "message": "写入前必须使用 --yes"}])
        rows = []
        for key in sorted(keys):
            try:
                rows.append(self.items.add(key, dry_run=dry_run))
            except Exception as exc:
                rows.append({"success": False, "key": key, "error": str(exc)})
        return operation_result("backfill", scope, all(row.get("success") for row in rows), dry_run=dry_run, items=rows, stats={"planned": len(keys)})

    def bind(self, source_file: str, item_key: str, dry_run: bool = True, yes: bool = False) -> dict:
        source = self.source_file(source_file)
        if source.get("success") is False:
            return source | {"action": "bind", "dry_run": dry_run}
        item = self.items.zotero_item(item_key)
        if not item:
            return operation_result("bind", "source", False, dry_run=dry_run, errors=[{"code": "invalid-item-key", "message": item_key}])
        conflicts = self._metadata_conflicts(source, item)
        if conflicts:
            return operation_result("bind", "source", False, dry_run=dry_run, conflicts=[issue_row("conflict", "bind-metadata-conflict", source=source, key=item["key"], evidence=conflicts)])
        if not dry_run and not yes:
            return operation_result("bind", "source", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "写入前必须使用 --yes"}])
        changes = self.apply_binding(source, item, dry_run=dry_run)
        return operation_result("bind", "source", True, dry_run=dry_run, items=[{"file": source["file"], "changes": changes}])

    def refresh(self, source_file: str | None = None, item_key: str | None = None, from_report: str | None = None, dry_run: bool = True, yes: bool = False) -> dict:
        if source_file is not None and from_report is None:
            source = self.source_file(source_file)
            if source.get("success") is False:
                return source | {"action": "refresh", "dry_run": dry_run}
            targets = [source]
        else:
            wanted = None
            if from_report is not None:
                wanted = self._keys_from_report(from_report)
            elif item_key is not None:
                wanted = {normalize_key(item_key)} - {""}
            candidates = self.binding_sources() if wanted is None or wanted else []
            selected = [
                (row["file"], row["zotero_item_key"], row["id"]) for row in candidates
                if wanted is None or row["zotero_item_key"] in wanted
            ]
            targets = self._selected_sources(selected)
            if isinstance(targets, dict):
                return targets | {"action": "refresh", "dry_run": dry_run}
        if not targets:
            return operation_result("refresh", "source", False, dry_run=dry_run, errors=[{"code": "source-not-found", "message": "未找到待刷新 source"}])
        if not dry_run and not yes:
            return operation_result("refresh", "source", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "写入前必须使用 --yes"}])
        rows = []
        for source in targets:
            item = self.items.zotero_item(source["zotero_item_key"])
            if not item:
                rows.append({"file": source["file"], "success": False, "error": "invalid zotero item"})
                continue
            changes = self.apply_binding(source, item, dry_run=dry_run)
            rows.append({"file": source["file"], "success": True, "changes": changes})
        return operation_result("refresh", "source", all(x["success"] for x in rows), dry_run=dry_run, items=rows)

    def tag(self, from_report: str | None = None, dry_run: bool = True, yes: bool = False) -> dict:
        wanted = self._keys_from_report(from_report) if from_report is not None else None
        rows = []
        if wanted is None or wanted:
            audit = self.audit(detailed=True)
            if not audit["success"]:
                return audit | {"action": "tag", "dry_run": dry_run}
            rows = [
                row for row in audit["items"] if row.get("issue") == "missing-wiki-tag"
                and (wanted is None or row["key"] in wanted)
            ]
        if not dry_run and not yes:
            return operation_result("tag", "all", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "写入前必须使用 --yes"}], items=rows)
        targets = self._selected_sources([(row["file"], row["key"], row["source_id"]) for row in rows])
        if isinstance(targets, dict):
            return targets | {"action": "tag", "scope": "all", "dry_run": dry_run}
        output = []
        for source in targets:
            key = source["zotero_item_key"]
            tag = f"wiki:source.{source['id'].removeprefix('source.')}"
            if not dry_run:
                self.items.zotero_add_tag(key, tag)
            output.append({"success": True, "key": key, "tag": tag})
        return operation_result("tag", "all", True, dry_run=dry_run, items=output)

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

    def source_file(self, file: str) -> dict:
        if not file:
            return operation_result("source", "source", False, errors=[{"code": "source-file-required", "message": "需要 --source-file"}])
        try:
            path = wiki_path(self.root, file, "sources", suffixes={".md"})
            if not path.is_file():
                raise ValueError("来源页不存在")
        except ValueError:
            return operation_result("source", "source", False, errors=[{"code": "source-not-found", "message": "需要 sources/ 中的普通 Markdown 文件"}])
        try:
            return self._read_source(path)
        except ValueError as exc:
            return operation_result("source", "source", False, errors=[{"code": "invalid-source-yaml", "message": str(exc)}])

    def apply_binding(self, source: dict, item: dict, *, dry_run: bool) -> dict:
        """绑定、刷新与创建条目后统一维护同一组来源页属性。"""
        changes = self._zotero_fields(item, source)
        if not dry_run:
            self._update_source(source["path"], changes)
        return changes

    def _update_source(self, path: Path, changes: dict) -> None:
        path = wiki_path(self.root, path, "sources", suffixes={".md"})
        document = SourceYaml.read(path)
        meta = document.metadata()
        meta.update({key: value for key, value in changes.items() if value not in (None, "", [])})
        meta["updatedAt"] = now()
        ordered_meta = {}
        for key in ("title", "pageType", "id", "createdAt", "updatedAt", "zotero_item_key", "zotero_type", "raw_path"):
            if key in meta:
                ordered_meta[key] = meta[key]
        ordered_meta.update({key: value for key, value in meta.items() if key not in ordered_meta})
        front = yaml.safe_dump(ordered_meta, allow_unicode=True, sort_keys=False, default_flow_style=False).strip()
        document.write(self.root, path, front)
        verified = SourceYaml.read(path).metadata()
        if verified.get("zotero_item_key") != meta.get("zotero_item_key"):
            raise RuntimeError("source frontmatter write verification failed")

    @staticmethod
    def _zotero_fields(item: dict, source: dict | None = None) -> dict:
        data = item.get("data", item)
        ids = item["identifiers"]
        item_type = data.get("itemType")
        existing = zotero_text((source or {}).get("metadata", {}).get("zotero_type"))
        kind = item_kind(item_type, existing)
        result = {"title": item["title"], "zotero_item_key": item["key"], "zotero_citekey": item.get("citekey"), "zotero_doi": ids.get("doi")}
        if kind is not None:
            result["zotero_type"] = kind
        return result

    def _write_report(self, report, result):
        path = wiki_path(self.root, report, "reports", suffixes={".md"})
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
        return path.relative_to(self.root).as_posix()

    def _keys_from_report(self, report):
        if not report: return set()
        path = wiki_path(self.root, report, "reports", suffixes={".md", ".json"})
        if not path.exists(): return set()
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
        if path.suffix.lower() == ".json":
            try:
                data = json.loads(text)
                return {normalize_key(row.get("key")) for row in [*(data.get("items") or []), *(data.get("conflicts") or [])] if normalize_key(row.get("key"))}
            except json.JSONDecodeError:
                return set()
        return {match.group(1) for match in re.finditer(r"\b([A-Z0-9]{8})\b", text.upper())}

    def syntheses(self, source_by_key: dict[str, list[dict]] | None = None) -> list[dict]:
        rows: list[dict] = []
        for path in self._pages("syntheses"):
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
            rows.append({"file": path.relative_to(self.root).as_posix(), "id": zotero_text(meta.get("id")), "title": zotero_text(meta.get("title")), "citations": citations})
        return rows

    def _citation(self, path, text, kind, raw, key="", citekey="", doi="", arxiv="", pmid="", isbn="", source_file="", offset=0):
        line = text[:offset].count("\n") + 1 if offset else next((i for i, line in enumerate(text.splitlines(), 1) if raw in line), 1)
        return {"kind": kind, "raw": raw, "line": line, "key": normalize_key(key), "citekey": zotero_text(citekey), "doi": normalize_doi(doi), "arxiv": normalize_arxiv(arxiv), "pmid": normalize_pmid(pmid), "isbn": normalize_isbn(isbn), "source_file": source_file}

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
