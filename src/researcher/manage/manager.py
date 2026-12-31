"""处理 Zotero 条目、笔记与来源页之间的数据交换。"""

from __future__ import annotations

import re
import json
import urllib.parse
import urllib.request
import urllib.error
from html import escape
from html.parser import HTMLParser
from datetime import datetime
from pathlib import Path

from researcher._settings import DEFAULTS
from researcher.configuration import config
from researcher.paths import wiki_files, wiki_path, wiki_root
from researcher.transport import ServiceConfigurationError, open_service, zotero_base, zotero_url
from researcher.wiki.frontmatter import clean, frontmatter
from researcher.wiki.notes import slug as note_slug
from researcher.wiki.query import list_sources


class WikiSourceManager:
    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or config()
        manage_cfg = self.cfg.get("manage", self.cfg)
        self.wiki_root = wiki_root(manage_cfg)
        self.sources_dir = self.wiki_root / "sources"
        self.syntheses_dir = self.wiki_root / "syntheses"
        self.reports_dir = self.wiki_root / "reports"
        zotero_cfg = DEFAULTS["manage"]["zotero"] | manage_cfg.get("zotero", {})
        self.zotero_web_api_url = zotero_cfg["web_api_url"].rstrip("/")
        self.zotero_library_type = zotero_cfg["library_type"].strip("/")
        self.zotero_library_id = str(zotero_cfg.get("library_id") or "").strip()
        self.zotero_api_key = str(zotero_cfg.get("api_key") or "").strip()
        self.zotero_pull_excluded_parent_titles = {
            str(title).strip()
            for title in zotero_cfg["pull_excluded_parent_titles"]
            if str(title).strip()
        }

    def rel(self, path: Path) -> str:
        return path.relative_to(self.wiki_root).as_posix()

    def title(self, path: Path) -> str:
        try:
            lines = path.read_text(encoding="utf-8-sig", errors="ignore").splitlines()[:80]
        except Exception:
            return path.stem
        for line in lines:
            m = re.match(r'\s*title:\s*"?(.+?)"?\s*$', line)
            if m:
                return m.group(1).strip('"')
        for line in lines:
            m = re.match(r"#\s+(.+?)\s*$", line)
            if m:
                return m.group(1)
        return path.stem

    def type(self, path: Path) -> str:
        rel = self.rel(path)
        try:
            lines = path.read_text(encoding="utf-8-sig", errors="ignore").splitlines()[:50]
        except Exception:
            return rel.split("/")[0].rstrip("s")
        for line in lines:
            m = re.match(r"\s*pageType:\s*(.+?)\s*$", line)
            if m:
                return m.group(1).strip()
        return rel.split("/")[0].rstrip("s")

    def project(self, rel: str, line_text: str) -> str:
        m = re.match(r"reports/([^/]+?)-all-papers-\d{4}-\d{2}-\d{2}\.md$", rel)
        if m:
            return m.group(1)
        m = re.match(r"reports/([^/]+?)-topics-\d{4}-\d{2}-\d{2}/", rel)
        if m:
            return m.group(1)
        m = re.search(r"\(([^()]+?)\s+project(?:,\s*[^)]*)?\)", line_text)
        if m:
            return m.group(1)
        return "wiki-general"

    def merge(self, source_ids: list[str]) -> list[dict]:
        """按 zotero_item_key 去重合并"""
        sources = list_sources(self.wiki_root)
        by_id = {s["id"]: s for s in sources}
        by_zk: dict[str, dict] = {}
        result = []
        for sid in source_ids:
            s = by_id.get(sid)
            if not s:
                continue
            zk = s.get("zotero_item_key")
            if zk and zk in by_zk:
                continue
            if zk:
                by_zk[zk] = s
            result.append(s)
        return result

    def index(self) -> dict:
        """保留历史 API，但当前 wiki 规则禁止生成 index.md。"""
        return {
            "success": False,
            "error": "index.md generation is disabled; use Obsidian graph, Bases, or obsidian-cli instead",
        }

    def catalog(self, dirname: str, pages: list[Path]) -> list[str]:
        title = dirname.capitalize()
        lines = [
            "---",
            "pageType: index",
            f"id: index.{dirname}",
            f"title: {title}",
            f"updatedAt: \"{datetime.now().isoformat(timespec='seconds')}\"",
            "---",
            "",
            f"# {title}",
            "",
            f"> researcher 自动生成。页面数：{len(pages)}",
            "",
        ]
        grouped: dict[str, list[Path]] = {}
        for page in pages:
            grouped.setdefault(self.type(page), []).append(page)
        for page_type in sorted(grouped):
            lines.append(f"## {page_type}")
            lines.append("")
            for page in sorted(grouped[page_type], key=lambda p: (self.title(p).lower(), self.rel(p).lower())):
                rel = self.rel(page).removesuffix(".md")
                lines.append(f"- [[{rel}|{self.title(page)}]]")
            lines.append("")
        return lines

    def files(self, root: Path) -> list[Path]:
        return [
            p for p in wiki_files(self.wiki_root, root)
            if p.name != "index.md" and not p.name.startswith("_")
        ]

    def search(self, keyword: str) -> list[dict]:
        """按 title 模糊搜索"""
        sources = list_sources(self.wiki_root)
        kw = keyword.lower()
        return [s for s in sources if kw in s.get("title", "").lower()]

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
        """Add one Zotero item as a wiki source page."""
        item = self.zotero_item(item_key)
        if not item:
            return {"success": False, "error": f"Zotero Web API item unavailable: {item_key}"}
        data = item.get("data", item)
        if not data or data.get("itemType") in {"attachment", "note"}:
            return {"success": False, "error": f"not a top-level Zotero item: {item_key}"}
        item_type = self.kind(data.get("itemType"))
        if item_type is None:
            return {
                "success": False,
                "error": f"unsupported Zotero item type: {data.get('itemType') or 'unknown'}",
                "code": "unsupported-zotero-item-type",
            }

        zotero_key = item.get("key") or data.get("key") or item_key
        existing = next((s for s in list_sources(self.wiki_root) if s.get("zotero_item_key") == zotero_key), None)
        if existing and not overwrite:
            return {
                "success": False,
                "error": "zotero item already has a source",
                "file": f"sources/{existing['file']}",
                "source_id": existing["id"],
                "zotero_item_key": zotero_key,
            }
        paper_title = title or data.get("title") or note_title or zotero_key
        year = self.year(data.get("date"))
        creators = self.names(data.get("creators", []))
        first_creator = self.family(creators[0]) if creators else "source"
        page_slug = slug or note_slug(f"{first_creator}-{year or 'n-d'}-{paper_title}")
        source_id = f"source.{page_slug}"
        if not page_slug or "/" in page_slug or "\\" in page_slug:
            raise ValueError("来源页文件名必须为单一名称")
        path = wiki_path(self.wiki_root, self.sources_dir / f"{page_slug}.md", "sources")
        if path.exists() and not overwrite:
            return {
                "success": False,
                "error": "source already exists",
                "file": self.rel(path),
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
            path.write_text(content, encoding="utf-8")

        return {
            "success": True,
            "dry_run": dry_run,
            "file": self.rel(path),
            "source_id": source_id,
            "title": paper_title,
            "zotero_item_key": zotero_key,
            "zotero_citekey": citekey,
            "zotero_attachment_key": attachment["key"] if attachment else None,
            "raw_path": raw_path,
            "fulltext_chars": fulltext_chars,
        }

    def pull_note(
        self,
        note_key: str | None = None,
        parent_key: str | None = None,
        overwrite: bool = False,
        dry_run: bool = False,
        as_synthesis: bool = False,
    ) -> dict:
        """Pull Zotero notes to their parent source; syntheses require explicit opt-in."""
        if not note_key and not parent_key:
            return {"success": False, "error": "note_key or parent_key is required"}
        notes = []
        if note_key:
            item = self.zotero_web_get(f"/items/{urllib.parse.quote(note_key)}")
            data = item.get("data", item)
            if data.get("itemType") != "note":
                return {"success": False, "error": f"not a Zotero note: {note_key}"}
            notes.append(item)
        if parent_key:
            for child in self.zotero_web_get(f"/items/{urllib.parse.quote(parent_key)}/children"):
                data = child.get("data", child)
                if data.get("itemType") == "note":
                    notes.append(child)

        written = []
        skipped = []
        for note in notes:
            data = note.get("data", note)
            key = note.get("key") or data.get("key")
            parent = data.get("parentItem") or parent_key
            parent_item = self.zotero_web_get(f"/items/{urllib.parse.quote(parent)}") if parent else {}
            parent_data = parent_item.get("data", parent_item)
            parent_title = clean(parent_data.get("title"))
            if self.excluded_zotero_pull_parent(parent_title):
                skipped.append({
                    "note_key": key,
                    "parent_key": parent,
                    "parent_title": parent_title,
                    "reason": "excluded parent title",
                })
                continue
            title = self.html_title(data.get("note", "")) or f"Zotero Note {key}"
            if as_synthesis:
                slug = note_slug(f"{title}-{key}")
                existing = self.find_synthesis_by_note(key)
                path = wiki_path(self.wiki_root, existing or (self.syntheses_dir / f"{slug}.md"), "syntheses")
                if path.exists() and not overwrite and not existing:
                    skipped.append({"note_key": key, "file": self.rel(path), "reason": "file exists"})
                    continue
                content = self.zotero_note_synthesis(note, parent_item, title)
                if not dry_run:
                    self.syntheses_dir.mkdir(parents=True, exist_ok=True)
                    path.write_text(content, encoding="utf-8")
            else:
                path = self.find_source_by_zotero_item(parent)
                if not path:
                    skipped.append({"note_key": key, "parent_key": parent, "reason": "parent source page not found"})
                    continue
                current = path.read_text(encoding="utf-8-sig", errors="ignore")
                marker = f"<!-- researcher:zotero-note:{key} -->"
                if marker in current and not overwrite:
                    skipped.append({"note_key": key, "file": self.rel(path), "reason": "note already imported"})
                    continue
                note_body = self.html_to_markdown(data.get("note", "")).strip()
                addition = f"\n\n## Zotero 笔记：{title}\n\n{marker}\n\n{note_body}\n"
                if not dry_run:
                    if marker in current:
                        current = re.sub(
                            rf"\n\n## Zotero 笔记：.*?{re.escape(marker)}.*?(?=\n\n## |\Z)",
                            "",
                            current,
                            flags=re.S,
                        )
                    path.write_text(current.rstrip() + addition, encoding="utf-8")
            written.append({
                "note_key": key,
                "parent_key": parent,
                "file": self.rel(path),
                "title": title,
                "dry_run": dry_run,
            })
        return {"success": True, "written": written, "skipped": skipped}

    def find_source_by_zotero_item(self, item_key: str | None) -> Path | None:
        if not item_key:
            return None
        for source in list_sources(self.wiki_root):
            if source.get("zotero_item_key") == item_key:
                return self.sources_dir / source["file"]
        return None

    def push_note(
        self,
        file: str,
        parent_key: str | None = None,
        yes: bool = False,
        dry_run: bool = False,
        allow_lossy: bool = False,
    ) -> dict:
        """Push one wiki synthesis page into a Zotero note."""
        path = wiki_path(self.wiki_root, file, "syntheses", suffixes={".md"})
        if not path.exists():
            return {"success": False, "error": f"file not found: {file}"}
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
        meta, body = frontmatter(text)
        title = clean(meta.get("title")) or self.title(path)
        note_key = clean(meta.get("zotero_note_key"))
        parent = parent_key or clean(meta.get("zotero_parent_key"))
        if not note_key and not parent:
            return {"success": False, "error": "zotero_parent_key or --parent-key is required for new Zotero note"}
        unsupported = self.unsupported_markdown(body)
        if unsupported and not allow_lossy:
            return {
                "success": False,
                "error": "unsupported Markdown requires --allow-lossy before Zotero push",
                "file": self.rel(path),
                "unsupported_markdown": unsupported,
            }
        note_html = self.markdown_note_html(title, body)
        if note_key:
            current = self.zotero_web_get(f"/items/{urllib.parse.quote(note_key)}")
            data = current.get("data", current)
            if data.get("itemType") != "note":
                return {"success": False, "error": f"not a Zotero note: {note_key}"}
            updated = dict(data)
            updated["note"] = note_html
            if parent and not updated.get("parentItem"):
                updated["parentItem"] = parent
            action = "update"
            payload = updated
            target = note_key
        else:
            payload = {"itemType": "note", "parentItem": parent, "note": note_html}
            action = "create"
            target = parent
        planned = {
            "action": action,
            "target": target,
            "file": self.rel(path),
            "title": title,
            "html_preview": note_html,
            "unsupported_markdown": unsupported,
        }
        if dry_run or not yes:
            planned["requires_yes"] = not yes
            return {"success": True, "planned": planned}
        if action == "create":
            response = self.zotero_web_post("/items", [payload])
            created = response.get("successful", {}).get("0") or {}
            new_key = created.get("key")
            if not new_key:
                return {"success": False, "planned": planned, "response": response, "error": "Zotero note creation returned no item key"}
            data = created.get("data", {})
            self.update_frontmatter(path, {
                "origin": clean(meta.get("origin")) or "local-wiki-note",
                "zotero_note_key": new_key,
                "zotero_note_version": data.get("version") or created.get("version"),
                "zotero_parent_key": parent,
                "updatedAt": datetime.now().isoformat(timespec="seconds"),
            })
            return {
                "success": True,
                "action": action,
                "file": self.rel(path),
                "zotero_note_key": new_key,
                "zotero_parent_key": parent,
                "zotero_note_version": data.get("version") or created.get("version"),
            }

        current = self.zotero_web_get(f"/items/{urllib.parse.quote(note_key)}")
        data = current.get("data", current)
        if data.get("itemType") != "note":
            return {"success": False, "error": f"not a Zotero note: {note_key}"}
        data["note"] = note_html
        if parent and not data.get("parentItem"):
            data["parentItem"] = parent
        version = data.get("version") or current.get("version")
        response = self.zotero_web_put(f"/items/{urllib.parse.quote(note_key)}", data, version=version)
        updated = self.zotero_web_get(f"/items/{urllib.parse.quote(note_key)}")
        updated_data = updated.get("data", updated)
        self.update_frontmatter(path, {
            "zotero_note_key": note_key,
            "zotero_note_version": updated_data.get("version") or updated.get("version"),
            "updatedAt": datetime.now().isoformat(timespec="seconds"),
        })
        return {
            "success": True,
            "action": action,
            "file": self.rel(path),
            "zotero_note_key": note_key,
            "zotero_note_version": updated_data.get("version") or updated.get("version"),
            "response": response,
        }

    def pull(self, source_file: str | None = None, item_key: str | None = None, dry_run: bool = True, yes: bool = False) -> dict:
        """从 Zotero 顶层 item 拉取已映射属性到单篇 source。"""
        from researcher.manage.property_sync import ItemPropertySync
        return ItemPropertySync(self).pull(source_file=source_file, item_key=item_key, dry_run=dry_run, yes=yes)

    def push(self, source_file: str | None = None, item_key: str | None = None, dry_run: bool = True, yes: bool = False, clear_fields: list[str] | None = None, replace_issn: bool = False) -> dict:
        """从单篇 source 推送已映射属性到 Zotero 顶层 item。"""
        from researcher.manage.property_sync import ItemPropertySync
        return ItemPropertySync(self).push(source_file=source_file, item_key=item_key, dry_run=dry_run, yes=yes, clear_fields=clear_fields, replace_issn=replace_issn)

    def query(
        self,
        query: str,
        max_results: int = 80,
        regex: bool = False,
        detailed: bool = False,
        include_raw: bool = False,
        report_path: str | None = None,
    ) -> dict:
        """Search across wiki projects and aggregate by page by default."""
        if not query.strip():
            return {"success": False, "error": "query is empty"}
        terms = [query] if regex else [t for t in re.split(r"[\s,;]+", query) if t]
        pattern = re.compile(query if regex else "|".join(re.escape(t) for t in terms), re.I)
        roots = ["sources", "syntheses", "concepts", "entities", "reports"]
        if include_raw:
            roots.append("raw")
        line_rows: list[dict] = []
        for dirname in roots:
            root = self.wiki_root / dirname
            for path in wiki_files(self.wiki_root, root):
                rel = self.rel(path)
                if rel.endswith("/index.md") or re.match(r"reports/.*cross-project.*\.md$", rel):
                    continue
                title = self.title(path)
                page_type = self.type(path)
                for line_no, line in enumerate(path.read_text(encoding="utf-8-sig", errors="ignore").splitlines(), start=1):
                    if not pattern.search(line):
                        continue
                    score = self.score(rel, page_type, title, line, terms)
                    line_rows.append({
                        "project": self.project(rel, line),
                        "pageType": page_type,
                        "title": title,
                        "file": rel,
                        "line": line_no,
                        "score": score,
                        "text": line.strip(),
                    })
        line_rows.sort(key=lambda r: (-r["score"], r["project"], r["pageType"], r["file"], r["line"]))
        if detailed:
            rows = line_rows[:max_results]
        else:
            grouped: dict[str, list[dict]] = {}
            for row in line_rows:
                grouped.setdefault(row["file"], []).append(row)
            rows = []
            for file, group in grouped.items():
                group.sort(key=lambda r: (-r["score"], r["line"]))
                first = group[0]
                project = next((r["project"] for r in group if r["project"] != "wiki-general"), first["project"])
                score = max(r["score"] for r in group) + min(len(group), 20) * 2
                rows.append({
                    "project": project,
                    "pageType": first["pageType"],
                    "title": first["title"],
                    "file": file,
                    "firstLine": first["line"],
                    "matchCount": len(group),
                    "score": score,
                    "sample": first["text"],
                })
            rows.sort(key=lambda r: (-r["score"], r["project"], r["pageType"], r["file"]))
            rows = rows[:max_results]
        written_report = None
        if report_path:
            written_report = self.report(query, rows, report_path, detailed=detailed)
        return {
            "success": True,
            "query": query,
            "result_count": len(rows),
            "detailed": detailed,
            "report_path": written_report,
            "results": rows,
        }

    def score(self, rel: str, page_type: str, title: str, text: str, terms: list[str]) -> int:
        score = 0
        for term in terms:
            if regex_safe_search(term, title):
                score += 6
            if regex_safe_search(term, text):
                score += 2
        score += {"source": 5, "synthesis": 4, "concept": 3, "report": 2, "entity": 1}.get(page_type, 0)
        if "all-papers" in rel:
            score -= 1
        return score

    def report(self, query: str, rows: list[dict], report_path: str, detailed: bool = False) -> str:
        path = wiki_path(self.wiki_root, report_path, "reports", suffixes={".md"})
        path.parent.mkdir(parents=True, exist_ok=True)
        created = datetime.now().strftime("%Y-%m-%d")
        slug = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff_-]+", "-", path.stem).strip("-")
        lines = [
            "---",
            "pageType: report",
            f"id: report.{slug}",
            f"title: Cross-project search: {query}",
            f"created: {created}",
            "scope: cross-project search",
            "---",
            "",
            f"# Cross-project search: {query}",
            "",
            "| Project | Type | Page | Hits | First line | Match |",
            "|---|---|---|---:|---:|---|",
        ]
        for row in rows:
            match_text = row.get("text") if detailed else row.get("sample")
            line_no = row.get("line") if detailed else row.get("firstLine")
            hits = 1 if detailed else row.get("matchCount")
            safe_text = str(match_text or "").replace("|", "\\|")
            page = row["file"].removesuffix(".md")
            lines.append(f"| {row['project']} | {row['pageType']} | [[{page}|{row['title']}]] | {hits} | {line_no} | {safe_text} |")
        path.write_text("\n".join(lines), encoding="utf-8")
        return str(path)

    def zotero_item(self, item_key: str, strict: bool = False) -> dict | None:
        """通过 Zotero Web API 读取单个顶层条目。"""
        if not re.fullmatch(r"[A-Za-z0-9]{8}", item_key):
            raise ValueError("Zotero item key 必须为 8 位字母或数字")
        path = f"/items/{item_key}"
        try:
            item = self.zotero_web_get(path)
            data = item.get("data", item) if isinstance(item, dict) else {}
            if data and data.get("itemType") not in {"attachment", "note", "annotation"}:
                return self._zotero_record(item)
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
            start, total = 0, None
            while total is None or start < total:
                query = urllib.parse.urlencode({"limit": 100, "start": start})
                request = urllib.request.Request(
                    zotero_url(self.zotero_web_base(), base_path + "?" + query),
                    headers=self.zotero_web_headers(),
                )
                with open_service(request, timeout=DEFAULTS["manage"]["zotero"]["timeout"]) as response:
                    payload = json.loads(response.read().decode("utf-8", errors="replace"))
                    header_total = response.headers.get("Total-Results")
                if not isinstance(payload, list):
                    raise RuntimeError("Zotero inventory response is not a list")
                for item in payload:
                    data = item.get("data", item)
                    reason = "deleted" if data.get("deleted") else data.get("itemType")
                    if reason in excluded:
                        excluded[reason] += 1
                    elif self._top_level(item):
                        records.append(self._zotero_record(item))
                start += len(payload)
                total = int(header_total) if header_total and header_total.isdigit() else None
                if not payload or (total is None and len(payload) < 100):
                    break
            return records, {"zotero_access": "web", "zotero_total": len(records), "zotero_api_total": total or start, "zotero_excluded": excluded, "collection_key": collection_key}
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Zotero inventory blocked: HTTP {exc.code}") from None
        except (OSError, ValueError, TypeError, AttributeError):
            raise RuntimeError("Zotero inventory blocked: invalid response") from None

    def zotero_create_item(self, payload: dict) -> dict:
        """创建顶层书目并返回真实 item key，不在此处吞掉部分失败信息。"""
        response = self.zotero_web_post("/items", [payload])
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
        return self.zotero_web_put(f"/items/{urllib.parse.quote(item_key)}", data, version=version)

    def _top_level(self, item: dict) -> bool:
        data = item.get("data", item) if isinstance(item, dict) else {}
        return bool(data) and data.get("itemType") not in {"attachment", "note", "annotation"} and not data.get("deleted")

    def _zotero_record(self, item: dict) -> dict:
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

    def zotero_web_base(self) -> str:
        return zotero_base(
            self.zotero_web_api_url, self.zotero_library_type,
            self.zotero_library_id, self.zotero_api_key,
        )

    def zotero_web_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Zotero-API-Version": "3",
            "Zotero-API-Key": self.zotero_api_key,
            "Content-Type": "application/json",
        }
        if extra:
            headers.update(extra)
        return headers

    def _zotero_request(self, method: str, path: str, payload=None, *, version=None, root=False, raw=False):
        library = self.zotero_web_base()
        url = zotero_url(self.zotero_web_api_url if root else library, path)
        extra = {"If-Unmodified-Since-Version": str(version)} if version else {}
        req = urllib.request.Request(
            url, method=method, headers=self.zotero_web_headers(extra),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None,
        )
        try:
            with open_service(req, timeout=DEFAULTS["manage"]["zotero"]["timeout"]) as response:
                if method == "DELETE":
                    return {"status": response.status}
                text = response.read().decode("utf-8")
                if raw:
                    return text
                return json.loads(text) if text.strip() or method == "GET" else {}
        except urllib.error.HTTPError as exc:
            # 保留状态码前缀，使严格查询仍能区分 404 和服务不可用。
            raise RuntimeError(f"Zotero Web API {method} failed: HTTP {exc.code}: request rejected") from None
        except (OSError, ValueError):
            raise RuntimeError(f"Zotero Web API {method} failed: invalid response") from None

    def zotero_web_get(self, path: str):
        return self._zotero_request("GET", path)

    def zotero_web_get_root(self, path: str):
        """读取 Zotero API 根级 schema 端点。"""
        return self._zotero_request("GET", path, root=True)

    def zotero_web_post(self, path: str, payload: object) -> dict:
        return self._zotero_request("POST", path, payload)

    def zotero_web_put(self, path: str, payload: object, version: object | None = None) -> dict:
        return self._zotero_request("PUT", path, payload, version=version)

    def zotero_web_patch(self, path: str, payload: object, version: object | None = None) -> dict:
        return self._zotero_request("PATCH", path, payload, version=version)

    def zotero_web_delete(self, path: str, version: object) -> dict:
        """按 Zotero item version 条件删除单个条目；调用方负责回读验证。"""
        if not version:
            raise RuntimeError("Zotero item 缺少版本号，禁止删除")
        return self._zotero_request("DELETE", path, version=version)

    def zotero_web_raw(self, path: str) -> str:
        return self._zotero_request("GET", path, raw=True)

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

    def year(self, raw: object) -> str | None:
        match = re.search(r"\d{4}", str(raw or ""))
        return match.group(0) if match else None

    def kind(self, item_type: str | None) -> str | None:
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

    def pdf(self, item_key: str) -> dict | None:
        try:
            children = self.zotero_web_get(f"/items/{urllib.parse.quote(item_key)}/children")
        except RuntimeError:
            return None
        for child in children:
            data = child.get("data", child)
            if data.get("itemType") == "attachment" and "pdf" in str(data.get("contentType", "")).lower():
                return {"key": child.get("key") or data.get("key"), "title": data.get("title") or "PDF"}
        return None

    def text(self, attachment_key: str, slug: str, dry_run: bool = False) -> tuple[str | None, int | None]:
        try:
            data = self.zotero_web_get(f"/items/{urllib.parse.quote(attachment_key)}/fulltext")
        except RuntimeError:
            return None, None
        content = data.get("content", "") if isinstance(data, dict) else ""
        if not content:
            return None, 0
        rel = f"raw/{slug}-zotero-fulltext.txt"
        if not dry_run:
            path = wiki_path(self.wiki_root, rel, "raw")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return rel, len(content)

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

    def find_synthesis_by_note(self, note_key: str) -> Path | None:
        if not note_key:
            return None
        pattern = re.compile(rf"^\s*zotero_note_key:\s*['\"]?{re.escape(note_key)}['\"]?\s*$", re.M)
        for path in wiki_files(self.wiki_root, self.syntheses_dir, recursive=False):
            text = path.read_text(encoding="utf-8-sig", errors="ignore")
            if pattern.search(text):
                return path
        return None

    def html_title(self, html: str) -> str | None:
        match = re.search(r"<h1[^>]*>(.*?)</h1>", html or "", re.I | re.S)
        if not match:
            return None
        text = re.sub(r"<[^>]+>", "", match.group(1))
        return re.sub(r"\s+", " ", text).strip() or None

    def excluded_zotero_pull_parent(self, parent_title: str | None) -> bool:
        return bool(parent_title and parent_title in self.zotero_pull_excluded_parent_titles)

    def zotero_note_synthesis(self, note: dict, parent_item: dict, title: str) -> str:
        data = note.get("data", note)
        parent = parent_item.get("data", parent_item)
        note_key = note.get("key") or data.get("key")
        parent_key = parent_item.get("key") or parent.get("key") or data.get("parentItem")
        doi = clean(parent.get("DOI"))
        arxiv = self.arxiv_id(parent.get("url") or "", doi)
        source_path = f"knowledge/notes/{note_slug(title)}-{note_key}.md"
        lines = [
            "---",
            "pageType: synthesis",
            f"id: synthesis.{note_slug(title + '-' + note_key)}",
            f"title: {quote(title)}",
            f'createdAt: "{data.get("dateAdded", "")}"',
            f'updatedAt: "{data.get("dateModified", "")}"',
            "origin: zotero-note",
            f"zotero_note_key: {note_key}",
            f"zotero_note_version: {data.get('version') or note.get('version')}",
        ]
        if parent_key:
            lines.append(f"zotero_parent_key: {parent_key}")
        if parent.get("title"):
            lines.append(f"zotero_parent_title: {quote(parent.get('title'))}")
        if parent.get("itemType"):
            lines.append(f"zotero_parent_type: {self.kind(parent.get('itemType'))}")
        if parent_key:
            lines.extend(["zotero_refs:", f"  - key: {parent_key}", "    role: primary"])
        lines.extend(["sources:", f"  - {source_path}", "---", "", f"# {title}", ""])
        lines.append(self.html_to_markdown(data.get("note", "")).strip())
        lines.append("")
        return "\n".join(lines)

    def arxiv_id(self, url: str, doi: str | None) -> str | None:
        text = " ".join([url or "", doi or ""])
        match = re.search(r"(?:arxiv(?:\.org/abs/|:)|ARXIV\.)(\d{4}\.\d{4,5})(?:v\d+)?", text, re.I)
        return match.group(1) if match else None

    def html_to_markdown(self, html: str) -> str:
        parser = ZoteroNoteMarkdownParser()
        parser.feed(html or "")
        return parser.markdown()

    def markdown_note_html(self, title: str, markdown: str) -> str:
        lines = [f'<div data-schema-version="9"><h1>{escape(title)}</h1>']
        in_list = False
        for raw in markdown.splitlines():
            line = raw.rstrip()
            if not line:
                if in_list:
                    lines.append("</ul>")
                    in_list = False
                continue
            if line.startswith("# "):
                if in_list:
                    lines.append("</ul>")
                    in_list = False
                lines.append(f"<h1>{escape(line[2:].strip())}</h1>")
            elif line.startswith("## "):
                if in_list:
                    lines.append("</ul>")
                    in_list = False
                lines.append(f"<h2>{escape(line[3:].strip())}</h2>")
            elif line.startswith("### "):
                if in_list:
                    lines.append("</ul>")
                    in_list = False
                lines.append(f"<h3>{escape(line[4:].strip())}</h3>")
            elif line.startswith(("- ", "* ")):
                if not in_list:
                    lines.append("<ul>")
                    in_list = True
                lines.append(f"<li>{self.inline_markdown_html(line[2:].strip())}</li>")
            elif line.strip() in {"---", "***"}:
                if in_list:
                    lines.append("</ul>")
                    in_list = False
                lines.append("<hr>")
            else:
                if in_list:
                    lines.append("</ul>")
                    in_list = False
                lines.append(f"<p>{self.inline_markdown_html(line)}</p>")
        if in_list:
            lines.append("</ul>")
        lines.append("</div>")
        return "\n".join(lines)

    def unsupported_markdown(self, markdown: str) -> list[str]:
        """列出当前 Zotero HTML 转换器不能无损表达的 Markdown 结构。"""
        patterns = {
            "table": r"^\s*\|.*\|\s*$",
            "blockquote": r"^\s*>\s+",
            "ordered-list": r"^\s*\d+[.)]\s+",
            "task-list": r"^\s*[-*]\s+\[[ xX]\]\s+",
            "image": r"!\[[^\]]*\]\([^)]*\)",
            "wikilink": r"!?\[\[[^\]]+\]\]",
        }
        return [name for name, pattern in patterns.items() if re.search(pattern, markdown, re.M)]

    def inline_markdown_html(self, text: str) -> str:
        safe = escape(text)
        safe = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", safe)
        safe = re.sub(r"`(.+?)`", r"<code>\1</code>", safe)
        return safe

    def update_frontmatter(self, path: Path, fields: dict[str, object]) -> None:
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
        if not text.startswith("---"):
            return
        end = text.find("\n---", 3)
        if end < 0:
            return
        front = text[3:end].strip("\n").splitlines()
        keys = set(fields)
        kept = [line for line in front if line.split(":", 1)[0].strip() not in keys]
        for key, value in fields.items():
            kept.append(f"{key}: {quote(value) if isinstance(value, str) else value}")
        path.write_text("---\n" + "\n".join(kept) + text[end:], encoding="utf-8")


class ZoteroNoteMarkdownParser(HTMLParser):
    """Small Zotero note HTML to Markdown converter."""

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.bold = False
        self.in_li = False

    def handle_starttag(self, tag: str, attrs):
        if tag in {"h1", "h2", "h3"}:
            self.breaks(2)
            self.parts.append({"h1": "# ", "h2": "## ", "h3": "### "}[tag])
        elif tag == "p":
            self.breaks(2)
        elif tag == "br":
            self.parts.append("\\\n")
        elif tag == "hr":
            self.breaks(2)
            self.parts.append("---")
            self.breaks(2)
        elif tag in {"strong", "b"}:
            self.parts.append("**")
            self.bold = True
        elif tag == "li":
            self.breaks(1)
            self.parts.append("- ")
            self.in_li = True

    def handle_endtag(self, tag: str):
        if tag in {"strong", "b"} and self.bold:
            self.parts.append("**")
            self.bold = False
        elif tag in {"h1", "h2", "h3", "p", "li", "ul", "ol"}:
            self.breaks(1 if tag == "li" else 2)
            if tag == "li":
                self.in_li = False

    def handle_data(self, data: str):
        text = re.sub(r"\s+", " ", data)
        if text.strip():
            self.parts.append(text)

    def breaks(self, count: int):
        current = "".join(self.parts)
        existing = len(current) - len(current.rstrip("\n"))
        self.parts.append("\n" * max(0, count - existing))

    def markdown(self) -> str:
        text = "".join(self.parts)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip() + "\n"


def regex_safe_search(term: str, text: str) -> bool:
    try:
        return re.search(re.escape(term), text, re.I) is not None
    except re.error:
        return term.lower() in text.lower()


def quote(value: object) -> str:
    text = str(value or "").replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'
