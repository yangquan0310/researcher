"""管理本地 wiki、查询和新建笔记，并按需与 Zotero 交换数据。"""

from __future__ import annotations

import os
import re
import json
import urllib.parse
import urllib.request
import urllib.error
import tempfile
from html import escape
from html.parser import HTMLParser
from datetime import datetime, timedelta, timezone
from pathlib import Path
import yaml

from researcher._redaction import redact_note_blocks
from researcher.paths import checked_wiki_root, create_new_file, wiki_files, wiki_path
from researcher.transport import ServiceConfigurationError, open_service, zotero_base, zotero_url
from researcher._settings import DEFAULTS
from researcher.utils import config, frontmatter, wiki_root


PAGE_TYPES = {
    "concepts": "concept", "entities": "entity", "raw": "raw", "reports": "report",
    "sources": "source", "syntheses": "synthesis",
}


class DuplicateYamlKeyError(ValueError):
    def __init__(self, key: object, line: int):
        self.key = key
        self.line = line
        super().__init__(f"duplicate YAML key: {key}")


class _UniqueKeySafeLoader(yaml.SafeLoader):
    pass


def _construct_unique_mapping(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError:
            duplicate = False
        if duplicate:
            raise DuplicateYamlKeyError(key, key_node.start_mark.line)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeySafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


class WikiSourceManager:
    """Codex wiki workbench: source list, validation, lint, cross-search."""

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or config()
        manage_cfg = self.cfg.get("manage", self.cfg)
        self.wiki_root = wiki_root(manage_cfg)
        self.sources_dir = self.wiki_root / "sources"
        self.syntheses_dir = self.wiki_root / "syntheses"
        self.concepts_dir = self.wiki_root / "concepts"
        self.entities_dir = self.wiki_root / "entities"
        self.reports_dir = self.wiki_root / "reports"
        self.raw_papers_dir = self.wiki_root / "raw" / "papers"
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
        self.required_dirs = list(PAGE_TYPES)
        self.required_files = ["AGENTS.md"]
        self.forbidden_root_items = list(manage_cfg.get("validation", {}).get(
            "forbidden_root_items", DEFAULTS["manage"]["validation"]["forbidden_root_items"],
        ))

    def _scan(self) -> list[dict]:
        """扫描 wiki sources/ 返回所有 source 摘要"""
        result = []
        for f in wiki_files(self.wiki_root, self.sources_dir, recursive=False):
            if f.name.startswith("_") or f.name == "index.md":
                continue
            content = f.read_text(encoding="utf-8")
            meta, _ = frontmatter(content)
            if not meta.get("id"):
                continue
            zotero_item_key = clean(meta.get("zotero_item_key"))
            zotero_doi = clean(meta.get("zotero_doi"))
            result.append({
                "id": meta.get("id"),
                "file": f.name,
                "title": meta.get("title", ""),
                "zotero_item_key": zotero_item_key,
                "zotero_doi": zotero_doi,
                "pageType": meta.get("pageType", "source"),
            })
        return result

    def pages(self) -> list[Path]:
        pages: list[Path] = []
        for dirname in self.required_dirs:
            root = self.wiki_root / dirname
            pages.extend(wiki_files(self.wiki_root, root))
        return pages

    @staticmethod
    def _is_note(parts: list[str]) -> bool:
        return (len(parts) >= 2 and parts[0] in PAGE_TYPES
                and all(part and not part.startswith(".") for part in parts)
                and parts[-1].lower() not in {"agents.md", "agents.override.md"})

    def _note_path(self, name: str) -> Path:
        """本地读写只接受六个内容目录中的相对路径。"""
        parts = name.replace("\\", "/").split("/")
        if not self._is_note(parts):
            raise ValueError("请指定内容目录内的 Markdown 笔记路径")
        return wiki_path(checked_wiki_root(self.wiki_root), name, suffixes={".md"})

    def write(self, name: str, content: str, *, yes: bool = False) -> dict:
        """从完整 Markdown 或普通原始笔记新建一页，不覆盖已有文件。"""
        target = self._note_path(name)
        if not target.parent.is_dir():
            raise ValueError("目标目录不存在，请先核对 wiki 或执行 manage init")
        if target.exists():
            raise ValueError("目标文件已存在，已保留原文件")
        rel = self.rel(target)
        text = content.removeprefix("\ufeff").replace("\r\n", "\n")
        if not text.strip() or "\0" in text:
            raise ValueError("笔记内容为空或含有空字符")
        if text.partition("\n")[0].rstrip() != "---" and rel.startswith("raw/notes/"):
            now = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
            meta = {"title": target.stem, "pageType": "raw", "id": "raw." + self.slug(target.stem),
                    "createdAt": now, "updatedAt": now, "rawType": "note", "path": rel}
            front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)
            text = f"---\n{front}---\n\n{text}"
        else:
            match = re.match(r"^---[ \t]*\n(.*?)\n---[ \t]*\n", text, re.DOTALL)
            if not match or not text[match.end():].strip():
                raise ValueError("请提供包含 YAML 属性和正文的完整 Markdown")
            try:
                meta = yaml.load(match[1], Loader=_UniqueKeySafeLoader)
            except (yaml.YAMLError, ValueError, TypeError) as exc:
                raise ValueError("笔记的 YAML 无效或包含重复字段") from exc
        area = rel.split("/", 1)[0]
        if not isinstance(meta, dict) or meta.get("pageType") != PAGE_TYPES[area]:
            raise ValueError("页面类型与目标目录不一致")
        issues = []
        self.lint_schema(rel, meta, issues)
        if issues:
            raise ValueError("笔记缺少必要字段或格式无效，请核对 " + issues[0].get("field", "id"))
        if meta["id"] != meta["id"].strip():
            raise ValueError("页面标识符不能含首尾空白")
        if area == "raw" and (meta["path"] != rel or
                              rel.startswith("raw/notes/") and meta["rawType"] != "note"):
            raise ValueError("原始材料的路径或类型与文件位置不一致")
        for page in self.pages():
            existing = page.read_text(encoding="utf-8-sig", errors="replace")
            if frontmatter(existing)[0].get("id") == meta["id"]:
                raise ValueError("页面标识符已存在")
        if yes:
            create_new_file(self._note_path(name), text.encode("utf-8"))
        item = {"path": rel, "id": meta["id"], "title": meta["title"], "action": "created" if yes else "create"}
        return {"success": True, "dry_run": not yes, "items": [item], "stats": {"created": int(yes)}}

    def query_notes(self, *, path: str | None, keyword: str | None, limit: int | None) -> dict:
        """按相对路径读取内容，或在本地标题、正文中做字面检索。"""
        if path is not None:
            if limit is not None:
                raise ValueError("--limit 仅用于关键词查询")
            target = self._note_path(path)
            if not target.is_file():
                raise ValueError("未找到对应的 Markdown 笔记")
            text = target.read_text(encoding="utf-8-sig")
            items = [{"path": self.rel(target), "content": redact_note_blocks(text)}]
        else:
            if not keyword or not keyword.strip() or (limit is not None and limit < 1):
                raise ValueError("关键词不能为空，返回条数须为正整数")
            checked_wiki_root(self.wiki_root)
            pattern = re.compile(re.escape(keyword.strip()), re.IGNORECASE)
            items = []
            for page in self.pages():
                rel = self.rel(page)
                if not self._is_note(rel.split("/")):
                    continue
                text = page.read_text(encoding="utf-8-sig", errors="replace")
                meta, body = frontmatter(redact_note_blocks(text))
                title = str(meta.get("title") or page.stem)
                line = next((s.strip() for s in [title, *body.splitlines()] if pattern.search(s)), None)
                if line is not None:
                    items.append({"path": rel, "title": title, "snippet": line})
                    if len(items) == limit:
                        break
        return {"success": True, "items": items, "stats": {"count": len(items)}}

    def select_pages(self, paths: list[str] | None = None, allowed_dirs: set[str] | None = None) -> list[Path]:
        """按 wiki 相对路径选择文件或目录，拒绝越界与空匹配。"""
        pages = [p for p in self.pages() if not allowed_dirs or self.rel(p).split("/", 1)[0] in allowed_dirs]
        if not paths:
            return pages
        selected: set[Path] = set()
        for raw in paths:
            value = raw.replace("\\", "/").rstrip("/")
            if not value or value.startswith("/") or ":" in value or any(part in {"", ".", ".."} for part in value.split("/")):
                raise ValueError("invalid wiki path")
            matches = [p for p in pages if self.rel(p) == value or self.rel(p).startswith(value + "/")]
            if not matches:
                raise ValueError("wiki path has no matching Markdown page")
            selected.update(matches)
        return sorted(selected)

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

    def list(self) -> list[dict]:
        """列出所有 wiki source"""
        return self._scan()

    def get(self, source_id: str) -> dict:
        """单篇详情（含完整 frontmatter）"""
        sources = self._scan()
        match = next((s for s in sources if s["id"] == source_id), None)
        if not match:
            return {"success": False, "error": f"未找到 source: {source_id}"}
        fpath = wiki_path(self.wiki_root, self.sources_dir / match["file"], "sources", suffixes={".md"})
        content = fpath.read_text(encoding="utf-8")
        meta, body = frontmatter(content)
        return {
            "success": True,
            "source": {
                **match,
                "frontmatter": meta,
                "body_preview": body[:500],
                "file_path": str(fpath),
            },
        }

    def filter(self, conditions: dict) -> list[dict]:
        """按条件筛选

        conditions 支持的 key:
        - has_zotero_key: bool
        - has_doi: bool
        - pageType: str
        """
        sources = self._scan()
        result = []
        for s in sources:
            ok = True
            if "has_zotero_key" in conditions:
                if bool(conditions["has_zotero_key"]) != bool(s.get("zotero_item_key")):
                    ok = False
            if "has_doi" in conditions:
                if bool(conditions["has_doi"]) != bool(s.get("zotero_doi")):
                    ok = False
            if "pageType" in conditions:
                if s.get("pageType") != conditions["pageType"]:
                    ok = False
            if ok:
                result.append(s)
        return result

    def merge(self, source_ids: list[str]) -> list[dict]:
        """按 zotero_item_key 去重合并"""
        sources = self._scan()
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

    def stats(self) -> dict:
        """统计 wiki 现状"""
        sources = self._scan()
        with_zk = sum(1 for s in sources if s.get("zotero_item_key"))
        with_doi = sum(1 for s in sources if s.get("zotero_doi"))
        page_types: dict[str, int] = {}
        for s in sources:
            pt = s.get("pageType", "unknown")
            page_types[pt] = page_types.get(pt, 0) + 1
        return {
            "wiki_root": str(self.wiki_root),
            "total_sources": len(sources),
            "sources_with_zotero_key": with_zk,
            "sources_with_doi": with_doi,
            "sources_by_pageType": page_types,
            "total_syntheses": len(wiki_files(self.wiki_root, self.syntheses_dir, recursive=False, suffix=".md")),
            "total_concepts": len(wiki_files(self.wiki_root, self.concepts_dir, recursive=False, suffix=".md")),
            "total_entities": len(wiki_files(self.wiki_root, self.entities_dir, recursive=False, suffix=".md")),
            "total_reports": len(wiki_files(self.wiki_root, self.reports_dir, recursive=False, suffix=".md")),
            "raw_papers": len(wiki_files(self.wiki_root, self.raw_papers_dir, recursive=False, suffix=".pdf")),
            "computed_at": datetime.now().isoformat(timespec="seconds"),
        }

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
        sources = self._scan()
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
        existing = next((s for s in self._scan() if s.get("zotero_item_key") == zotero_key), None)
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
        page_slug = slug or self.slug(f"{first_creator}-{year or 'n-d'}-{paper_title}")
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
                slug = self.slug(f"{title}-{key}")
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
        for source in self._scan():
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

    def init(self, path: str | None = None, *, yes: bool = False) -> dict:
        """预检整个 wiki，确认后只补齐缺少的目录和指南。"""
        root = checked_wiki_root(self.wiki_root if path is None else path)
        raw_dirs = [f"raw/{name}" for name in ("articles", "papers", "books", "notes", "assets")]
        items, conflicts, errors = [], [], []
        for name in [*self.required_dirs, *raw_dirs, *self.required_files]:
            directory = name not in self.required_files
            try:
                target = wiki_path(root, name)
                if name in self.forbidden_root_items:
                    raise ValueError("必需项被配置列为禁用项")
                exists = target.exists()
                if exists and not (target.is_dir() if directory else target.is_file()):
                    raise ValueError("文件与目录类型冲突")
                action = "keep" if exists else "create"
            except ValueError as exc:
                conflicts.append({"path": name, "message": str(exc)})
                action = "conflict"
            items.append({"path": name, "kind": "directory" if directory else "file", "action": action})

        pending = [item for item in items if item["action"] == "create"]
        if conflicts:
            errors.append({"code": "wiki-init-conflict", "message": "目标存在冲突，未创建任何内容"})
        elif any(item["kind"] == "file" for item in pending):
            try:
                # 安装工具可以把只读包资源硬链接到缓存。wiki 中的目标仍须独立。
                template = Path(__file__).with_name("wiki-guide.md")
                if template.is_symlink() or not template.is_file():
                    raise ValueError("缺少包内指南")
                guide = template.read_bytes()
                if not guide.decode("utf-8").strip():
                    raise ValueError("包内指南为空")
            except (ValueError, OSError):
                errors.append({"code": "invalid-template", "message": "包内 wiki 指南缺失或无效，请检查安装"})

        if yes and pending and not errors:
            try:
                checked_wiki_root(root, create=True)
                for item in pending:
                    target = wiki_path(checked_wiki_root(root), item["path"])
                    if item["kind"] == "directory":
                        target.mkdir()
                    else:
                        create_new_file(target, guide)
                    item["action"] = "created"
            except (ValueError, OSError):
                errors.append({"code": "wiki-init-failed", "message": "无法创建缺失项，请检查目标目录后重新预览"})

        actions = [item["action"] for item in items]
        return {
            "success": not errors, "dry_run": not yes, "wiki_root": str(root),
            "items": items, "conflicts": conflicts, "errors": errors,
            "stats": {"existing": actions.count("keep"), "pending": actions.count("create"),
                      "created": actions.count("created"), "conflicts": len(conflicts)},
        }

    def validate(self, source_wiki: str | None = None) -> dict:
        """Validate six-directory Codex wiki structure and forbidden root items."""
        missing_dirs = [d for d in self.required_dirs if not wiki_path(self.wiki_root, d).is_dir()]
        missing_files = [f for f in self.required_files if not wiki_path(self.wiki_root, f).is_file()]
        forbidden_present = [item for item in self.forbidden_root_items if wiki_path(self.wiki_root, item).exists()]

        source_missing: list[str] = []
        if source_wiki:
            src = Path(source_wiki).expanduser().absolute()
            for p in wiki_files(src, suffix=None):
                rel = p.relative_to(src).as_posix()
                if rel in {"WIKI.md", "inbox.md"} or rel.startswith(".openclaw-wiki/"):
                    continue
                if not wiki_path(self.wiki_root, rel).is_file():
                    source_missing.append(rel)

        ok = not missing_dirs and not missing_files and not forbidden_present and not source_missing
        return {
            "success": True,
            "consistent": ok,
            "wiki_root": str(self.wiki_root),
            "missing_dirs": missing_dirs,
            "missing_files": missing_files,
            "forbidden_present": forbidden_present,
            "source_file_missing_count": len(source_missing),
            "source_file_missing": source_missing,
        }

    def lint(self, paths: list[str] | None = None) -> dict:
        """只检查 YAML 字段及链接语法，不核验目标或正文事实。"""
        try:
            selected = self.select_pages(paths)
        except ValueError as exc:
            return {"success": False, "consistent": None, "errors": [{"code": "invalid-path", "message": str(exc)}]}
        issues: list[dict] = []
        wiki_names = {path.stem for path in self.pages()}
        for path in self.wiki_root.glob("*.md"):
            try:
                if wiki_path(self.wiki_root, path).is_file():
                    wiki_names.add(path.stem)
            except ValueError:
                continue
        for path in selected:
            rel = self.rel(path)
            text = path.read_text(encoding="utf-8-sig", errors="ignore")
            if not text.startswith("---"):
                issues.append({"file": rel, "issue": "missing-frontmatter", "line": 1})
                continue
            end = text.find("\n---", 3)
            if end < 0:
                issues.append({"file": rel, "issue": "unclosed-frontmatter", "line": 1})
                continue
            front = text[3:end]
            try:
                metadata = yaml.load(front, Loader=_UniqueKeySafeLoader)
                if not isinstance(metadata, dict):
                    raise ValueError("frontmatter must be a YAML mapping")
            except DuplicateYamlKeyError as exc:
                issues.append({
                    "file": rel,
                    "issue": "duplicate-frontmatter-key",
                    "field": str(exc.key),
                    "line": exc.line + 2,
                })
                continue
            except (yaml.YAMLError, ValueError):
                issues.append({"file": rel, "issue": "invalid-frontmatter-yaml", "line": 1, "message": "无效的 YAML 元数据"})
                continue
            _, body = frontmatter(text)
            self.lint_schema(rel, metadata, issues)
            body_offset = text.find(body, end + 4) if body else len(text)
            self.lint_links(rel, body, text[:body_offset].count("\n"), wiki_names, issues)
        counts: dict[str, int] = {}
        for issue in issues:
            counts[issue["issue"]] = counts.get(issue["issue"], 0) + 1
        return {"success": True, "consistent": not issues, "scope": paths or ["all"], "pages_scanned": len(selected), "issue_count": len(issues), "issue_counts": counts, "issues": issues}

    def lint_schema(self, rel: str, metadata: dict, issues: list[dict]) -> None:
        """只检查 AGENTS.md 必要字段的存在与字段值格式。"""
        expected = PAGE_TYPES[rel.split("/", 1)[0]]
        page_type = clean(metadata.get("pageType"))
        common = ("title", "pageType", "id", "createdAt", "updatedAt")
        for key in common:
            if not clean(metadata.get(key)):
                issues.append({"file": rel, "issue": "missing-required-field", "field": key})
        for key in ("title", "pageType", "id"):
            if metadata.get(key) is not None and not isinstance(metadata[key], str):
                issues.append({"file": rel, "issue": "invalid-field-type", "field": key})
        if page_type and page_type not in PAGE_TYPES.values():
            issues.append({"file": rel, "issue": "invalid-field-value", "field": "pageType", "value": page_type})
        page_id = clean(metadata.get("id"))
        if page_id and isinstance(metadata.get("id"), str) and (not page_type or not page_id.startswith(page_type + ".") or not page_id[len(page_type) + 1:].strip() or re.search(r"\s", page_id)):
            issues.append({"file": rel, "issue": "invalid-page-id", "id": page_id})
        for key in ("createdAt", "updatedAt"):
            value = metadata.get(key)
            if value is not None:
                stamp = value.isoformat() if isinstance(value, datetime) else str(value)
                valid = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+08:00", stamp))
                try:
                    datetime.fromisoformat(stamp)
                except ValueError:
                    valid = False
                if not valid:
                    issues.append({"file": rel, "issue": "invalid-timestamp", "field": key})
        required = {"raw": ("rawType", "path"), "entity": ("entityType",), "report": ("scope",)}.get(expected, ())
        for key in required:
            if not clean(metadata.get(key)):
                issues.append({"file": rel, "issue": "missing-required-field", "field": key})
        if expected == "source":
            # 未声明 Zotero 信息的页面可能是技术 source，不能仅凭正文猜测其性质。
            if clean(metadata.get("zotero_item_key")) or clean(metadata.get("zotero_type")):
                for key in ("zotero_item_key", "zotero_type"):
                    if not clean(metadata.get(key)):
                        issues.append({"file": rel, "issue": "missing-required-field", "field": key})
        enums = {"rawType": {"article", "paper", "book", "note", "asset"}, "entityType": {"person", "organization", "project", "tool", "dataset", "place", "other"}, "zotero_type": {"paper", "review", "meta-analysis", "preprint", "lecture-notes", "report", "book-chapter", "book", "thesis", "software", "dataset"}}
        for key, allowed in enums.items():
            if key in metadata and clean(metadata[key]) and clean(metadata[key]) not in allowed:
                issues.append({"file": rel, "issue": "invalid-field-value", "field": key, "value": str(metadata[key])})

    def lint_links(self, rel: str, body: str, line_offset: int, wiki_names: set[str], issues: list[dict]) -> None:
        """检查链接记法和目标是否存在，不核验目标的语义或内容。"""
        searchable = self._mask_code(body)

        def flag(issue: str, offset: int) -> None:
            issues.append({"file": rel, "issue": issue, "line": line_offset + searchable.count("\n", 0, offset) + 1})

        cursor = 0
        while match := re.search(r"\\?\[\[", searchable[cursor:]):
            start = cursor + match.start()
            opener_end = cursor + match.end()
            escaped = searchable[start] == "\\"
            if escaped:
                flag("escaped-wikilink", start)
            close = searchable.find("]]", opener_end)
            newline = searchable.find("\n", opener_end)
            if close < 0 or (newline >= 0 and newline < close):
                flag("malformed-wikilink", start)
                cursor = opener_end
                continue
            target = searchable[opener_end:close].split("|", 1)[0].strip()
            if not target or "[[" in target:
                flag("malformed-wikilink", start)
            elif not escaped and not self._link_target_exists(rel, target, wiki_names, wikilink=True):
                flag("broken-wikilink", start)
            cursor = close + 2

        for match in re.finditer(r"(?<!\\)!?\[(?:\\.|[^\]\\\n])*\]\(", searchable):
            start = match.start()
            depth = 1
            pos = match.end()
            while pos < len(searchable) and depth:
                if searchable[pos] == "\\":
                    pos += 2
                    continue
                if searchable[pos] == "(":
                    depth += 1
                elif searchable[pos] == ")":
                    depth -= 1
                pos += 1
            destination = searchable[match.end():pos - 1].strip() if not depth else ""
            if not destination:
                flag("malformed-markdown-link", start)
            elif not self._link_target_exists(rel, destination, wiki_names, wikilink=False):
                flag("broken-markdown-link", start)

    def _link_target_exists(self, rel: str, target: str, wiki_names: set[str], *, wikilink: bool) -> bool:
        if not wikilink:
            if target.startswith("<") and ">" in target:
                target = target[1:target.index(">")]
            else:
                target = re.split(r"(?<!\\)\s+", target, maxsplit=1)[0]
        target = urllib.parse.unquote(re.sub(r"\\([ ()])", r"\1", target)).replace("\\", "/")
        if target.startswith("//") or re.match(r"^(?:[A-Za-z]:|file:)", target, re.I):
            return False
        if not target or target.startswith("#") or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target):
            return True
        target = target.split("#", 1)[0].split("?", 1)[0]
        if not target:
            return True
        if wikilink and "/" not in target and Path(target).stem in wiki_names:
            return True
        # 先按词法消解库内的 ../ 引用，范围外目标不得触发文件系统访问。
        root = self.wiki_root
        candidates = [root / target.lstrip("/")]
        if not wikilink and not target.startswith("/"):
            candidates.insert(0, root / Path(rel).parent / target)
        for candidate in candidates:
            try:
                candidate = wiki_path(root, os.path.normpath(candidate))
                if candidate.is_file():
                    return True
                if not candidate.suffix and wiki_path(root, candidate.with_suffix(".md")).is_file():
                    return True
            except ValueError:
                continue
        return False

    @staticmethod
    def _mask_code(text: str) -> str:
        """遮盖代码但保留字符和换行位置，用于报告准确行号。"""
        def mask(value: str) -> str:
            return "".join("\n" if char == "\n" else " " for char in value)

        lines: list[str] = []
        fence: tuple[str, int] | None = None
        for line in text.splitlines(keepends=True):
            marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
            if fence:
                lines.append(mask(line))
                if re.match(r"^ {0,3}" + re.escape(fence[0]) + "{" + str(fence[1]) + r",}\s*$", line):
                    fence = None
            elif marker:
                fence = (marker.group(1)[0], len(marker.group(1)))
                lines.append(mask(line))
            else:
                lines.append(re.sub(r"(?<!\\)`[^`\n]*`", lambda m: mask(m.group()), line))
        return "".join(lines)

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

    def atomic_write(self, path: Path, content: str) -> None:
        """以临时文件替换方式写入，避免中途中断损坏 source 页面。"""
        path = wiki_path(self.wiki_root, path, "sources", suffixes={".md"})
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=path.parent, suffix=".tmp") as handle:
            handle.write(content)
            temporary = Path(handle.name)
        temporary.replace(path)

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

    def slug(self, text: str) -> str:
        text = text.lower()
        text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", text)
        text = re.sub(r"-+", "-", text).strip("-")
        return text[:120].strip("-") or "source"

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
        source_path = f"knowledge/notes/{self.slug(title)}-{note_key}.md"
        lines = [
            "---",
            "pageType: synthesis",
            f"id: synthesis.{self.slug(title + '-' + note_key)}",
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


def clean(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip().strip('"').strip("'")
    if not text or text.lower() in {"null", "none", "pending", "n/a", "na"}:
        return None
    return text


def quote(value: object) -> str:
    text = str(value or "").replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'
