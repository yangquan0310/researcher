"""WebDAV 认证目录、普通文件上传与远程对象传输。"""

from __future__ import annotations

import base64
import posixpath
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from researcher import download
from researcher._settings import DEFAULTS
from researcher.paths import local_input
from researcher.transport import NoRedirect, https_url, open_service


MAX_PROP = 64 * 1024


def upload_path(file_path: str) -> Path:
    path = local_input(file_path)
    if path.stat().st_size > download.MAX_ATTACHMENT:
        raise ValueError("附件超过允许大小")
    return path


class _AuthenticatedDownload:
    """仅为已核准的单一 URL 添加认证头，不处理认证挑战或重定向。"""

    def __init__(self, remote_url: str, authorization: str):
        self.target = remote_url
        self.authorization = authorization
        self.opener = urllib.request.build_opener(NoRedirect())

    def open(self, request: urllib.request.Request, *, timeout: int):
        if request.full_url != self.target or request.get_method() != "GET":
            raise ValueError("WebDAV 下载请求与核准的目标不符")
        request.add_unredirected_header("Authorization", self.authorization)
        return self.opener.open(request, timeout=timeout)


class WebDAV:
    def __init__(self, webdav_cfg: dict):
        self.base_url = str(webdav_cfg.get("url") or "").rstrip("/")
        self.username = webdav_cfg.get("username")
        self.password = webdav_cfg.get("password")
        self.transfer_timeout = DEFAULTS["manage"]["transfer_timeout"]

    def require_credentials(self) -> None:
        if not self.base_url:
            raise RuntimeError("missing webdav.url")
        https_url(self.base_url, base=True)
        for value in (self.username, self.password):
            if not value or not value.strip() or value.strip().startswith("${"):
                raise RuntimeError("WebDAV 需要 RESEARCHER_WEBDAV_USER 和 RESEARCHER_WEBDAV_PASSWORD")

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        self.require_credentials()
        token = base64.b64encode(f"{self.username}:{self.password}".encode("utf-8")).decode("ascii")
        return {**(extra or {}), "Authorization": f"Basic {token}"}

    def auth_opener(self, remote_url: str):
        """仅为匹配目录的这次请求提供认证，不向重定向地址转发。"""
        if not download.within_directory(remote_url, self.base_url):
            return None
        if self.reserved_path(urllib.parse.urlparse(remote_url).path):
            raise ValueError("reserved Zotero WebDAV attachment path")
        return _AuthenticatedDownload(remote_url, self._headers()["Authorization"])

    def reserved_path(self, remote_path: str) -> bool:
        value = str(remote_path or "").strip()
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme and not download.within_directory(value, self.base_url):
            return False
        path = urllib.parse.unquote(parsed.path if parsed.scheme else value)
        base = urllib.parse.unquote(urllib.parse.urlsplit(self.base_url).path)
        path = posixpath.normpath("/" + path.lstrip("/"))
        prefix = posixpath.normpath("/" + base.lstrip("/")).rstrip("/") + "/"
        return download.reserved_attachment_path(path.removeprefix(prefix))

    def _url(self, remote_path: str) -> str:
        base = self.base_url
        if not base:
            raise RuntimeError("missing webdav.url")
        https_url(base, base=True)
        path = remote_path.lstrip("/")
        if (not path or "\\" in path or "?" in path or "#" in path or ":" in path
                or any(part in {"", ".", ".."} for part in path.split("/"))
                or re.search(r"%[0-9a-fA-F]{2}|[\x00-\x1f]", path)):
            raise ValueError("WebDAV 文件路径无效")
        return f"{base}/{urllib.parse.quote(path, safe='/')}"

    def get(self, remote_path: str) -> bytes | None:
        request = urllib.request.Request(self._url(remote_path), headers=self._headers())
        try:
            with open_service(request, timeout=self.transfer_timeout) as response:
                limit = MAX_PROP if remote_path.endswith(".prop") else download.MAX_ATTACHMENT
                return download.bounded_read(response, limit)
        except urllib.error.HTTPError as exc:
            body = exc.read(300).decode("utf-8", errors="replace")
            if exc.code == 404 or (exc.code == 409 and "AncestorsNotFound" in body):
                return None
            raise RuntimeError(f"WebDAV GET failed: HTTP {exc.code}") from None

    def put(self, remote_path: str, content: bytes) -> None:
        if len(content) > download.MAX_ATTACHMENT:
            raise ValueError("附件超过允许大小")
        request = urllib.request.Request(
            self._url(remote_path),
            data=content,
            method="PUT",
            headers=self._headers({"Content-Type": "application/octet-stream"}),
        )
        try:
            with open_service(request, timeout=self.transfer_timeout) as response:
                if not 200 <= getattr(response, "status", 200) < 300:
                    raise RuntimeError(f"WebDAV PUT failed: HTTP {getattr(response, 'status', 200)}")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"WebDAV PUT failed: HTTP {exc.code}") from None

    def mkcol(self, remote_path: str) -> None:
        request = urllib.request.Request(self._url(remote_path), method="MKCOL", headers=self._headers())
        try:
            with open_service(request, timeout=self.transfer_timeout) as response:
                status = getattr(response, "status", 201)
                if not 200 <= status < 300:
                    raise RuntimeError(f"WebDAV MKCOL failed: HTTP {status}")
        except urllib.error.HTTPError as exc:
            if exc.code == 405:
                return
            raise RuntimeError(f"WebDAV MKCOL failed: HTTP {exc.code}") from None

    def ensure_parent(self, remote_path: str) -> None:
        relative_path = remote_path.lstrip("/")
        if ".." in relative_path.split("/"):
            raise ValueError("WebDAV path cannot escape its configured root")
        normalized = posixpath.normpath(relative_path)
        parent = posixpath.dirname(normalized)
        current = ""
        for segment in parent.split("/") if parent else []:
            if segment in {"", ".", ".."}:
                raise ValueError("invalid WebDAV parent path")
            current = f"{current}/{segment}".lstrip("/")
            self.mkcol(current)

    def delete(self, remote_path: str) -> None:
        request = urllib.request.Request(self._url(remote_path), method="DELETE", headers=self._headers())
        try:
            with open_service(request, timeout=self.transfer_timeout):
                return
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise RuntimeError(f"WebDAV DELETE failed: HTTP {exc.code}") from None

    def upload(self, file_path: str, remote_path: str | None = None, *, dry_run: bool = False) -> dict:
        try:
            path = upload_path(file_path)
            target = str(remote_path or path.name)
            if self.reserved_path(target):
                return {"success": False, "error": "reserved Zotero WebDAV attachment path"}
            url = self._url(target)
            if dry_run:
                return {"success": True, "dry_run": True, "remote_path": url}
            with local_input(path).open("rb") as stream:
                content = download.bounded_read(stream, download.MAX_ATTACHMENT)
            self.put(target, content)
            return {"success": True, "remote_path": url}
        except (RuntimeError, ValueError) as exc:
            return {"success": False, "error": str(exc)}
