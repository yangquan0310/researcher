from __future__ import annotations

import base64
import os
import subprocess
import urllib.request
from pathlib import Path

from scripts.utils import WIKI_RAW_PAPERS, WIKI_ROOT, config


class AttachmentManager:
    """通过 HTTPS 或 rclone 私有远端传递 PDF 等附件。"""

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or config()
        self.webdav = self.cfg.get("webdav", {})

    def _auth_header(self) -> str | None:
        username = self._secret("username", "username_env")
        password = self._secret("password", "password_env")
        if not username or not password or username.startswith("${") or password.startswith("${"):
            return None
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        return f"Basic {token}"

    def _secret(self, value_key: str, environment_key: str) -> str:
        value = str(self.webdav.get(value_key) or "")
        environment = str(self.webdav.get(environment_key) or "").strip("${}")
        return value or os.environ.get(environment, "")

    def _backend(self) -> str:
        return str(self.webdav.get("backend") or "https").lower()

    def _rclone_target(self, remote_path: str) -> str:
        remote = str(self.webdav.get("rclone_remote") or "").rstrip("/")
        if remote.startswith("${") and self.webdav.get("provider") == "jianguoyun":
            remote = "jianguoyun:"
        if not remote:
            raise ValueError("missing webdav.rclone_remote")
        separator = "" if remote.endswith(":") else "/"
        return f"{remote}{separator}{remote_path.lstrip('/')}"

    def _rclone(self, *args: str) -> dict:
        command = [str(self.webdav.get("rclone_command") or "rclone"), *args]
        config_path = self.webdav.get("rclone_config")
        if config_path:
            command.extend(["--config", str(config_path)])
        try:
            result = subprocess.run(command, capture_output=True, text=True, check=False)
        except OSError as exc:
            return {"success": False, "error": str(exc), "backend": "rclone"}
        return {"success": result.returncode == 0, "backend": "rclone", "error": result.stderr.strip() or None}

    def _base_url(self) -> str:
        return str(self.webdav.get("url") or self.webdav.get("remote_root") or "").rstrip("/")

    def upload(self, file_path: str, remote_path: str | None = None) -> dict:
        path = Path(file_path).expanduser()
        if not path.exists():
            return {"success": False, "error": f"file not found: {file_path}"}
        target = str(remote_path or path.name)
        if self._backend() == "rclone":
            result = self._rclone("copyto", str(path), self._rclone_target(target))
            return result | {"remote_path": self._rclone_target(target)}
        base_url = self._base_url()
        if not base_url:
            return {"success": False, "error": "missing webdav.url"}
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
            if not dest.parts or dest.parts[0] != "raw":
                return {"success": False, "error": "target_path must be under wiki/raw"}
            dest = WIKI_ROOT / dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        if self._backend() == "rclone":
            result = self._rclone("copyto", self._rclone_target(remote_url), str(dest))
            return result | {"downloaded_path": str(dest), "remote_url": self._rclone_target(remote_url)}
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
