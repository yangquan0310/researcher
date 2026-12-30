"""在 CLI 与 MCP 共用的返回边界清理密钥、认证头和错误详情。"""

from __future__ import annotations

import re
from urllib.parse import quote, quote_plus, unquote

_HIDDEN = "[已隐藏]"
_PRIVATE = (
    r"(?:authorization|proxy-authorization|cookie|set-cookie|(?:x[-_])?(?:api|app)[-_]?key|"
    r"(?:access|refresh|auth|id|security)[-_]?token|token|password|secret|client[-_]?secret|"
    r"credential|session[-_]?id|(?:aws|oss)?access[-_]?key(?:[-_]?id)?|googleaccessid|key-pair-id|"
    r"(?:x-amz-)?signature|sig|zotero-api-key|username|library_id)"
)
_FIELD = re.compile(rf"(?:[\w-]+[_-])?{_PRIVATE}", re.I)
_HEADER = re.compile(
    rf"""(?i)(?<![\w-])(?:[\w-]+[_-])?{_PRIVATE}["']?\s*[:=]\s*"""
    r"""(?:"[^"]*"|'[^']*'|[^\r\n,;}&]+)"""
)
_BLOCK_FIELD = re.compile(
    rf"""(?im)^(?P<label>(?P<indent>[ \t]*)(?:-[ \t]+)?["']?(?:[\w-]+[_-])?{_PRIVATE}["']?[ \t]*:)"""
    r"""[ \t]*[|>][^\r\n]*(?:\r?\n(?:(?P=indent)[ \t]+[^\r\n]*|(?=\r?$)))*"""
)
_AUTH = re.compile(r"(?i)\b(?:basic|bearer)\s+\S+")
_LINK = re.compile(r"(?i)https?://[^\s'\"<>]+")
_LOCAL = re.compile(r"""(?:[A-Za-z]:[\\/]|\\\\|(?<![\w:/])/(?!/))[^'"\r\n,;]+""")
_MAIL = re.compile(r"\b[^\s@]+@[^\s@]+\.[^\s@]+\b")


_BEARER = re.compile(r"(?i)\bbearer\s+(?!tokens?(?:\s|$))\S+")
_USER_INFO = re.compile(r"(?i)^https?://[^/\s?#]*@")


def redact_note_blocks(text: str) -> str:
    """在提取命中行之前隐藏 YAML 凭据字段的整个缩进块。"""
    return _BLOCK_FIELD.sub(r"\g<label> '" + _HIDDEN + "'", text)


def _safe_link(match: re.Match) -> str:
    """保持普通来源链接原样，移除含认证字段、用户信息或签名的地址。"""
    original = link = match.group()
    for _ in range(8):
        if _USER_INFO.search(link) or _HEADER.search(link):
            return _HIDDEN
        decoded = unquote(link)
        if decoded == link:
            return original
        link = decoded
    return _HIDDEN


def _private_values(cfg: dict) -> list[str]:
    search, manage = cfg.get("search", {}), cfg.get("manage", {})
    dav, zotero = manage.get("webdav", {}), manage.get("zotero", {})
    raw = (
        search.get("wanfang", {}).get("app_key"), search.get("semantic_scholar", {}).get("api_key"),
        cfg.get("summarize", {}).get("api_key"), zotero.get("api_key"), zotero.get("library_id"),
        dav.get("username"), dav.get("password"), dav.get("url"),
    )
    encoded = {
        item for value in raw if value
        for item in (str(value), quote(str(value), safe=""), quote_plus(str(value)))
    }
    return sorted(encoded, key=len, reverse=True)


def redact(result: dict, cfg: dict | None = None) -> dict:
    values = _private_values(cfg or {})

    def clean(value, error=False):
        if isinstance(value, dict):
            return {
                key: _HIDDEN if _FIELD.fullmatch(str(key)) else clean(
                    item, error or key in {"error", "errors", "message", "warnings", "detail"},
                )
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [clean(item, error) for item in value]
        if not isinstance(value, str):
            return value
        for secret in values:
            if len(secret) > 4 or error or value == secret:
                value = value.replace(secret, _HIDDEN)
        value = _LINK.sub(_safe_link, value)
        value = _HEADER.sub(_HIDDEN, _BEARER.sub(_HIDDEN, value))
        if error:
            value = _LINK.sub(_HIDDEN, _AUTH.sub(_HIDDEN, value))
            value = _LOCAL.sub(_HIDDEN, _MAIL.sub(_HIDDEN, value))
        return value

    return clean(result)
