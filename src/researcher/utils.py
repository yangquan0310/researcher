"""跨模块共享工具

- config()               加载模块配置和私有环境变量
- frontmatter(content)   拆 (metadata, body)
- field(content, key)    提取单字段
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from ._settings import DEFAULTS
from .configuration import config, load_local_env


def wiki_root(cfg: dict) -> Path:
    """完整配置已合并私有设置，直接调用模块时仍支持传入管理子配置。"""
    value = cfg.get("manage", cfg).get("wiki_root")
    if not value or str(value).startswith("${"):
        value = os.environ.get("WIKI_ROOT", DEFAULTS["manage"]["wiki_root"])
    return Path(value).expanduser().absolute()


# ─── frontmatter ─────────────────────────────────────

_FRONT_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)", re.DOTALL)


def frontmatter(content: str) -> tuple[dict, str]:
    """解析 wiki 文件的 YAML frontmatter。

    Args:
        content: 文件全文（含 --- 包裹的 frontmatter + body）

    Returns:
        (metadata dict, body markdown 字符串)

    Note:
        - 使用安全 YAML 解析，支持嵌套列表与对象
        - YAML 格式错误时返回空元数据，避免把不完整字段当作可信信息
        - 没有 frontmatter 时返回 ({}, content)
    """
    m = _FRONT_RE.match(content)
    if not m:
        return {}, content
    import yaml

    yaml_text = m.group(1)
    body = m.group(2)
    try:
        metadata = yaml.safe_load(yaml_text) or {}
    except yaml.YAMLError:
        metadata = {}
    return metadata if isinstance(metadata, dict) else {}, body


def field(content: str, key: str) -> str | None:
    """便捷函数：从 frontmatter 提取单字段。

    Args:
        content: 文件全文
        key: 字段名（如 "id" / "zotero_item_key"）

    Returns:
        字段值（字符串），未找到返回 None
    """
    metadata, _ = frontmatter(content)
    return metadata.get(key)
