"""解析笔记属性。写入和校验时另外拒绝重复的 YAML 字段。"""

from __future__ import annotations

import re

import yaml


class DuplicateYamlKeyError(ValueError):
    def __init__(self, key: object, line: int):
        self.key = key
        self.line = line
        super().__init__(f"duplicate YAML key: {key}")


class UniqueKeySafeLoader(yaml.SafeLoader):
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


UniqueKeySafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


def clean(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip().strip('"').strip("'")
    if not text or text.lower() in {"null", "none", "pending", "n/a", "na"}:
        return None
    return text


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
