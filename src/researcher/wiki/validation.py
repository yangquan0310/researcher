"""核查 Wiki 目录、YAML 属性和本地链接。"""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import re
import urllib.parse

import yaml

from researcher.paths import wiki_files, wiki_path
from researcher.wiki.frontmatter import DuplicateYamlKeyError, UniqueKeySafeLoader, clean, frontmatter


PAGE_TYPES = {
    "concepts": "concept", "entities": "entity", "raw": "raw", "reports": "report",
    "sources": "source", "syntheses": "synthesis",
}
REQUIRED_FILES = ("AGENTS.md",)


def all_pages(root: Path) -> list[Path]:
    """按目录顺序递归读取六个内容区的 Markdown 文件列表。"""
    return [path for area in PAGE_TYPES for path in wiki_files(root, root / area)]


def select_pages(root: Path, paths: list[str] | None = None, allowed_dirs: set[str] | None = None) -> list[Path]:
    """按 wiki 相对路径选择文件或目录，拒绝越界与空匹配。"""
    pages = [p for p in all_pages(root) if not allowed_dirs or p.relative_to(root).parts[0] in allowed_dirs]
    if not paths:
        return pages
    by_path = {page.relative_to(root).as_posix(): page for page in pages}
    selected: set[Path] = set()
    for raw in paths:
        value = raw.replace("\\", "/").rstrip("/")
        if not value or value.startswith("/") or ":" in value or any(part in {"", ".", ".."} for part in value.split("/")):
            raise ValueError("invalid wiki path")
        matches = [page for name, page in by_path.items() if name == value or name.startswith(value + "/")]
        if not matches:
            raise ValueError("wiki path has no matching Markdown page")
        selected.update(matches)
    return sorted(selected)


def validate(root: Path, source_wiki: str | None = None, *, forbidden: tuple[str, ...] = ()) -> dict:
    """检查六个核心目录、必需文件、禁用项和对照库文件。"""
    missing_dirs = [d for d in PAGE_TYPES if not wiki_path(root, d).is_dir()]
    missing_files = [f for f in REQUIRED_FILES if not wiki_path(root, f).is_file()]
    forbidden_present = [item for item in forbidden if wiki_path(root, item).exists()]

    source_missing: list[str] = []
    if source_wiki:
        src = Path(source_wiki).expanduser().absolute()
        for p in wiki_files(src, suffix=None):
            rel = p.relative_to(src).as_posix()
            if rel in {"WIKI.md", "inbox.md"} or rel.startswith(".openclaw-wiki/"):
                continue
            if not wiki_path(root, rel).is_file():
                source_missing.append(rel)

    ok = not missing_dirs and not missing_files and not forbidden_present and not source_missing
    return {
        "success": True,
        "consistent": ok,
        "wiki_root": str(root),
        "missing_dirs": missing_dirs,
        "missing_files": missing_files,
        "forbidden_present": forbidden_present,
        "source_file_missing_count": len(source_missing),
        "source_file_missing": source_missing,
    }


def lint(root: Path, paths: list[str] | None = None) -> dict:
    """检查 YAML 字段、链接语法和本地目标是否存在。"""
    try:
        selected = select_pages(root, paths)
    except ValueError as exc:
        return {"success": False, "consistent": None, "errors": [{"code": "invalid-path", "message": str(exc)}]}
    issues: list[dict] = []
    wiki_names = {path.stem for path in all_pages(root)}
    for path in root.glob("*.md"):
        try:
            if wiki_path(root, path).is_file():
                wiki_names.add(path.stem)
        except ValueError:
            continue
    for path in selected:
        rel = path.relative_to(root).as_posix()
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
            metadata = yaml.load(front, Loader=UniqueKeySafeLoader)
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
        lint_schema(rel, metadata, issues)
        body_offset = text.find(body, end + 4) if body else len(text)
        lint_links(root, rel, body, text[:body_offset].count("\n"), wiki_names, issues)
    counts: dict[str, int] = {}
    for issue in issues:
        counts[issue["issue"]] = counts.get(issue["issue"], 0) + 1
    return {"success": True, "consistent": not issues, "scope": paths or ["all"], "pages_scanned": len(selected), "issue_count": len(issues), "issue_counts": counts, "issues": issues}


def lint_schema(rel: str, metadata: dict, issues: list[dict]) -> None:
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


def lint_links(root: Path, rel: str, body: str, line_offset: int, wiki_names: set[str], issues: list[dict]) -> None:
    """检查链接记法和目标是否存在，不核验目标的语义或内容。"""
    searchable = _mask_code(body)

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
        elif not escaped and not _link_target_exists(root, rel, target, wiki_names, wikilink=True):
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
        elif not _link_target_exists(root, rel, destination, wiki_names, wikilink=False):
            flag("broken-markdown-link", start)


def _link_target_exists(root: Path, rel: str, target: str, wiki_names: set[str], *, wikilink: bool) -> bool:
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
