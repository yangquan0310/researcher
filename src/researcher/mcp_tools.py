"""本地 MCP 的只读工具清单、输入约束与共享业务参数映射。"""

from __future__ import annotations

from dataclasses import dataclass
from html import unescape
import re
from unicodedata import normalize
from urllib.parse import unquote

from jsonschema import Draft202012Validator

from researcher.search.wanfang import _COLLECTIONS, _FULLTEXT


# 阻止把命令选项、配置赋值或显式认证字段当作检索词提交给外部服务。
_PRIVATE_QUERY = re.compile(
    r"(?:^|\s)(?:--\w|Bearer\s+(?!tokens?(?:\s|$))\S+|(?:RESEARCHER|WIKI|ZOTERO|WFDATA|SUMMARIZE)_\w+\s*=)"
    r"|https?://[^\s/@:]+:[^\s/@]+@"
    r"|(?<![A-Za-z0-9])(?:[\w-]+[_-])?(?:api[_-]?key|app[_-]?key|password|authorization|secret"
    r"|cookie|session[_-]?id|(?:access|refresh|auth|id|security)?[_-]?token"
    r"|sig(?:nature)?|credential|(?:aws|oss)?access[_-]?key(?:[_-]?id)?|googleaccessid|key-pair-id)"
    r"""["']?\s*[:=]""",
    re.IGNORECASE,
)


def _private_query(keyword: str) -> bool:
    # URL 用户信息中的加号是字面字符，表单中的加号才表示空格。每层分别检查两种解释。
    for _ in range(8):
        if _PRIVATE_QUERY.search(keyword) or ("+" in keyword and _PRIVATE_QUERY.search(keyword.replace("+", " "))):
            return True
        decoded = normalize("NFKC", unescape(unquote(keyword)))
        if decoded == keyword:
            return False
        keyword = decoded
    # 拒绝过深的嵌套编码，避免发送尚未检查的内容。
    return True


@dataclass(frozen=True)
class ToolSpec:
    description: str
    command: tuple[str, ...]
    validator: Draft202012Validator
    external: bool

    def arguments(self, values: dict) -> list[str]:
        """仅展开通过清单校验的字段。值和选项绑定，避免值被识别为额外选项。"""
        if not self.validator.is_valid(values):
            raise ValueError
        if any(isinstance(value, float) for value in values.values()):
            # JSON Schema 接受 1.0 作为整数，命令行解析器只接受整数字面量。
            raise ValueError
        if _private_query(values.get("keyword", "")):
            raise ValueError
        if "year_min" in values and "year_max" in values and values["year_min"] > values["year_max"]:
            raise ValueError
        result = list(self.command)
        for field in self.validator.schema["properties"]:
            if field not in values:
                continue
            value = values[field]
            if field == "item_keys":
                result.extend(f"--item-key={key}" for key in value)
                continue
            if isinstance(value, list):
                value = ",".join(value)
            result.append(f"--{field.replace('_', '-')}={value}")
        return result


def _tool(
    description: str,
    command: tuple[str, ...],
    properties: dict | None = None,
    required: tuple[str, ...] = (),
    *,
    external: bool = False,
    **rules,
) -> ToolSpec:
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": properties or {},
        "required": list(required),
        **rules,
    }
    return ToolSpec(description, command, Draft202012Validator(schema), external)


def _array(items: dict, count: int) -> dict:
    return {"type": "array", "minItems": 1, "maxItems": count, "uniqueItems": True, "items": items}


def _string(pattern: str, length: int, description: str) -> dict:
    return {
        "type": "string", "pattern": pattern, "minLength": 1, "maxLength": length, "description": description,
        # Python 的正则结尾锚点也匹配末尾换行符之前的位置。
        "not": {"pattern": r"[\x00-\x1f\x7f\u0085\u2028\u2029]"},
    }


_KEYWORD = _string(
    r"^(?!\s*(?:--|/|[a-zA-Z]:|\.{1,2}/|[a-zA-Z]+://))(?=.*\S)[^\x00-\x1f\x7f\\]+$",
    512,
    "单行检索词或问题，请勿包含私密信息。",
)
_KEY = _string(r"^[A-Z0-9]{8}$", 8, "Zotero 的 8 位大写字母或数字标识。")
_SOURCE = {"type": "string", "enum": ["semantic_scholar", "arxiv", "wanfang"]}
_YEAR = {"type": "integer", "minimum": 1000, "maximum": 2999}
_LIMIT = {"type": "integer", "minimum": 1, "maximum": 50, "description": "每个来源的结果数上限。"}
_COLLECTION = {"type": "string", "enum": sorted(_COLLECTIONS)}
_FULLTEXT_COLLECTION = {"type": "string", "enum": sorted(_FULLTEXT)}
_ONLY_WANFANG = {"required": ["source"], "properties": {"source": {"const": "wanfang"}}}

TOOLS = {
    "wiki_stats": _tool("在本机统计知识库来源页。", ("manage", "stats")),
    "validate_wiki": _tool("在本机检查知识库目录结构和必需文件。", ("manage", "validate")),
    "lint_wiki": _tool("在本机检查页面 YAML 和链接语法，不写报告。", ("manage", "lint")),
    "get_source": _tool(
        "按来源页 ID 在本机读取元数据和正文预览。",
        ("manage", "get"),
        {"source_id": _string(
            r"^source\.[\w\u3400-\u9fff-]+(?:\.[\w\u3400-\u9fff-]+)*$", 192,
            "来源页 YAML 中的 id，例如 source.example。",
        )},
        ("source_id",),
    ),
    "search_papers": _tool(
        "向指定来源发送关键词和筛选条件，合并并去重题录。source 和 sources 互斥。"
        "未指定时中文先查万方，数理或预印本类英文问题先查 arXiv，结果不足或其他英文问题查 Semantic Scholar。"
        "万方可能计费，collections 和 start 仅用于指定万方单源。",
        ("search",),
        {
            "keyword": _KEYWORD,
            "source": _SOURCE,
            "sources": _array(_SOURCE, 3),
            "year_min": _YEAR,
            "year_max": _YEAR,
            "collections": _array(_COLLECTION, len(_COLLECTIONS)),
            "start": {"type": "integer", "minimum": 0, "maximum": 10000},
            "limit": _LIMIT,
        },
        ("keyword",),
        external=True,
        **{"not": {"required": ["source", "sources"]}},
        dependentSchemas={"collections": _ONLY_WANFANG, "start": _ONLY_WANFANG},
    ),
    "search_wanfang_sentences": _tool(
        "将问题和全文库范围发给万方，可能计费。返回命中句和位置，不自动查询文献详情。",
        ("search", "--source=wanfang", "--vector"),
        {
            "keyword": _KEYWORD,
            "collections": _array(_FULLTEXT_COLLECTION, len(_FULLTEXT)),
            "limit": _LIMIT,
        },
        ("keyword",),
        external=True,
    ),
    "get_wanfang_document": _tool(
        "向万方发送题录库名和文献 ID，查询一篇选定文献的详情，可能计费。",
        ("search", "--source=wanfang"),
        {
            "collection": _COLLECTION,
            "doc_id": _string(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$", 192, "万方 paperId，不含命中句后缀。"),
        },
        ("collection", "doc_id"),
        external=True,
    ),
    "summarize_paper": _tool(
        "按条目标识查询 Zotero，将题录和可用摘要证据发给配置的摘要服务，可能计费。只返回摘要或证据不足的原因。",
        ("manage", "summarize"),
        {"item_key": _KEY},
        ("item_key",),
        external=True,
    ),
    "audit_bindings": _tool(
        "向 Zotero 查询清单或指定条目、集合标识，在本机核查来源页绑定。默认检查全库，不写报告。",
        ("manage", "audit"),
        {"item_keys": _array(_KEY, 20), "collection_key": _KEY},
        external=True,
    ),
    "preview_pull": _tool(
        "向 Zotero 查询指定标识的条目，预览从条目更新来源页的字段和冲突，不写入。",
        ("manage", "pull", "--dry-run"),
        {"item_key": _KEY},
        ("item_key",),
        external=True,
    ),
    "preview_push": _tool(
        "向 Zotero 查询指定标识的条目，在本机预览从来源页更新条目的字段和冲突，不提交。",
        ("manage", "push", "--dry-run"),
        {"item_key": _KEY},
        ("item_key",),
        external=True,
    ),
}
