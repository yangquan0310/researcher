"""核对可提交文件的路径和高风险文本。只报告规则、相对路径和行号。"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
PRIVATE_DIRS = {
    ".git", ".researcher", ".worktree", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".venv", "venv", "node_modules", "raw", "wiki", "reports",
}
PRIVATE_SUFFIXES = {
    ".pyc", ".pyo", ".env", ".pem", ".key", ".p12", ".pfx", ".log", ".kdbx", ".db",
    ".sqlite", ".sqlite3", ".pdf", ".zip", ".whl", ".exe", ".dll",
}
RULES = {
    "本机用户路径": re.compile(r"(?i)(?:\b[A-Z]:[\\/]+Users[\\/]+|/(?:Users|home)/)[\w.-]+[\\/]"),
    "私钥": re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    "密钥格式": re.compile(r"(?:gh[pours]_[A-Za-z0-9_]{28,}|github_pat_[A-Za-z0-9_]{25,}|sk-[A-Za-z0-9_-]{24,}|AKIA[A-Z0-9]{16})"),
    "认证链接": re.compile(r"(?i)https?://[^\s/@:]+:[^\s/@]+@(?!(?:[\w.-]+\.)?example\.(?:test|org|com|net)(?=[:/?#]|$))"),
    "硬编码凭据": re.compile(
        r"""(?i)(?:api[_-]?key|app[_-]?key|password|authorization|access[_-]?token|client[_-]?secret)["']?\s*[:=]\s*["'](?:Bearer )?[A-Za-z0-9+_/.=-]{20,}["']"""
    ),
}


_WIKI_MODULE = re.compile(r"src/researcher/wiki/[A-Za-z_][A-Za-z_0-9]*\.py")
_WIKI_GUIDE = "src/researcher/wiki/wiki-guide.md"


def wiki_sources(manifest: dict) -> frozenset[str]:
    """仅放行登记在正确类别下的直属模块和唯一指南。"""
    modules, data = manifest["python"], manifest["data"]
    if not isinstance(modules, list) or not isinstance(data, dict):
        raise ValueError("发布清单格式无效")
    names = {name for name in modules if _WIKI_MODULE.fullmatch(name)}
    if data.get(_WIKI_GUIDE) == _WIKI_GUIDE.removeprefix("src/"):
        names.add(_WIKI_GUIDE)
    return frozenset(names)


def check_bytes(name: str, data: bytes, *, wiki_files: frozenset[str] = frozenset()) -> list[str]:
    path = PurePosixPath(name)
    source = name if name.startswith("src/") else "src/" + name
    allowed = name in wiki_files and (source == _WIKI_GUIDE or _WIKI_MODULE.fullmatch(source) is not None)
    if (not name or "\\" in name or ":" in name or path.is_absolute() or ".." in path.parts
            or path.as_posix() != name or (not allowed and any(p.lower() in PRIVATE_DIRS for p in path.parts))
            or path.name.lower().startswith(".env") or path.suffix.lower() in PRIVATE_SUFFIXES
            or path.name.lower().endswith((".credentials.json", ".local"))
            or name.lower() == ".codex/config.toml"):
        return [f"{name}：受限或异常路径"]
    if path.suffix.lower() in {".png", ".jpg", ".webp"}:
        if len(data) > 5 * 1024 * 1024:
            return [f"{name}：资源过大"]
        signatures = {
            ".png": data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"IEND\xaeB`\x82"),
            ".jpg": data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"),
            ".webp": data.startswith(b"RIFF") and data[8:12] == b"WEBP" and
                     int.from_bytes(data[4:8], "little") + 8 == len(data),
        }
        if not signatures[path.suffix.lower()]:
            return [f"{name}：图片与扩展名不符"]
        if any(rule.search(data.decode("latin-1")) for rule in RULES.values()):
            return [f"{name}：图片包含可疑文本"]
        return []
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [f"{name}：未登记的二进制文件"]
    if "\x00" in text:
        return [f"{name}：文件含空字节"]
    return [
        f"{name} 第 {index} 行：{label}"
        for index, line in enumerate(text.splitlines(), 1)
        for label, pattern in RULES.items() if pattern.search(line)
    ]


def index_files() -> tuple[dict[str, bytes], list[str]]:
    # 从索引取内容，未暂存的本机文件及忽略项不参与检查。
    entries = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=ROOT).split(b"\0")
    files = []
    errors = []
    for entry in filter(None, entries):
        head, raw = entry.split(b"\t", 1)
        mode, oid, stage = head.split()
        name = raw.decode("utf-8")
        if mode not in (b"100644", b"100755") or stage != b"0" or name.startswith(("dist/", "build/")):
            errors.append(f"{name}：禁止提交链接、冲突或生成物")
            continue
        files.append((oid, name))
    data = subprocess.check_output(["git", "cat-file", "--batch"], cwd=ROOT, input=b"".join(
        oid + b"\n" for oid, _ in files
    ))
    contents = {}
    for oid, name in files:
        head, _, data = data.partition(b"\n")
        fields = head.split()
        if len(fields) != 3 or fields[:2] != [oid, b"blob"]:
            raise RuntimeError("读取 Git 文件失败")
        size = int(fields[2])
        contents[name] = data[:size]
        data = data[size + 1:]
    # 只信任本次检查的索引，不能从工作树读取未暂存的例外。
    try:
        wiki_files = wiki_sources(json.loads(contents["tools/release-files.json"]))
    except (KeyError, TypeError, ValueError):
        errors.append("tools/release-files.json：发布清单缺失或无效")
        wiki_files = frozenset()
    for name, content in contents.items():
        errors.extend(check_bytes(name, content, wiki_files=wiki_files))
    return contents, errors


def check_index() -> list[str]:
    return index_files()[1]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    problems = check_index()
    if problems:
        print("\n".join(problems), file=sys.stderr)
        sys.exit(1)
    print("Git 索引的公开文件检查通过")
