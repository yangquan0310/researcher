"""本地笔记路径、排他创建和来源页替换。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import tempfile

import yaml

from researcher.paths import checked_wiki_root, create_new_file, wiki_path
from researcher.wiki.frontmatter import UniqueKeySafeLoader, frontmatter
from researcher.wiki.validation import PAGE_TYPES, all_pages, lint_schema


def slug(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-")
    return text[:120].strip("-") or "source"


def is_note(parts: list[str]) -> bool:
    return (len(parts) >= 2 and parts[0] in PAGE_TYPES
            and all(part and not part.startswith(".") for part in parts)
            and parts[-1].lower() not in {"agents.md", "agents.override.md"})


def note_path(root: Path, name: str) -> Path:
    """本地读写只接受六个内容目录中的相对路径。"""
    parts = name.replace("\\", "/").split("/")
    if not is_note(parts):
        raise ValueError("请指定内容目录内的 Markdown 笔记路径")
    return wiki_path(checked_wiki_root(root), name, suffixes={".md"})


def write(root: Path, name: str, content: str, *, yes: bool = False) -> dict:
    """从完整 Markdown 或普通原始笔记新建一页，不覆盖已有文件。"""
    target = note_path(root, name)
    if not target.parent.is_dir():
        raise ValueError("目标目录不存在，请先核对 wiki 或执行 manage init")
    if target.exists():
        raise ValueError("目标文件已存在，已保留原文件")
    rel = target.relative_to(root).as_posix()
    text = content.removeprefix("\ufeff").replace("\r\n", "\n")
    if not text.strip() or "\0" in text:
        raise ValueError("笔记内容为空或含有空字符")
    if text.partition("\n")[0].rstrip() != "---" and rel.startswith("raw/notes/"):
        now = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
        meta = {"title": target.stem, "pageType": "raw", "id": "raw." + slug(target.stem),
                "createdAt": now, "updatedAt": now, "rawType": "note", "path": rel}
        front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)
        text = f"---\n{front}---\n\n{text}"
    else:
        match = re.match(r"^---[ \t]*\n(.*?)\n---[ \t]*\n", text, re.DOTALL)
        if not match or not text[match.end():].strip():
            raise ValueError("请提供包含 YAML 属性和正文的完整 Markdown")
        try:
            meta = yaml.load(match[1], Loader=UniqueKeySafeLoader)
        except (yaml.YAMLError, ValueError, TypeError) as exc:
            raise ValueError("笔记的 YAML 无效或包含重复字段") from exc
    area = rel.split("/", 1)[0]
    if not isinstance(meta, dict) or meta.get("pageType") != PAGE_TYPES[area]:
        raise ValueError("页面类型与目标目录不一致")
    issues = []
    lint_schema(rel, meta, issues)
    if issues:
        raise ValueError("笔记缺少必要字段或格式无效，请核对 " + issues[0].get("field", "id"))
    if meta["id"] != meta["id"].strip():
        raise ValueError("页面标识符不能含首尾空白")
    if area == "raw" and (meta["path"] != rel or
                          rel.startswith("raw/notes/") and meta["rawType"] != "note"):
        raise ValueError("原始材料的路径或类型与文件位置不一致")
    for page in all_pages(root):
        existing = page.read_text(encoding="utf-8-sig", errors="replace")
        if frontmatter(existing)[0].get("id") == meta["id"]:
            raise ValueError("页面标识符已存在")
    if yes:
        create_new_file(note_path(root, name), text.encode("utf-8"))
    item = {"path": rel, "id": meta["id"], "title": meta["title"], "action": "created" if yes else "create"}
    return {"success": True, "dry_run": not yes, "items": [item], "stats": {"created": int(yes)}}


def atomic_write(root: Path, path: Path, content: str, *, newline: str | None = None) -> None:
    """以临时文件替换方式写入，避免中途中断损坏 source 页面。"""
    path = wiki_path(root, path, "sources", suffixes={".md"})
    if not path.is_file():
        raise ValueError("来源页不存在")
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", newline=newline, delete=False, dir=path.parent, suffix=".tmp")
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(content)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
