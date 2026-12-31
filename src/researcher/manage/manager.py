"""管理本地页面并协调 Zotero 绑定与属性同步。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re

from researcher.configuration import config
from researcher.extensions.zotero.client import ZoteroClient
from researcher.extensions.zotero.items import ZoteroItems
from researcher.extensions.zotero.notes import note_title
from researcher.paths import wiki_files, wiki_path, wiki_root
from researcher.wiki.query import list_sources


class WikiSourceManager:
    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or config()
        manage_cfg = self.cfg.get("manage", self.cfg)
        self.wiki_root = wiki_root(manage_cfg)
        self.sources_dir = self.wiki_root / "sources"
        self.syntheses_dir = self.wiki_root / "syntheses"
        self.reports_dir = self.wiki_root / "reports"
        self.zotero_items = ZoteroItems(self.wiki_root, ZoteroClient(manage_cfg.get("zotero", {})))

    def rel(self, path: Path) -> str:
        return path.relative_to(self.wiki_root).as_posix()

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
            for page in sorted(grouped[page_type], key=lambda p: (note_title(p).lower(), self.rel(p).lower())):
                rel = self.rel(page).removesuffix(".md")
                lines.append(f"- [[{rel}|{note_title(page)}]]")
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
                title = note_title(path)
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


def regex_safe_search(term: str, text: str) -> bool:
    try:
        return re.search(re.escape(term), text, re.I) is not None
    except re.error:
        return term.lower() in text.lower()
