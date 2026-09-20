from __future__ import annotations

import base64
import urllib.request
from pathlib import Path

from scripts.utils import WIKI_RAW_PAPERS, config


class AttachmentManager:
    """?? PDF ? WebDAV ?????????"""

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or config()
        self.webdav = self.cfg.get("webdav", {})

    def _auth_header(self) -> str | None:
        username = self.webdav.get("username") or self.webdav.get("username_env")
        password = self.webdav.get("password") or self.webdav.get("password_env")
        if not username or not password or username.startswith("${") or password.startswith("${"):
            return None
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        return f"Basic {token}"

    def _base_url(self) -> str:
        return str(self.webdav.get("url") or self.webdav.get("remote_root") or "").rstrip("/")

    def upload(self, file_path: str, remote_path: str | None = None) -> dict:
        path = Path(file_path).expanduser()
        if not path.exists():
            return {"success": False, "error": f"file not found: {file_path}"}
        base_url = self._base_url()
        if not base_url:
            return {"success": False, "error": "missing webdav.url"}
        target = remote_path or path.name
        if not str(target).startswith("/"):
            target = "/" + str(target)
        remote = f"{base_url}{target}"
        data = path.read_bytes()
        headers = {"Content-Type": "application/octet-stream"}
        auth = self._auth_header()
        if auth:
            headers["Authorization"] = auth
        req = urllib.request.Request(remote, data=data, method="PUT", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=180) as response:
                return {
                    "success": 200 <= getattr(response, "status", 200) < 300,
                    "remote_path": remote,
                    "status": getattr(response, "status", 200),
                }
        except Exception as exc:
            return {"success": False, "error": str(exc), "remote_path": remote}

    def download(self, remote_url: str, target_path: str) -> dict:
        dest = Path(target_path).expanduser()
        if not dest.is_absolute():
            dest = WIKI_RAW_PAPERS / dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        headers = {}
        auth = self._auth_header()
        if auth:
            headers["Authorization"] = auth
        req = urllib.request.Request(remote_url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=180) as response:
                dest.write_bytes(response.read())
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True, "downloaded_path": str(dest), "remote_url": remote_url}
