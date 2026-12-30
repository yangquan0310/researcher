"""限定业务请求的传输协议和重定向范围。"""

from __future__ import annotations

import http.client
import re
import urllib.error
import urllib.request
from urllib.parse import unquote, urlsplit, urlunsplit


def https_url(value: str, *, base: bool = False) -> str:
    """拒绝内嵌身份、含控制字符的 URL 和模糊的地址解析。"""
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme == "https" and parsed.hostname and parsed.port != 0
            and parsed.username is None and parsed.password is None and "%" not in parsed.netloc
            and not re.search(r"[\x00-\x20\x7f\\]", value)
            and not (base and (parsed.query or parsed.fragment))
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("需要不含身份信息的有效 HTTPS 地址")
    return value


def public_url(value: str) -> str:
    """下载记录不携带私有参数、令牌或锚点。"""
    parsed = urlsplit(https_url(value))
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


class ServiceConfigurationError(RuntimeError):
    """配置问题不能被上层误判为文献不存在。"""


def zotero_base(base: str, library_type: str, library_id: str, key: str) -> str:
    if not re.fullmatch(r"https://api\.zotero\.org(?::443)?", base, re.I):
        raise ServiceConfigurationError("Zotero 密钥仅限官方 Web API")
    if library_type not in {"users", "groups"} or not re.fullmatch(r"[0-9]+", library_id):
        raise ServiceConfigurationError("Zotero Web API 需要有效的库类型和 ZOTERO_USER_ID")
    if not key or key.startswith("${"):
        raise ServiceConfigurationError("Zotero Web API 需要 ZOTERO_API_KEY")
    return f"{base}/{library_type}/{library_id}"


def zotero_url(base: str, path: str) -> str:
    """拒绝将条目标识符解释为其他 API 路径。"""
    segment = unquote(path.split("?", 1)[0])
    if (not segment.startswith("/") or "//" in segment or "\\" in segment
            or any(part in (".", "..") for part in segment.split("/")) or "#" in path):
        raise ValueError("Zotero API 路径不合法")
    return base + path


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """不向重定向目标发送认证信息或请求内容。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_service(request: urllib.request.Request, *, timeout: int):
    https_url(request.full_url)
    try:
        return urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout)
    except urllib.error.HTTPError:
        # 上层按状态码区分不存在、并发冲突与服务故障。
        raise
    except (OSError, http.client.HTTPException, ValueError):
        raise RuntimeError("HTTPS 请求失败，请检查服务地址或网络连接") from None
