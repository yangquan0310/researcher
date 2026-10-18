"""Zotero、source 与 synthesis 的三方互通实现。"""

from __future__ import annotations

import json
import re
import zipfile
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
    """在不改变 source 人工正文的前提下执行三方审计与受控写入。"""

    def __init__(self, manager):
        self.m = manager

    def binding_sources(self) -> list[dict]:
        """只读取 source 的 Zotero 绑定字段供属性同步做唯一性检查。"""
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

    def audit(self, scope: str = "all", collection_key: str | None = None, report: str | None = None) -> dict:
        try:
            zotero, snapshot = self.m.zotero_inventory(collection_key=collection_key)
        except RuntimeError as exc:
            return self._result("audit", scope, False, errors=[{"code": "blocked", "message": str(exc)}], stats={"zotero_access": "blocked"})
        sources = self.sources()
        by_key = {item["key"]: item for item in zotero}
        by_doi = self._index(zotero, "doi")
        by_citekey = self._index(zotero, "citekey")
        source_by_key: dict[str, list[dict]] = {}
        source_by_identifier: dict[str, dict[str, list[dict]]] = {field: {} for field in ("doi", "arxiv", "pmid", "isbn")}
        source_by_file = {row["file"].removesuffix(".md"): row for row in sources}
        for source in sources:
            if source["zotero_item_key"]:
                source_by_key.setdefault(source["zotero_item_key"], []).append(source)
            for field, value in source["identifiers"].items():
                if field in source_by_identifier and value:
                    source_by_identifier[field].setdefault(value, []).append(source)
        syntheses = self.syntheses(source_by_key)
        items: list[dict] = []
        conflicts: list[dict] = []
        for key, rows in source_by_key.items():
            if len(rows) > 1:
                conflicts.append(self._issue("duplicate", "duplicate-zotero-item-key", key=key, sources=[r["file"] for r in rows], recommendation="人工选择唯一 source 绑定"))
        for doi, rows in source_by_identifier["doi"].items():
            if len(rows) > 1:
                conflicts.append(self._issue("duplicate", "duplicate-source-doi", doi=doi, sources=[r["file"] for r in rows], recommendation="人工处理 DOI 冲突"))
        for source in sources:
            item = by_key.get(source["zotero_item_key"])
            if not source["zotero_item_key"]:
                items.append(self._issue("missing-zotero", "source-missing-item-key", source=source, recommendation="核验后使用 publish 或 bind"))
                continue
            if not item:
                items.append(self._issue("invalid", "source-item-key-not-found", source=source, key=source["zotero_item_key"], recommendation="核验后 bind 或 publish"))
                continue
            mismatch = self._metadata_conflicts(source, item)
            if mismatch:
                conflicts.append(self._issue("conflict", "source-zotero-metadata-conflict", source=source, key=item["key"], evidence=mismatch, recommendation="人工核验强标识符后修复"))
            tag = f"wiki:source.{source['id'].removeprefix('source.')}"
            tags = {clean(t.get("tag") if isinstance(t, dict) else t) for t in item.get("tags", [])}
            wiki_tags = sorted(value for value in tags if value.startswith("wiki:source."))
            if len(set(wiki_tags)) > 1:
                conflicts.append(self._issue("conflict", "multiple-wiki-source-tags", source=source, key=item["key"], evidence={"tags": wiki_tags}, recommendation="人工确认唯一 source 后再维护 tag"))
                continue
            if tag not in tags:
                items.append(self._issue("confirmed", "missing-wiki-tag", source=source, key=item["key"], recommendation="使用 tag 补充反向标签"))
        for item in zotero:
            if item["key"] not in source_by_key:
                items.append(self._issue("missing-source", "zotero-item-without-source", key=item["key"], title=item["title"], identifiers=item["identifiers"], recommendation="使用 backfill 预览并创建 source"))
        for synthesis in syntheses:
            for citation in synthesis["citations"]:
                self._resolve_citation(citation, synthesis, source_by_file, source_by_identifier, by_key, {field: self._index(zotero, field) for field in ("doi", "arxiv", "pmid", "isbn")}, by_citekey, items, conflicts)
        issue_rows = [*items, *conflicts]
        consistent = not any(row["status"] in {"missing-source", "missing-zotero", "invalid", "conflict", "duplicate", "unresolved"} for row in issue_rows)
        result = self._result("audit", scope, True, consistent=consistent, items=items, conflicts=conflicts, stats={"zotero_items": len(zotero), "sources": len(sources), "syntheses": len(syntheses), "citations": sum(len(x["citations"]) for x in syntheses), **snapshot})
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
        backup = self._backup() if keys and not dry_run else None
        rows = []
        for key in sorted(keys):
            try:
                rows.append(self.m.add(key, dry_run=dry_run))
            except Exception as exc:
                rows.append({"success": False, "key": key, "error": str(exc)})
        return self._result("backfill", scope, all(row.get("success") for row in rows), dry_run=dry_run, items=rows, stats={"planned": len(keys), "backup_path": backup})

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
        changes = self._zotero_fields(item)
        if not dry_run:
            self._backup()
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
        backup = self._backup() if not dry_run else None
        rows = []
        for source in targets:
            item = self.m.zotero_item(source["zotero_item_key"])
            if not item:
                rows.append({"file": source["file"], "success": False, "error": "invalid zotero item"})
                continue
            changes = self._zotero_fields(item)
            if not dry_run:
                self._update_source(source["path"], changes)
            rows.append({"file": source["file"], "success": True, "changes": changes})
        return self._result("refresh", "source", all(x["success"] for x in rows), dry_run=dry_run, items=rows, stats={"backup_path": backup})

    def publish(self, source_file: str, ris: str | None = None, bibtex: str | None = None, dry_run: bool = True, yes: bool = False) -> dict:
        source = self._source_file(source_file)
        if source.get("success") is False:
            return source | {"action": "publish", "dry_run": dry_run}
        if source["zotero_item_key"] and self.m.zotero_item(source["zotero_item_key"]):
            return self._result("publish", "source", False, dry_run=dry_run, conflicts=[self._issue("duplicate", "source-already-has-valid-zotero-item", source=source, key=source["zotero_item_key"], recommendation="无需重复创建；如需修复请使用 refresh 或 bind")])
        if not (ris or bibtex):
            return self._result("publish", "source", False, dry_run=dry_run, errors=[{"code": "verified-metadata-required", "message": "publish 需要经核验的 RIS 或 BibTeX；正文候选标识符不能创建 Zotero 条目"}])
        external = self._parse_exchange(ris, bibtex)
        exchange_conflicts = self._exchange_conflicts(source, external)
        if exchange_conflicts:
            return self._result("publish", "source", False, dry_run=dry_run, conflicts=[self._issue("conflict", "source-exchange-metadata-conflict", source=source, evidence=exchange_conflicts, recommendation="更换与 source 一致的 RIS/BibTeX，或先修正 source 元数据")])
        ids = source["identifiers"] | external["identifiers"]
        strong = next((ids[k] for k in ("doi", "arxiv", "pmid", "isbn") if ids.get(k)), "")
        if not strong:
            return self._result("publish", "source", False, dry_run=dry_run, errors=[{"code": "strong-identifier-required", "message": "需要 DOI、arXiv、PMID、ISBN 或正式 RIS/BibTeX"}])
        existing, _ = self.m.zotero_inventory()
        duplicate = next((item for item in existing if any(item["identifiers"].get(k) and item["identifiers"].get(k) == ids.get(k) for k in ("doi", "arxiv", "pmid", "isbn"))), None)
        if duplicate:
            return self._result("publish", "source", False, dry_run=dry_run, conflicts=[self._issue("duplicate", "zotero-identifier-exists", source=source, key=duplicate["key"], recommendation="使用 bind 绑定既有条目")])
        payload = self._zotero_payload(source, external)
        if not dry_run and not yes:
            return self._result("publish", "source", False, dry_run=False, errors=[{"code": "confirmation-required", "message": "写入前必须使用 --yes"}], items=[{"payload": payload}])
        if dry_run:
            return self._result("publish", "source", True, dry_run=True, items=[{"file": source["file"], "payload": payload}])
        backup = self._backup()
        created = self.m.zotero_create_item(payload)
        key = normalize_key(created.get("key"))
        if not key:
            return self._result("publish", "source", False, dry_run=False, errors=[{"code": "zotero-create-no-key", "message": "Zotero 已响应但未返回 item key", "response": created}])
        item = self.m.zotero_item(key)
        try:
            self._update_source(source["path"], self._zotero_fields(item))
        except Exception as exc:
            return self._result("publish", "source", False, dry_run=False, errors=[{"code": "source-write-failed", "message": str(exc), "created_item_key": key}])
        return self._result("publish", "source", True, dry_run=False, items=[{"file": source["file"], "zotero_item_key": key}], stats={"backup_path": backup})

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
        if changes.get("sourceIds"):
            existing = meta.get("sourceIds") or []
            if isinstance(existing, str):
                existing = [existing]
            changes["sourceIds"] = list(dict.fromkeys([*existing, *changes["sourceIds"]]))
        meta.update({key: value for key, value in changes.items() if value not in (None, "", [])})
        meta["updatedAt"] = now()
        front = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, default_flow_style=False).strip()
        self.m.atomic_write(Path(path), f"---\n{front}\n---\n{body.lstrip(chr(10))}")
        verified, _ = frontmatter(Path(path).read_text(encoding="utf-8-sig"))
        if verified.get("zotero_item_key") != meta.get("zotero_item_key"):
            raise RuntimeError("source frontmatter write verification failed")

    def _zotero_fields(self, item):
        data = item.get("data", item)
        ids = item["identifiers"]
        source_ids = [f"{kind}/{ids[kind]}" for kind in ("doi", "arxiv", "pmid", "isbn") if ids.get(kind)]
        kind = {"journalArticle": "paper", "conferencePaper": "paper", "book": "book", "preprint": "preprint"}.get(data.get("itemType"), "paper")
        return {"title": item["title"], "zotero_item_key": item["key"], "zotero_citekey": item.get("citekey"), "zotero_type": kind, "zotero_doi": ids.get("doi"), "sourceIds": source_ids}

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
        for key in ("publicationTitle", "volume", "issue", "pages", "abstractNote", "url"):
            if external.get(key):
                payload[key] = external[key]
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
        return {
            "title": one(r"^(?:TI|T1)\s*-\s*(.+)$", r"title\s*=\s*[\{\"](.+?)[\}\"]"),
            "year": one(r"^PY\s*-\s*(\d{4})", r"year\s*=\s*[\{\"](\d{4})"),
            "itemType": "journalArticle",
            "creators": creators,
            "publicationTitle": one(r"^(?:T2|JO|JF)\s*-\s*(.+)$", r"journal\s*=\s*[\{\"](.+?)[\}\"]"),
            "volume": one(r"^VL\s*-\s*(.+)$", r"volume\s*=\s*[\{\"](.+?)[\}\"]"),
            "issue": one(r"^IS\s*-\s*(.+)$", r"number\s*=\s*[\{\"](.+?)[\}\"]"),
            "pages": one(r"^SP\s*-\s*(.+)$", r"pages\s*=\s*[\{\"](.+?)[\}\"]"),
            "abstractNote": one(r"^AB\s*-\s*(.+)$", r"abstract\s*=\s*[\{\"](.+?)[\}\"]"),
            "url": one(r"^UR\s*-\s*(.+)$", r"url\s*=\s*[\{\"](.+?)[\}\"]"),
            "identifiers": {
                "doi": normalize_doi(one(r"^(?:DO)\s*-\s*(.+)$", r"doi\s*=\s*[\{\"](.+?)[\}\"]")),
                "isbn": normalize_isbn(one(r"^(?:SN)\s*-\s*(.+)$", r"isbn\s*=\s*[\{\"](.+?)[\}\"]")),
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
        rows = ["---", "pageType: report", f"id: report.researcher-zotero-audit-{datetime.now().strftime('%Y%m%d')}", "title: Researcher Zotero 三方一致性审计", f'createdAt: "{timestamp}"', f'updatedAt: "{timestamp}"', "scope: zotero-sources-syntheses", "---", "", "# Researcher Zotero 三方一致性审计", "", f"快照：{result['snapshot_at']}", f"一致性：{'通过' if result['consistent'] else '存在问题'}", "", "## 统计", "", "```json", json.dumps(result["stats"], ensure_ascii=False, indent=2), "```", "", "## 问题与证据", "", "| 状态 | 问题 | 文件/Key | 证据 | 建议 |", "|---|---|---|---|---|"]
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
        link = f"reports/{demand_reports[0].stem}" if demand_reports else "reports"
        rows.extend(["", "## 限制", "", "- 本报告仅记录 API 快照时可见的数据；候选匹配不得直接触发写入。", "", "## 相关链接", "", f"- [[{link}]]"])
        path.write_text("\n".join(rows), encoding="utf-8")
        return self.m.rel(path)

    def _backup(self):
        backup_cfg = self.m.cfg.get("backup", {})
        configured_path = backup_cfg.get("path") or self.m.cfg.get("backup_path") or "reports/researcher-wiki-backup-latest.zip"
        path = Path(configured_path).expanduser()
        if not path.is_absolute():
            path = self.m.wiki_root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp.zip")
        excluded = {str(value).strip("/\\") for value in backup_cfg.get("exclude", ["raw/assets"])}
        files = [
            file for file in self.m.wiki_root.rglob("*")
            if file.is_file() and file != path
            and not any(file.relative_to(self.m.wiki_root).as_posix() == item or file.relative_to(self.m.wiki_root).as_posix().startswith(item + "/") for item in excluded)
        ]
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for file in files:
                archive.write(file, file.relative_to(self.m.wiki_root))
        with zipfile.ZipFile(temporary) as archive:
            if len(archive.namelist()) != len(files) or "AGENTS.md" not in archive.namelist():
                raise RuntimeError("wiki backup content verification failed")
        temporary.replace(path)
        if not zipfile.is_zipfile(path):
            raise RuntimeError("wiki backup verification failed")
        return str(path)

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
