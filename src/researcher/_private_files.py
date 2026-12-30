"""只从指定路径读取配置，在私有用户目录中发布新文件。"""

from __future__ import annotations

import os
from pathlib import Path
import stat
import tempfile


def home_path() -> Path:
    home = Path.home()
    if not home.is_absolute() or ".." in home.parts:
        raise ValueError("无法确定用户主目录")
    return home / ".researcher"


def absolute_path(raw: str, name: str) -> Path:
    under_home = raw.startswith(("~/", "~\\"))
    if under_home and raw[2:].startswith(("/", "\\")):
        raise ValueError(f"{name} 主目录路径无效")
    path = Path.home() / raw[2:] if under_home else Path(raw)
    if (not path.is_absolute() or ".." in path.parts or "\0" in raw
            or (os.name == "nt" and (path.drive.startswith("\\\\") or ":" in raw[2:]))):
        raise ValueError(f"{name} 须为本地绝对路径或主目录下的路径")
    return path


def _regular(path: Path, directory: bool = False, private: bool = False) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    is_expected = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if (not is_expected or (not directory and info.st_nlink != 1)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("配置路径不能为链接、联接或特殊文件")
    if private:
        if os.name == "nt":
            from ._windows_acl import check_private
            check_private(path, directory)
        elif info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("用户配置权限不安全，目录须为 0700，文件须为 0600")
    return True


def check_home(*, create: bool = False) -> bool:
    root = home_path()
    exists = _regular(root, directory=True, private=True)
    if not exists and create:
        if os.name == "nt":
            from ._windows_acl import create_directory
            create_directory(root)
        else:
            root.mkdir(mode=0o700)
        if not _regular(root, directory=True, private=True):
            raise OSError("无法建立用户配置目录")
    return exists


def read_text(path: Path, *, required: bool = False) -> str | None:
    """兼容旧文件的权限，仅对新目录及其文件强制执行私有权限。"""
    private = path.parent == home_path()
    if private:
        check_home()
    else:
        # 从外向内检查，避免先通过旧目录中的联接访问其他位置。
        for parent in reversed(path.parents):
            if parent == Path.home() or parent in Path.home().parents:
                continue
            _regular(parent, directory=True)
    if not _regular(path, private=private):
        if required:
            raise FileNotFoundError("RESEARCHER_ENV 指定的文件不存在")
        return None
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        data = stream.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024 or b"\0" in data:
        raise ValueError("配置文件过大或含有空字符")
    try:
        return data.decode("utf-8-sig")
    except UnicodeError:
        raise ValueError("配置文件须为 UTF-8 文本") from None


def create_private_file(name: str, content: str) -> None:
    """同目录写入，原子发布且不覆盖并发创建的目标。"""
    if name not in {"config.json", ".env"}:
        raise ValueError("无效的用户配置文件名")
    check_home(create=True)
    root = home_path()
    path = root / name
    if _regular(path, private=True):
        raise FileExistsError("配置已存在，请重新预览")
    if os.name == "nt":
        from ._windows_acl import create_temporary_file
        fd, staged = create_temporary_file(root)
    else:
        fd, tmp = tempfile.mkstemp(dir=root, prefix=".new-")
        staged = Path(tmp)
    try:
        try:
            with os.fdopen(fd, "wb", closefd=False) as stream:
                if not _regular(staged, private=True):
                    raise OSError("配置写入失败")
                stream.write(content.encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
        finally:
            os.close(fd)
        if os.name == "nt":
            # Windows 的 rename 在目标已存在时失败。
            os.rename(staged, path)
            staged = None  # 发布后临时文件名可能已被其他进程复用。
        else:
            # POSIX rename 会覆盖已有文件。新建硬链接可原子检查目标不存在。
            os.link(staged, path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
