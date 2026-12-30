"""在访问文件前校验 wiki 范围及每一层现有路径。"""

from __future__ import annotations

import os
import stat
from pathlib import Path, PureWindowsPath


def _inspect(path: Path) -> os.stat_result | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise ValueError("无法安全检查本地路径") from None
    # OneDrive 普通文件也可能是重解析点，单独识别联接和符号链接。
    junction = getattr(info, "st_reparse_tag", None) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    if stat.S_ISLNK(info.st_mode) or junction:
        raise ValueError("路径含符号链接或目录联接")
    if not stat.S_ISDIR(info.st_mode) and (not stat.S_ISREG(info.st_mode) or info.st_nlink > 1):
        raise ValueError("拒绝特殊文件或含多个硬链接的文件")
    return info


def _component(part: str) -> None:
    if (part in {"", ".", ".."} or part.endswith((" ", ".")) or ":" in part
            or any(ord(c) < 32 for c in part) or PureWindowsPath(part).is_reserved()):
        raise ValueError("文件名不合法")


def wiki_path(root: Path, value: str | Path, area: str | None = None, *, suffixes=()) -> Path:
    """先按词法限定目录，再逐层检查链接，不探测范围外的目标。"""
    root = root.absolute()
    raw = str(value).replace("\\", "/")
    path = Path(raw)
    if path.is_absolute():
        try:
            path = path.relative_to(root)
        except ValueError:
            raise ValueError("路径超出 wiki 范围") from None
    elif path.anchor or PureWindowsPath(raw).anchor:
        raise ValueError("不允许盘符相对路径或网络路径")
    if not path.parts or (area and path.parts[0] != area):
        raise ValueError("路径超出允许的 wiki 目录")
    if suffixes and path.suffix.lower() not in suffixes:
        raise ValueError("文件类型不受支持")
    current = root
    _inspect(root)
    for part in path.parts:
        _component(part)
        current = current / part
        _inspect(current)
    return current


def local_input(value: str | Path) -> Path:
    """仅用于用户在 CLI 明确指定的上传文件或题录交换文件。"""
    path = Path(value).expanduser().absolute()
    if str(path).startswith(("//", "\\\\")):
        raise ValueError("请使用本地文件")
    for part in path.parts[1:]:
        _component(part)
    for parent in reversed(path.parents):
        _inspect(parent)
    info = _inspect(path)
    if not info or not stat.S_ISREG(info.st_mode):
        raise ValueError("请选择存在的普通文件")
    return path


def wiki_files(root: Path, folder: Path | None = None, *, recursive: bool = True, suffix: str | None = ".md") -> list[Path]:
    """检查目录后再下钻，不能静默跳过无法核验的来源页。"""
    if folder is None:
        folder = root.absolute()
        _inspect(folder)
    else:
        folder = wiki_path(root, folder)
    if not folder.exists():
        return []
    files = []
    pending = [folder]
    while pending:
        parent = pending.pop()
        for child in parent.iterdir():
            info = _inspect(child)
            if info is None:
                raise ValueError("扫描期间目录内容已变化")
            if stat.S_ISDIR(info.st_mode):
                if recursive:
                    pending.append(child)
            elif suffix is None or child.suffix.lower() == suffix:
                files.append(child)
    return sorted(files)
