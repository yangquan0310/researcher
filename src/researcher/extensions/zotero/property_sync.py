"""Zotero 顶层 item 与单篇 source frontmatter 的受控属性对齐。"""

from __future__ import annotations

import json
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from researcher.extensions.zotero.bindings import Bindings, write_source_yaml
from researcher.extensions.zotero.items import KEY_RE, item_kind, normalize_doi, normalize_key, zotero_text
from researcher.paths import wiki_path
from researcher.wiki.frontmatter import frontmatter


SOURCE_TO_ITEM = {
    "title": "title",
    "zotero_publication_title": "publicationTitle",
    "zotero_doi": "DOI",
    "zotero_pmid": "PMID",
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

OPTIONAL_SOURCE_TO_ITEM = {
    "zotero_abstract": "abstractNote",
    "zotero_date": "date",
    "zotero_item_type": "itemType",
    "zotero_proceedings_title": "proceedingsTitle",
    "zotero_conference_name": "conferenceName",
    "zotero_event_place": "eventPlace",
    "zotero_university": "university",
    "zotero_thesis_type": "thesisType",
}

ALL_SOURCE_TO_ITEM = {**SOURCE_TO_ITEM, **OPTIONAL_SOURCE_TO_ITEM}
CREATORS_SOURCE_FIELD = "zotero_creators"
CREATORS_ITEM_FIELD = "creators"
ALL_SOURCE_TO_ITEM[CREATORS_SOURCE_FIELD] = CREATORS_ITEM_FIELD
PUBLIC_FRONTMATTER_FIELDS = {"title", "pageType", "id", "createdAt", "updatedAt"}
ITEM_TYPE_FIELD_MIGRATIONS = {
    "publicationTitle": (
        ("proceedingsTitle", "zotero_proceedings_title"),
        ("bookTitle", "zotero_publication_title"),
    )
}
PUBLICATION_FIELD_BY_ITEM_TYPE = {
    "bookSection": "bookTitle",
    "conferencePaper": "proceedingsTitle",
}


class ItemPropertySync:
    """只同步明确映射的属性，不处理 Zotero note、source 正文或附件。"""

    def __init__(self, bindings: Bindings):
        self.bindings = bindings
        self.root = bindings.root
        self.client = bindings.items.client

    @staticmethod
    def _item_field(source_field: str, item_type: str) -> str:
        if source_field == "zotero_publication_title":
            return PUBLICATION_FIELD_BY_ITEM_TYPE.get(item_type, "publicationTitle")
        return ALL_SOURCE_TO_ITEM[source_field]

    @staticmethod
    def _migrated_field(old_field: str, target_fields: set[str], meta: dict, old_value: str) -> str | None:
        for new_field, source_field in ITEM_TYPE_FIELD_MIGRATIONS.get(old_field, ()):
            if new_field in target_fields and zotero_text(meta.get(source_field)) == old_value:
                return new_field
        return None

    @staticmethod
    def _error(action: str, code: str, message: str) -> dict:
        return {"success": False, "action": action, "errors": [{"code": code, "message": message}]}

    @staticmethod
    def _issn_sequence(value: object) -> list[str]:
        """规范化 ISSN，同时保留重复项以便显式全量替换能清除重复值。"""
        text = zotero_text(value)
        values = re.findall(r"(?<!\d)\d{4}-?[\dXx]{4}(?!\d)", text)
        return [part.replace("-", "").upper() for part in values] or ([text.upper()] if text else [])

    @staticmethod
    def _issn_values(value: object) -> set[str]:
        """比较纸本/在线 ISSN 时忽略分隔符、连字符和重复值。"""
        return set(ItemPropertySync._issn_sequence(value))

    @staticmethod
    def _same_value(left: object, right: object) -> bool:
        if isinstance(left, (list, dict)) or isinstance(right, (list, dict)):
            try:
                return json.dumps(left, ensure_ascii=False, sort_keys=True) == json.dumps(right, ensure_ascii=False, sort_keys=True)
            except (TypeError, ValueError):
                return False
        return zotero_text(left) == zotero_text(right)

    @staticmethod
    def _normalize_creators(value: object) -> list[dict] | dict:
        if not isinstance(value, list):
            return ItemPropertySync._error("push", "invalid-zotero-creators", "zotero_creators 必须是 Zotero creator 对象列表")
        normalized = []
        allowed = {"creatorType", "firstName", "lastName", "name", "fieldMode"}
        for index, creator in enumerate(value):
            if not isinstance(creator, dict) or set(creator) - allowed:
                return ItemPropertySync._error("push", "invalid-zotero-creators", f"zotero_creators[{index}] 不是受支持的 creator 对象")
            creator_type = zotero_text(creator.get("creatorType"))
            field_mode = creator.get("fieldMode", 0)
            if not creator_type or field_mode not in (0, 1, None):
                return ItemPropertySync._error("push", "invalid-zotero-creators", f"zotero_creators[{index}] 缺少有效 creatorType 或 fieldMode")
            name = zotero_text(creator.get("name"))
            first_name = zotero_text(creator.get("firstName"))
            last_name = zotero_text(creator.get("lastName"))
            if name:
                if first_name or last_name:
                    return ItemPropertySync._error("push", "invalid-zotero-creators", f"zotero_creators[{index}] 不得混用单字段与双字段姓名")
                normalized.append({"creatorType": creator_type, "name": name})
            else:
                if field_mode == 1:
                    if first_name or not last_name:
                        return ItemPropertySync._error("push", "invalid-zotero-creators", f"zotero_creators[{index}] 的单字段姓名必须提供 lastName，且 firstName 为空")
                    normalized.append({"creatorType": creator_type, "name": last_name})
                    continue
                if not (first_name or last_name):
                    return ItemPropertySync._error("push", "invalid-zotero-creators", f"zotero_creators[{index}] 必须提供 firstName 或 lastName")
                if not first_name:
                    normalized.append({"creatorType": creator_type, "name": last_name})
                else:
                    normalized.append({"creatorType": creator_type, "firstName": first_name, "lastName": last_name})
        return normalized

    @staticmethod
    def _source_creators(value: object) -> list[dict] | dict:
        if not isinstance(value, list) or any(not isinstance(creator, dict) for creator in value):
            return ItemPropertySync._error("pull", "invalid-zotero-creators", "Zotero creators 不是有效列表；未更新 source")
        normalized = []
        for creator in value:
            creator_type = zotero_text(creator.get("creatorType"))
            if not creator_type:
                return ItemPropertySync._error("pull", "invalid-zotero-creators", "Zotero creator 缺少 creatorType；未更新 source")
            name = zotero_text(creator.get("name"))
            first_name = zotero_text(creator.get("firstName"))
            last_name = zotero_text(creator.get("lastName"))
            if name:
                if first_name or last_name:
                    return ItemPropertySync._error("pull", "invalid-zotero-creators", "Zotero creator 混用了单字段与双字段姓名；未更新 source")
                normalized.append({"creatorType": creator_type, "firstName": "", "lastName": name})
            elif first_name or last_name:
                normalized.append({"creatorType": creator_type, "firstName": first_name, "lastName": last_name})
            else:
                return ItemPropertySync._error("pull", "invalid-zotero-creators", "Zotero creator 缺少姓名；未更新 source")
        return normalized

    def _source(self, action: str, source_file: str | None, item_key: str | None):
        wanted = normalize_key(item_key)
        if item_key and not KEY_RE.fullmatch(wanted):
            return self._error(action, "invalid-item-key", "Zotero item key 必须为 8 位字母或数字")
        if not source_file and not wanted:
            return self._error(action, "source-required", "需要 --source-file 或 --item-key")
        rows = self.bindings.binding_sources()
        if source_file:
            try:
                path = wiki_path(self.root, source_file, "sources", suffixes={".md"})
                if not path.is_file():
                    raise ValueError("找不到来源页")
            except ValueError:
                return self._error(action, "source-not-found", "--source-file 必须是 sources/ 中已有的 Markdown 文件")
            relative = path.relative_to(self.root).as_posix()
            row = next((row for row in rows if row["file"] == relative), None)
            if row is None:
                return self._error(action, "source-not-found", "source 不在可管理的页面清单中")
        else:
            matches = [row for row in rows if row["zotero_item_key"] == wanted]
            if len(matches) != 1:
                return self._error(action, "source-binding-not-unique", f"item key {wanted} 对应 {len(matches)} 个 source；需先建立唯一绑定")
            row = matches[0]
            path = wiki_path(self.root, row["file"], "sources", suffixes={".md"})
        key = row["zotero_item_key"]
        if not key or not KEY_RE.fullmatch(row["raw_zotero_item_key"]):
            return self._error(action, "invalid-source-item-key", "source 缺少规范的 zotero_item_key；请先绑定")
        if wanted and wanted != key:
            return self._error(action, "item-key-mismatch", "--item-key 与 source 的 zotero_item_key 不一致")
        if sum(other["zotero_item_key"] == key for other in rows) != 1:
            return self._error(action, "source-binding-not-unique", f"item key {key} 被多个 source 绑定")
        original = path.read_bytes().decode("utf-8")
        text = original.removeprefix("\ufeff").replace("\r\n", "\n")
        meta, _ = frontmatter(text)
        if not text.startswith("---\n") or not meta:
            return self._error(action, "invalid-source-yaml", "source 缺少有效 YAML frontmatter")
        if meta.get("pageType") != "source" or not zotero_text(meta.get("id")):
            return self._error(action, "invalid-source-identity", "source 的 pageType 或 id 不符合来源页身份")
        if zotero_text(meta.get("zotero_item_key")) != key:
            return self._error(action, "item-key-mismatch", "读取期间来源页绑定已变化，请重新预览")
        return path, row, meta, original

    def _recheck_source(self, action: str, row: dict, meta: dict) -> str | dict:
        """远程读取期间本地绑定或属性可能变化。仅在将要写入时重新核查。"""
        current = self._source(action, row["file"], row["zotero_item_key"])
        if isinstance(current, dict):
            return current
        _, _, current_meta, original = current
        if current_meta != meta:
            return self._error(action, "source-changed", "读取期间来源页属性已变化，请重新预览")
        return original

    @staticmethod
    def _check_item(item: object, key: str) -> tuple[dict, list[str]]:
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
        if not isinstance(item_type, str) or not item_type or item_type in {"attachment", "note", "annotation"}:
            issues.append("itemType")
        if data.get("parentItem"):
            issues.append("parentItem")
        if data.get("deleted"):
            issues.append("deleted")
        return data, issues

    def _item(self, action: str, key: str):
        try:
            item = self.client.zotero_web_get(f"/items/{urllib.parse.quote(key)}")
        except RuntimeError as exc:
            return self._error(action, "zotero-read-failed", str(exc))
        data, issues = self._check_item(item, key)
        if issues:
            return self._error(action, "invalid-zotero-item", "item key 未解析为同一顶层书目条目")
        return item, data

    def _item_type_fields(self, action: str, item_type: str) -> set[str] | dict:
        try:
            rows = self.client.zotero_web_get_root(f"/itemTypeFields?itemType={urllib.parse.quote(item_type)}")
        except RuntimeError as exc:
            return self._error(action, "zotero-item-type-schema-failed", str(exc))
        if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) or not zotero_text(row.get("field")) for row in rows):
            return self._error(action, "invalid-zotero-item-type-schema", f"无法读取 Zotero itemType={item_type} 的字段定义")
        return {zotero_text(row["field"]) for row in rows}

    def _item_type_creator_types(self, action: str, item_type: str) -> set[str] | dict:
        try:
            rows = self.client.zotero_web_get_root(f"/itemTypeCreatorTypes?itemType={urllib.parse.quote(item_type)}")
        except RuntimeError as exc:
            return self._error(action, "zotero-creator-schema-failed", str(exc))
        if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) or not zotero_text(row.get("creatorType")) for row in rows):
            return self._error(action, "invalid-zotero-creator-schema", f"无法读取 Zotero itemType={item_type} 的 creatorType 定义")
        return {zotero_text(row["creatorType"]) for row in rows}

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
        kind = item_kind(data.get("itemType"), zotero_text(meta.get("zotero_type")))
        if kind is not None:
            proposed["zotero_type"] = kind
        item_type = zotero_text(data.get("itemType"))
        for source_field in SOURCE_TO_ITEM:
            item_field = self._item_field(source_field, item_type)
            value = zotero_text(data.get(item_field))
            if value:
                if source_field == "zotero_doi":
                    value = normalize_doi(value)
                    if not value:
                        return self._error("pull", "invalid-zotero-doi", "Zotero item 的 DOI 不是有效 DOI；未更新 source")
                if source_field == "zotero_pmid" and not re.fullmatch(r"\d{1,10}", value):
                    return self._error("pull", "invalid-zotero-pmid", "Zotero item 的 PMID 必须为 1-10 位纯数字；未更新 source")
                if source_field == "zotero_issn":
                    existing = zotero_text(meta.get(source_field))
                    if existing and self._issn_values(existing) <= self._issn_values(value):
                        value = existing
                proposed[source_field] = value
        for source_field, item_field in OPTIONAL_SOURCE_TO_ITEM.items():
            if source_field not in meta:
                continue
            value = zotero_text(data.get(item_field))
            if value:
                proposed[source_field] = value
        if CREATORS_SOURCE_FIELD in meta:
            value = data.get(CREATORS_ITEM_FIELD)
            if value:
                normalized_creators = self._source_creators(value)
                if isinstance(normalized_creators, dict):
                    return normalized_creators
                proposed[CREATORS_SOURCE_FIELD] = normalized_creators
        citekey = zotero_text(data.get("citationKey") or data.get("citekey"))
        if citekey:
            proposed["zotero_citekey"] = citekey
        conflicts = []
        fields_to_check = {
            **{key: self._item_field(key, item_type) for key in SOURCE_TO_ITEM},
            **{key: value for key, value in OPTIONAL_SOURCE_TO_ITEM.items() if key in meta},
            **({CREATORS_SOURCE_FIELD: CREATORS_ITEM_FIELD} if CREATORS_SOURCE_FIELD in meta else {}),
        }
        for source_field, item_field in fields_to_check.items():
            if meta.get(source_field) and not data.get(item_field):
                conflicts.append({"field": source_field, "issue": "zotero-field-empty", "message": "Zotero 为空；未清除 source 已有值"})
        changes = {field: {"before": meta.get(field), "after": value} for field, value in proposed.items() if not self._same_value(meta.get(field), value)}
        preview = {"file": row["file"], "zotero_item_key": row["zotero_item_key"], "changes": changes}
        written = bool(changes and yes and not dry_run)
        if written:
            original = self._recheck_source("pull", row, meta)
            if isinstance(original, dict):
                return original
            self._write_source_fields(path, original, {field: change["after"] for field, change in changes.items()})
        return {"success": True, "action": "pull", "dry_run": dry_run or not yes, "consistent": not conflicts and (not changes or written), "items": [preview], "conflicts": conflicts, "stats": {"fields_changed": len(changes), "written": written}}

    def push(
        self,
        source_file: str | None = None,
        item_key: str | None = None,
        dry_run: bool = True,
        yes: bool = False,
        clear_fields: list[str] | None = None,
        replace_issn: bool = False,
    ) -> dict:
        resolved = self._source("push", source_file, item_key)
        if isinstance(resolved, dict):
            return resolved
        _, row, meta, _ = resolved
        clear_fields = list(dict.fromkeys(clear_fields or []))
        invalid = [field for field in clear_fields if field not in ALL_SOURCE_TO_ITEM or field == "zotero_item_type"]
        if invalid:
            return self._error("push", "unsupported-clear-field", f"只能清除映射字段：{', '.join(invalid)}")
        populated = [field for field in clear_fields if zotero_text(meta.get(field))]
        if populated:
            return self._error("push", "clear-field-not-empty-in-source", f"source 对应字段必须为空才能显式清除：{', '.join(populated)}")
        fetched = self._item("push", row["zotero_item_key"])
        if isinstance(fetched, dict):
            return fetched
        item, data = fetched
        changes = {}
        unsupported = []
        conflicts = []
        type_change = zotero_text(meta.get("zotero_item_type"))
        sync_item_type = type_change or zotero_text(data.get("itemType"))
        clear_item_fields = {self._item_field(field, sync_item_type) for field in clear_fields}
        if type_change and type_change != zotero_text(data.get("itemType")):
            target_fields = self._item_type_fields("push", type_change)
            if isinstance(target_fields, dict):
                return target_fields
            current_type = zotero_text(data.get("itemType"))
            current_fields = self._item_type_fields("push", current_type)
            if isinstance(current_fields, dict):
                return current_fields
        else:
            target_fields = set()
            current_fields = set()

        fields_to_sync = {
            **{key: self._item_field(key, sync_item_type) for key in SOURCE_TO_ITEM},
            **{key: value for key, value in OPTIONAL_SOURCE_TO_ITEM.items() if key in meta or key in clear_fields},
            **({CREATORS_SOURCE_FIELD: CREATORS_ITEM_FIELD} if CREATORS_SOURCE_FIELD in meta or CREATORS_SOURCE_FIELD in clear_fields else {}),
        }
        creators = None
        if CREATORS_SOURCE_FIELD in meta:
            creators = self._normalize_creators(meta.get(CREATORS_SOURCE_FIELD))
            if isinstance(creators, dict):
                return creators
            creator_item_type = type_change or zotero_text(data.get("itemType"))
            allowed_creator_types = self._item_type_creator_types("push", creator_item_type)
            if isinstance(allowed_creator_types, dict):
                return allowed_creator_types
            invalid_creator_types = sorted({creator["creatorType"] for creator in creators} - allowed_creator_types)
            if invalid_creator_types:
                return self._error(
                    "push",
                    "unsupported-zotero-creator-type",
                    f"Zotero item 类型 {creator_item_type} 不支持 creatorType：{', '.join(invalid_creator_types)}",
                )
        for source_field, item_field in fields_to_sync.items():
            if source_field in clear_fields:
                if type_change and type_change != zotero_text(data.get("itemType")) and item_field not in target_fields:
                    continue
                if item_field not in data:
                    unsupported.append({"source_field": source_field, "zotero_field": item_field})
                elif zotero_text(data.get(item_field)):
                    changes[item_field] = {"before": data.get(item_field), "after": None, "source_field": source_field}
                continue
            if source_field == CREATORS_SOURCE_FIELD:
                value = creators
            else:
                value = zotero_text(meta.get(source_field))
            if not value:
                continue
            if source_field == "zotero_item_type":
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", value):
                    return self._error("push", "invalid-zotero-item-type", "source 的 zotero_item_type 格式无效")
                if value != zotero_text(data.get("itemType")):
                    changes[item_field] = {"before": data.get(item_field), "after": value, "source_field": source_field}
                continue
            supported = (
                item_field == CREATORS_ITEM_FIELD or item_field in target_fields
                if type_change and type_change != zotero_text(data.get("itemType"))
                else item_field in data
            )
            if not supported:
                migration = (
                    self._migrated_field(item_field, target_fields, meta, zotero_text(data.get(item_field)))
                    if type_change and type_change != zotero_text(data.get("itemType"))
                    else None
                )
                if migration:
                    continue
                unsupported.append({"source_field": source_field, "zotero_field": item_field})
                continue
            if source_field == "zotero_doi":
                normalized = normalize_doi(value)
                if not normalized:
                    return self._error("push", "invalid-doi", "source 的 zotero_doi 不是有效 DOI")
                value = normalized
            if source_field == "zotero_pmid" and not re.fullmatch(r"\d{1,10}", value):
                return self._error("push", "invalid-pmid", "source 的 zotero_pmid 必须为 1-10 位纯数字")
            if source_field == "zotero_issn":
                source_sequence = self._issn_sequence(value)
                source_values = self._issn_values(value)
                item_sequence = self._issn_sequence(data.get(item_field))
                item_values = self._issn_values(data.get(item_field))
                if replace_issn:
                    if source_values == item_values and len(source_sequence) == len(item_sequence):
                        continue
                elif source_values <= item_values:
                    continue
                elif len(item_values) > 1 and not item_values <= source_values:
                    conflicts.append({"field": source_field, "issue": "multivalue-issn-loss", "message": "source 的 ISSN 会删除 Zotero 中的其他编号；未写入"})
                    continue
            if not self._same_value(data.get(item_field), value):
                changes[item_field] = {"before": data.get(item_field), "after": value, "source_field": source_field}
        if type_change and type_change != zotero_text(data.get("itemType")):
            for old_field in current_fields - target_fields:
                old_value = zotero_text(data.get(old_field))
                if not old_value or old_field in clear_item_fields:
                    continue
                migration = self._migrated_field(old_field, target_fields, meta, old_value)
                if migration:
                    changes.setdefault(migration, {"before": data.get(migration), "after": old_value, "source_field": "zotero_publication_title"})
                    continue
                conflicts.append({"field": old_field, "issue": "item-type-field-loss", "message": f"切换到 {type_change} 会丢失非空字段；请显式迁移或清除后再试"})
            if "itemType" in changes:
                changes["itemType"] = {"before": data.get("itemType"), "after": type_change, "source_field": "zotero_item_type"}
        preview = {"file": row["file"], "zotero_item_key": row["zotero_item_key"], "changes": changes, "clear_fields": clear_fields, "unsupported_fields": unsupported}
        if conflicts:
            code = "item-type-field-loss" if any(row.get("issue") == "item-type-field-loss" for row in conflicts) else "multivalue-issn-conflict"
            message = "需先为原类型的非空字段指定迁移或清除方案" if code == "item-type-field-loss" else "需先裁定 Zotero 的多值 ISSN 与 source 属性"
            return {"success": False, "action": "push", "dry_run": True, "consistent": False, "items": [preview], "conflicts": conflicts, "errors": [{"code": code, "message": message}]}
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
                payload[field] = [] if field == CREATORS_ITEM_FIELD else ""
            else:
                payload[field] = change["after"]
        checked = self._recheck_source("push", row, meta)
        if isinstance(checked, dict):
            return checked
        try:
            self.client.zotero_web_patch(f"/items/{urllib.parse.quote(row['zotero_item_key'])}", payload, version=version)
            updated = self.client.zotero_web_get(f"/items/{urllib.parse.quote(row['zotero_item_key'])}")
        except RuntimeError as exc:
            return self._error("push", "zotero-write-or-readback-failed", str(exc))
        updated_data, mismatches = self._check_item(updated, row["zotero_item_key"])
        if not mismatches:
            mismatches = [
                field for field, change in changes.items()
                if not self._same_value(updated_data.get(field), change["after"])
            ]
        if mismatches:
            return {"success": False, "action": "push", "dry_run": False, "items": [preview], "errors": [{"code": "zotero-readback-mismatch", "fields": mismatches, "message": "写入后回读字段不一致；请人工核查"}]}
        return {"success": True, "action": "push", "dry_run": False, "items": [preview], "stats": {"fields_changed": len(changes), "written": True}}

    def _write_source_fields(self, path: Path, original: str, updates: dict[str, object]) -> None:
        path = wiki_path(self.root, path, "sources", suffixes={".md"})
        text = original.removeprefix("\ufeff").replace("\r\n", "\n")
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
            rendered = f"{key}: {json.dumps(value, ensure_ascii=False, separators=(',', ':'))}"
            if matches:
                start = matches[0]
                finish = start + 1
                if key == CREATORS_SOURCE_FIELD:
                    while finish < len(lines) and lines[finish].startswith((" ", "\t")):
                        finish += 1
                lines[start:finish] = [rendered]
            elif key == "zotero_type":
                after = next((index for index, line in enumerate(lines) if line.startswith("zotero_item_key:")), len(lines) - 1)
                lines.insert(after + 1, rendered)
            elif key == "updatedAt":
                after = next((index for index, line in enumerate(lines) if line.startswith("createdAt:")), len(lines) - 1)
                lines.insert(after + 1, rendered)
            elif key == "raw_path" or key.startswith("zotero_"):
                extension_index = next(
                    (
                        index
                        for index, line in enumerate(lines)
                        if (match := re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:", line))
                        and match.group(1) not in PUBLIC_FRONTMATTER_FIELDS
                        and match.group(1) != "raw_path"
                        and not match.group(1).startswith("zotero_")
                    ),
                    len(lines),
                )
                lines.insert(extension_index, rendered)
            else:
                lines.append(rendered)
        front = "\n".join(lines)
        output = "---\n" + front + text[end:]
        checked, _ = frontmatter(output)
        if any(not self._same_value(checked.get(key), value) for key, value in updates.items()):
            raise RuntimeError("source YAML update verification failed")
        write_source_yaml(self.root, path, original, front)
