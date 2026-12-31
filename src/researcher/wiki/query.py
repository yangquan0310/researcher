"""读取本地笔记，按来源、条件或关键词查询并汇总。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re

from researcher._redaction import redact_note_blocks
from researcher.paths import checked_wiki_root, wiki_files, wiki_path
from researcher.wiki.frontmatter import clean, frontmatter
from researcher.wiki.notes import is_note, note_path
from researcher.wiki.validation import all_pages


def query_notes(root: Path, *, path: str | None, keyword: str | None, limit: int | None) -> dict:
    """按相对路径读取内容，或在本地标题、正文中做字面检索。"""
    if path is not None:
        if limit is not None:
            raise ValueError("--limit 仅用于关键词查询")
        target = note_path(root, path)
        if not target.is_file():
            raise ValueError("未找到对应的 Markdown 笔记")
        text = target.read_text(encoding="utf-8-sig")
        items = [{"path": target.relative_to(root).as_posix(), "content": redact_note_blocks(text)}]
    else:
        if not keyword or not keyword.strip() or (limit is not None and limit < 1):
            raise ValueError("关键词不能为空，返回条数须为正整数")
        checked_wiki_root(root)
        pattern = re.compile(re.escape(keyword.strip()), re.IGNORECASE)
        items = []
        for page in all_pages(root):
            rel = page.relative_to(root).as_posix()
            if not is_note(rel.split("/")):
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


def list_sources(root: Path) -> list[dict]:
    """列出 sources/ 直属来源页，不递归遍历子目录。"""
    result = []
    for f in wiki_files(root, root / "sources", recursive=False):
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


def get(root: Path, source_id: str) -> dict:
    """单篇详情（含完整 frontmatter）"""
    sources = list_sources(root)
    match = next((s for s in sources if s["id"] == source_id), None)
    if not match:
        return {"success": False, "error": f"未找到 source: {source_id}"}
    fpath = wiki_path(root, root / "sources" / match["file"], "sources", suffixes={".md"})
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


def filter_sources(root: Path, conditions: dict) -> list[dict]:
    """按条件筛选

    conditions 支持的 key:
    - has_zotero_key: bool
    - has_doi: bool
    - pageType: str
    """
    sources = list_sources(root)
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


def stats(root: Path) -> dict:
    """统计 wiki 现状"""
    sources = list_sources(root)
    with_zk = sum(1 for s in sources if s.get("zotero_item_key"))
    with_doi = sum(1 for s in sources if s.get("zotero_doi"))
    page_types: dict[str, int] = {}
    for s in sources:
        pt = s.get("pageType", "unknown")
        page_types[pt] = page_types.get(pt, 0) + 1
    return {
        "wiki_root": str(root),
        "total_sources": len(sources),
        "sources_with_zotero_key": with_zk,
        "sources_with_doi": with_doi,
        "sources_by_pageType": page_types,
        "total_syntheses": len(wiki_files(root, root / "syntheses", recursive=False, suffix=".md")),
        "total_concepts": len(wiki_files(root, root / "concepts", recursive=False, suffix=".md")),
        "total_entities": len(wiki_files(root, root / "entities", recursive=False, suffix=".md")),
        "total_reports": len(wiki_files(root, root / "reports", recursive=False, suffix=".md")),
        "raw_papers": len(wiki_files(root, root / "raw/papers", recursive=False, suffix=".pdf")),
        "computed_at": datetime.now().isoformat(timespec="seconds"),
    }
