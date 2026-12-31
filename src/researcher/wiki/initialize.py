"""预览并补齐 Wiki 目录和包内操作指南。"""

from __future__ import annotations

from pathlib import Path

from researcher.paths import checked_wiki_root, create_new_file, wiki_path
from researcher.wiki.validation import PAGE_TYPES, REQUIRED_FILES


def init(root: Path, *, yes: bool = False, forbidden: tuple[str, ...] = ()) -> dict:
    """预检整个 wiki，确认后只补齐缺少的目录和指南。"""
    root = checked_wiki_root(root)
    raw_dirs = [f"raw/{name}" for name in ("articles", "papers", "books", "notes", "assets")]
    items, conflicts, errors = [], [], []
    for name in [*PAGE_TYPES, *raw_dirs, *REQUIRED_FILES]:
        directory = name not in REQUIRED_FILES
        try:
            target = wiki_path(root, name)
            if name in forbidden:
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
