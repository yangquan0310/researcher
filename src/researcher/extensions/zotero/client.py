"""Zotero Web API 的目标校验、认证、版本条件和分页请求。"""

from __future__ import annotations

from collections.abc import Iterator
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import unquote

from researcher._settings import DEFAULTS
from researcher.transport import ServiceConfigurationError, open_service


class ZoteroNotFoundError(RuntimeError):
    """Zotero GET 确实收到 HTTP 404，供写入前检查区分空响应。"""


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


class ZoteroClient:
    def __init__(self, zotero_cfg: dict):
        zotero_cfg = DEFAULTS["manage"]["zotero"] | zotero_cfg
        self.zotero_web_api_url = zotero_cfg["web_api_url"].rstrip("/")
        self.zotero_library_type = zotero_cfg["library_type"].strip("/")
        self.zotero_library_id = str(zotero_cfg.get("library_id") or "").strip()
        self.zotero_api_key = str(zotero_cfg.get("api_key") or "").strip()
        self.attachment_timeout = zotero_cfg["attachment_timeout"]
        self.pull_excluded_parent_titles = zotero_cfg["pull_excluded_parent_titles"]

    def zotero_web_base(self) -> str:
        return zotero_base(
            self.zotero_web_api_url, self.zotero_library_type,
            self.zotero_library_id, self.zotero_api_key,
        )

    def zotero_web_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Zotero-API-Version": "3",
            "Zotero-API-Key": self.zotero_api_key,
            "Content-Type": "application/json",
        }
        if extra:
            headers.update(extra)
        return headers

    def request(
        self, method: str, path: str, payload=None, *,
        version=None, root: bool = False, raw: bool = False, timeout: int | None = None,
    ):
        library = self.zotero_web_base()
        url = zotero_url(self.zotero_web_api_url if root else library, path)
        extra = {"If-Unmodified-Since-Version": str(version)} if version else {}
        req = urllib.request.Request(
            url, method=method, headers=self.zotero_web_headers(extra),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None,
        )
        try:
            if timeout is None:
                timeout = DEFAULTS["manage"]["zotero"]["timeout"]
            with open_service(req, timeout=timeout) as response:
                if method == "DELETE":
                    return {"status": response.status}
                text = response.read().decode("utf-8")
                if raw:
                    return text
                return json.loads(text) if text.strip() or method == "GET" else {}
        except urllib.error.HTTPError as exc:
            error = ZoteroNotFoundError if method == "GET" and exc.code == 404 else RuntimeError
            raise error(f"Zotero Web API {method} failed: HTTP {exc.code}: request rejected") from None
        except (OSError, ValueError):
            raise RuntimeError(f"Zotero Web API {method} failed: invalid response") from None

    def zotero_web_get(self, path: str):
        return self.request("GET", path)

    def zotero_web_get_root(self, path: str):
        """读取 Zotero API 根级 schema 端点。"""
        return self.request("GET", path, root=True)

    def zotero_web_post(self, path: str, payload: object) -> dict:
        return self.request("POST", path, payload)

    def zotero_web_put(self, path: str, payload: object, version: object | None = None) -> dict:
        return self.request("PUT", path, payload, version=version)

    def zotero_web_patch(self, path: str, payload: object, version: object | None = None) -> dict:
        return self.request("PATCH", path, payload, version=version)

    def zotero_web_delete(self, path: str, version: object) -> dict:
        """按 Zotero item version 条件删除单个条目；调用方负责回读验证。"""
        if not version:
            raise RuntimeError("Zotero item 缺少版本号，禁止删除")
        return self.request("DELETE", path, version=version)

    def zotero_web_raw(self, path: str) -> str:
        return self.request("GET", path, raw=True)

    def inventory_pages(self, base_path: str) -> Iterator[tuple[list[dict], int]]:
        """按未筛选的返回条数递增偏移，保留服务端报告的总数。"""
        try:
            start, total = 0, None
            while total is None or start < total:
                query = urllib.parse.urlencode({"limit": 100, "start": start})
                request = urllib.request.Request(
                    zotero_url(self.zotero_web_base(), base_path + "?" + query),
                    headers=self.zotero_web_headers(),
                )
                with open_service(request, timeout=DEFAULTS["manage"]["zotero"]["timeout"]) as response:
                    payload = json.loads(response.read().decode("utf-8", errors="replace"))
                    header_total = response.headers.get("Total-Results")
                if not isinstance(payload, list):
                    raise RuntimeError("Zotero inventory response is not a list")
                start += len(payload)
                total = int(header_total) if header_total and header_total.isdigit() else None
                yield payload, total or start
                if not payload or (total is None and len(payload) < 100):
                    break
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Zotero inventory blocked: HTTP {exc.code}") from None
        except (OSError, ValueError, TypeError, AttributeError):
            raise RuntimeError("Zotero inventory blocked: invalid response") from None
