"""Zotero 顶层 item 与单篇 source frontmatter 的受控属性对齐。"""

from __future__ import annotations

import json
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.manage.interoperability import InteroperabilityManager, KEY_RE, clean, normalize_doi, normalize_key
from scripts.utils import frontmatter


SOURCE_TO_ITEM = {
    "title": "title",
    "zotero_publication_title": "publicationTitle",
    "zotero_doi": "DOI",
    "zotero_issn": "ISSN",
    "zotero_isbn": "ISBN",
    "zotero_url": "url",
    "zotero_volume": "volume",
    "zotero_issue": "issue",
    "zotero_pages": "pages",
    "zotero_publisher": "publisher",
    "zotero_place": "place",
    "zotero_edition": "edition",
    "zotero_series": "series",
    "zotero_num_pages": "numPages",
}


class ItemPropertySync:
    """只同步明确映射的属性，不处理 Zotero note、source 正文或附件。"""

    def __init__(self, manager):
        self.m = manager

    @staticmethod
    def _error(action: str, code: str, message: str) -> dict:
        return {"success": False, "action": action, "errors": [{"code": code, "message": message}]}

    @staticmethod
    def _issn_values(value: object) -> set[str]:
        """比较纸本/在线 ISSN 时忽略分隔符和连字符。"""
        text = clean(value)
        values = re.findall(r"(?<!\d)\d{4}-?[\dXx]{4}(?!\d)", text)
        return {part.replace("-", "").upper() for part in values} or ({text.upper()} if text else set())

    def _source(self, action: str, source_file: str | None, item_key: str | None):
        wanted = normalize_key(item_key)
        if item_key and not KEY_RE.fullmatch(wanted):
            return self._error(action, "invalid-item-key", "Zotero item key 必须为 8 位字母或数字")
        if not source_file and not wanted:
            return self._error(action, "source-required", "需要 --source-file 或 --item-key")
        rows = InteroperabilityManager(self.m).binding_sources()
        if source_file:
            path = Path(source_file)
            if not path.is_absolute():
                path = self.m.wiki_root / path
            path = path.resolve()
            if not path.is_file() or path.suffix.lower() != ".md" or not path.is_relative_to(self.m.sources_dir.resolve()):
                return self._error(action, "source-not-found", "--source-file 必须是 sources/ 中已有的 Markdown 文件")
            row = next((row for row in rows if row["file"] == self.m.rel(path)), None)
            if row is None:
                return self._error(action, "source-not-found", "source 不在可管理的页面清单中")
        else:
            matches = [row for row in rows if row["zotero_item_key"] == wanted]
            if len(matches) != 1:
                return self._error(action, "source-binding-not-unique", f"item key {wanted} 对应 {len(matches)} 个 source；需先建立唯一绑定")
            row = matches[0]
            path = self.m.wiki_root / row["file"]
        key = row["zotero_item_key"]
        if not key or not KEY_RE.fullmatch(row["raw_zotero_item_key"]):
            return self._error(action, "invalid-source-item-key", "source 缺少规范的 zotero_item_key；请先绑定")
        if wanted and wanted != key:
            return self._error(action, "item-key-mismatch", "--item-key 与 source 的 zotero_item_key 不一致")
        if sum(other["zotero_item_key"] == key for other in rows) != 1:
            return self._error(action, "source-binding-not-unique", f"item key {key} 被多个 source 绑定")
        text = path.read_text(encoding="utf-8-sig")
        meta, body = frontmatter(text)
        if not text.startswith("---\n") or not meta:
            return self._error(action, "invalid-source-yaml", "source 缺少有效 YAML frontmatter")
        if meta.get("pageType") != "source" or not clean(meta.get("id")):
            return self._error(action, "invalid-source-identity", "source 的 pageType 或 id 不符合来源页身份")
        return path, row, meta, body

    def _item(self, action: str, key: str):
        try:
            item = self.m.zotero_web_get(f"/items/{urllib.parse.quote(key)}")
        except RuntimeError as exc:
            return self._error(action, "zotero-read-failed", str(exc))
        data = item.get("data", item) if isinstance(item, dict) else {}
        returned_key = normalize_key(item.get("key") or data.get("key")) if isinstance(item, dict) else ""
        if returned_key != key or not data.get("itemType") or data.get("itemType") in {"attachment", "note", "annotation"} or data.get("parentItem") or data.get("deleted"):
            return self._error(action, "invalid-zotero-item", "item key 未解析为同一顶层书目条目")
        return item, data

    def pull(self, source_file: str | None = None, item_key: str | None = None, dry_run: bool = True, yes: bool = False) -> dict:
        resolved = self._source("pull", source_file, item_key)
        if isinstance(resolved, dict):
            return resolved
        path, row, meta, _ = resolved
        fetched = self._item("pull", row["zotero_item_key"])
        if isinstance(fetched, dict):
            return fetched
        _, data = fetched
        proposed = {"zotero_item_key": row["zotero_item_key"]}
        kind = self.m.kind(data.get("itemType"))
        existing_kind = clean(meta.get("zotero_type"))
        compatible = {"journalArticle": {"paper", "review", "meta-analysis"}, "report": {"report", "lecture-notes"}}
        proposed["zotero_type"] = existing_kind if existing_kind in compatible.get(data.get("itemType"), set()) else kind
        for source_field, item_field in SOURCE_TO_ITEM.items():
            value = clean(data.get(item_field))
            if value:
                if source_field == "zotero_doi":
                    value = normalize_doi(value)
                    if not value:
                        return self._error("pull", "invalid-zotero-doi", "Zotero item 的 DOI 不是有效 DOI；未更新 source")
                if source_field == "zotero_issn":
                    existing = clean(meta.get(source_field))
                    if existing and self._issn_values(existing) <= self._issn_values(value):
                        value = existing
                proposed[source_field] = value
        citekey = clean(data.get("citationKey") or data.get("citekey"))
        if citekey:
            proposed["zotero_citekey"] = citekey
        conflicts = []
        for source_field, item_field in SOURCE_TO_ITEM.items():
            if clean(meta.get(source_field)) and not clean(data.get(item_field)):
                conflicts.append({"field": source_field, "issue": "zotero-field-empty", "message": "Zotero 为空；未清除 source 已有值"})
        changes = {field: {"before": meta.get(field), "after": value} for field, value in proposed.items() if clean(meta.get(field)) != value}
        preview = {"file": row["file"], "zotero_item_key": row["zotero_item_key"], "changes": changes}
        if conflicts and yes and not dry_run:
            return {"success": False, "action": "pull", "dry_run": True, "consistent": False, "items": [preview], "conflicts": conflicts, "errors": [{"code": "unresolved-empty-zotero-fields", "message": "先裁定 Zotero 空字段与 source 已有值的冲突"}]}
        if changes and yes and not dry_run:
            self._write_source_fields(path, {field: change["after"] for field, change in changes.items()})
        return {"success": True, "action": "pull", "dry_run": dry_run or not yes, "consistent": not conflicts, "items": [preview], "conflicts": conflicts, "stats": {"fields_changed": len(changes), "written": bool(changes and yes and not dry_run)}}

    def push(self, source_file: str | None = None, item_key: str | None = None, dry_run: bool = True, yes: bool = False, clear_fields: list[str] | None = None) -> dict:
        resolved = self._source("push", source_file, item_key)
        if isinstance(resolved, dict):
            return resolved
        _, row, meta, _ = resolved
        clear_fields = list(dict.fromkeys(clear_fields or []))
        invalid = [field for field in clear_fields if field not in SOURCE_TO_ITEM]
        if invalid:
            return self._error("push", "unsupported-clear-field", f"只能清除映射字段：{', '.join(invalid)}")
        populated = [field for field in clear_fields if clean(meta.get(field))]
        if populated:
            return self._error("push", "clear-field-not-empty-in-source", f"source 对应字段必须为空才能显式清除：{', '.join(populated)}")
        fetched = self._item("push", row["zotero_item_key"])
        if isinstance(fetched, dict):
            return fetched
        item, data = fetched
        changes = {}
        unsupported = []
        conflicts = []
        clear_item_fields = {SOURCE_TO_ITEM[field] for field in clear_fields}
        for source_field, item_field in SOURCE_TO_ITEM.items():
            if source_field in clear_fields:
                if item_field not in data:
                    unsupported.append({"source_field": source_field, "zotero_field": item_field})
                elif clean(data.get(item_field)):
                    changes[item_field] = {"before": data.get(item_field), "after": None, "source_field": source_field}
                continue
            value = clean(meta.get(source_field))
            if not value:
                continue
            if item_field not in data:
                unsupported.append({"source_field": source_field, "zotero_field": item_field})
                continue
            if source_field == "zotero_doi":
                normalized = normalize_doi(value)
                if not normalized:
                    return self._error("push", "invalid-doi", "source 的 zotero_doi 不是有效 DOI")
                value = normalized
            if source_field == "zotero_issn":
                source_values = self._issn_values(value)
                item_values = self._issn_values(data.get(item_field))
                if source_values <= item_values:
                    continue
                if len(item_values) > 1 and not item_values <= source_values:
                    conflicts.append({"field": source_field, "issue": "multivalue-issn-loss", "message": "source 的 ISSN 会删除 Zotero 中的其他编号；未写入"})
                    continue
            if clean(data.get(item_field)) != value:
                changes[item_field] = {"before": data.get(item_field), "after": value, "source_field": source_field}
        preview = {"file": row["file"], "zotero_item_key": row["zotero_item_key"], "changes": changes, "clear_fields": clear_fields, "unsupported_fields": unsupported}
        if conflicts:
            return {"success": False, "action": "push", "dry_run": True, "consistent": False, "items": [preview], "conflicts": conflicts, "errors": [{"code": "multivalue-issn-conflict", "message": "需先裁定 Zotero 的多值 ISSN 与 source 属性"}]}
        if unsupported:
            return {"success": False, "action": "push", "dry_run": True, "items": [preview], "errors": [{"code": "unsupported-zotero-fields", "message": "该 Zotero item 类型不支持部分待写字段；未写入"}]}
        if not changes or dry_run or not yes:
            return {"success": True, "action": "push", "dry_run": True, "items": [preview], "stats": {"fields_changed": len(changes), "written": False}}
        version = item.get("version") or data.get("version")
        if version is None:
            return self._error("push", "missing-zotero-version", "Zotero item 缺少版本号，禁止覆盖写入")
        payload = {}
        for field, change in changes.items():
            if field in clear_item_fields:
                payload[field] = ""
            else:
                payload[field] = change["after"]
        try:
            self.m.zotero_web_patch(f"/items/{urllib.parse.quote(row['zotero_item_key'])}", payload, version=version)
            updated = self.m.zotero_web_get(f"/items/{urllib.parse.quote(row['zotero_item_key'])}")
        except RuntimeError as exc:
            return self._error("push", "zotero-write-or-readback-failed", str(exc))
        updated_data = updated.get("data", updated) if isinstance(updated, dict) else {}
        mismatches = [field for field, change in changes.items() if clean(updated_data.get(field)) != clean(change["after"])]
        if mismatches:
            return {"success": False, "action": "push", "dry_run": False, "items": [preview], "errors": [{"code": "zotero-readback-mismatch", "fields": mismatches, "message": "写入后回读字段不一致；请人工核查"}]}
        return {"success": True, "action": "push", "dry_run": False, "items": [preview], "stats": {"fields_changed": len(changes), "written": True}}

    def _write_source_fields(self, path: Path, updates: dict[str, str]) -> None:
        text = path.read_text(encoding="utf-8-sig")
        end = text.find("\n---", 4)
        if not text.startswith("---\n") or end < 0:
            raise RuntimeError("source frontmatter is missing or unclosed")
        lines = text[4:end].splitlines()
        updates = dict(updates)
        updates["updatedAt"] = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
        for key, value in updates.items():
            matches = [index for index, line in enumerate(lines) if re.match(rf"^{re.escape(key)}\s*:", line)]
            if len(matches) > 1:
                raise RuntimeError(f"duplicate YAML field: {key}")
            rendered = f"{key}: {json.dumps(str(value), ensure_ascii=False)}"
            if matches:
                lines[matches[0]] = rendered
            elif key == "zotero_type":
                after = next((index for index, line in enumerate(lines) if line.startswith("zotero_item_key:")), len(lines) - 1)
                lines.insert(after + 1, rendered)
            elif key == "updatedAt":
                after = next((index for index, line in enumerate(lines) if line.startswith("createdAt:")), len(lines) - 1)
                lines.insert(after + 1, rendered)
            else:
                lines.append(rendered)
        output = "---\n" + "\n".join(lines) + text[end:]
        checked, _ = frontmatter(output)
        if any(clean(checked.get(key)) != value for key, value in updates.items()):
            raise RuntimeError("source YAML update verification failed")
        self.m.atomic_write(path, output)
