"""个人库附件包的校验、受控写入和失败恢复。"""

from __future__ import annotations

import hashlib
import io
import re
import stat
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from researcher import download
from researcher.extensions.webdav import MAX_PROP, WebDAV, upload_path
from researcher.extensions.zotero.client import ZoteroClient
from researcher.extensions.zotero.items import item_version
from researcher.paths import local_input


class ZoteroAttachments:
    def __init__(self, root: Path, client: ZoteroClient, webdav: WebDAV):
        self.root = root
        self.client = client
        self.webdav = webdav

    def _zotero_attachment(self, attachment_key: str) -> dict:
        key = str(attachment_key or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{8}", key):
            raise ValueError("Zotero 附件 key 必须为 8 位字母或数字")
        if self.client.zotero_library_type != "users":
            raise RuntimeError("Zotero WebDAV attachments support personal libraries only")
        self.webdav.require_credentials()
        item = self.client.request("GET", f"/items/{key}", timeout=self.client.attachment_timeout)
        data = item.get("data", item) if isinstance(item, dict) else {}
        keys = [obj["key"] for obj in (item, data) if isinstance(obj, dict) and "key" in obj]
        if not isinstance(data, dict) or not keys or any(value != key for value in keys):
            raise RuntimeError("Zotero 返回的附件标识不符")
        if data.get("itemType") != "attachment" or item.get("deleted") or data.get("deleted"):
            raise RuntimeError(f"not a Zotero attachment: {key}")
        if data.get("linkMode") not in {"imported_file", "imported_url"}:
            raise RuntimeError(f"attachment is not a stored file: {key}")
        return {"key": key, "version": item_version(item), "data": data}

    def _zotero_update_attachment(self, attachment: dict, filename: str, md5: str, mtime: int) -> None:
        data = dict(attachment["data"])
        data.update({"filename": filename, "md5": md5, "mtime": str(mtime)})
        self.client.request(
            "PUT", f"/items/{attachment['key']}", data,
            version=attachment["version"], timeout=self.client.attachment_timeout,
        )

    def _attachment_paths(self, attachment_key: str) -> tuple[str, str]:
        base = attachment_key.upper()
        return f"{base}.zip", f"{base}.prop"

    @staticmethod
    def _prop(mtime: int, md5: str) -> bytes:
        return f'<?xml version="1.0" encoding="UTF-8"?><properties version="1"><mtime>{mtime}</mtime><hash>{md5}</hash></properties>'.encode("utf-8")

    @staticmethod
    def _archive(filename: str, content: bytes) -> bytes:
        safe_name = Path(filename).name
        if not ZoteroAttachments._valid_attachment_filename(filename) or len(content) > download.MAX_ATTACHMENT:
            raise ValueError("invalid Zotero attachment filename")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(safe_name, content)
        return buffer.getvalue()

    @staticmethod
    def _valid_attachment_filename(filename: str) -> bool:
        return bool(
            filename
            and Path(filename).name == filename
            and "/" not in filename
            and "\\" not in filename
            and ":" not in filename
            and not filename.endswith((".", " "))
            and not any(ord(c) < 32 for c in filename)
            and not Path(filename).is_reserved()
            and filename not in {".", ".."}
        )

    @staticmethod
    def _unpack(archive_content: bytes, prop_content: bytes, expected_filename: str | None, expected_md5: str | None) -> tuple[str, bytes]:
        try:
            if len(archive_content) > download.MAX_ATTACHMENT or len(prop_content) > MAX_PROP:
                raise ValueError("attachment too large")
            if b"<!DOCTYPE" in prop_content.upper() or b"<!ENTITY" in prop_content.upper():
                raise ValueError("unexpected XML declarations")
            root = ET.fromstring(prop_content)
            prop_hash = (root.findtext("hash") or "").strip().lower()
            if not re.fullmatch(r"[0-9a-f]{32}", prop_hash):
                raise ValueError("missing or invalid WebDAV attachment hash")
            with zipfile.ZipFile(io.BytesIO(archive_content)) as archive:
                entries = archive.infolist()
                if len(entries) != 1:
                    raise ValueError("invalid archive layout")
                info = entries[0]
                filename = info.filename
                if (not ZoteroAttachments._valid_attachment_filename(filename)
                        or info.orig_filename != filename or info.is_dir() or info.flag_bits & 1
                        or stat.S_IFMT(info.external_attr >> 16) not in {0, stat.S_IFREG}
                        or info.file_size > download.MAX_ATTACHMENT):
                    raise ValueError("invalid archive member")
                with archive.open(info) as member:
                    content = member.read(download.MAX_ATTACHMENT + 1)
                if len(content) > download.MAX_ATTACHMENT or len(content) != info.file_size:
                    raise ValueError("attachment size mismatch")
        except (ET.ParseError, zipfile.BadZipFile, RuntimeError, ValueError, OSError, LookupError):
            raise ValueError("invalid Zotero WebDAV attachment package") from None
        digest = hashlib.md5(content).hexdigest()
        if digest != prop_hash or (expected_md5 and digest != expected_md5.lower()):
            raise ValueError("Zotero WebDAV attachment checksum mismatch")
        if expected_filename and filename != expected_filename:
            raise ValueError("Zotero WebDAV attachment filename mismatch")
        return filename, content

    def _restore(self, paths: tuple[str, str], previous: tuple[bytes | None, bytes | None]) -> bool:
        restored = True
        for remote_path, content in zip(paths, previous):
            try:
                if content is None:
                    self.webdav.delete(remote_path)
                else:
                    self.webdav.put(remote_path, content)
            except Exception:
                # 其中一个对象无法恢复时，仍尝试还原另一个。
                restored = False
        # 两次恢复操作都结束后，逐个核对原始字节或原本缺失的状态。
        for remote_path, content in zip(paths, previous):
            try:
                if self.webdav.get(remote_path) != content:
                    restored = False
            except Exception:
                restored = False
        return restored

    def upload(
        self,
        file_path: str,
        attachment_key: str,
        *,
        yes: bool = False,
        dry_run: bool = False,
        attachment_filename: str | None = None,
    ) -> dict:
        try:
            path = upload_path(file_path)
        except ValueError as exc:
            return {"success": False, "error": str(exc)}
        if attachment_filename:
            attachment_filename = str(attachment_filename).strip()
            if not self._valid_attachment_filename(attachment_filename):
                return {"success": False, "error": "invalid Zotero attachment filename"}
        if not yes:
            return {"success": False, "error": "attachment upload requires --yes", "dry_run": dry_run}
        try:
            attachment = self._zotero_attachment(attachment_key)
            if not attachment.get("version"):
                raise RuntimeError("Zotero 附件缺少版本号")
            with local_input(path).open("rb") as stream:
                original = download.bounded_read(stream, download.MAX_ATTACHMENT)
            filename = str(attachment_filename or attachment["data"].get("filename") or path.name).strip()
            if not self._valid_attachment_filename(filename):
                raise ValueError("invalid Zotero attachment filename")
            mtime = int(path.stat().st_mtime * 1000)
            digest = hashlib.md5(original).hexdigest()
            archive = self._archive(filename, original)
            if len(archive) > download.MAX_ATTACHMENT:
                raise ValueError("附件压缩包超过允许大小")
            prop = self._prop(mtime, digest)
            paths = self._attachment_paths(attachment["key"])
            previous = (self.webdav.get(paths[0]), self.webdav.get(paths[1]))
            if dry_run:
                return {
                    "success": True, "dry_run": True, "attachment_key": attachment["key"],
                    "filename": filename, "remote_paths": list(paths),
                }
            self.webdav.ensure_parent(paths[0])
        except Exception as exc:
            return {"success": False, "error": str(exc), "attachment_key": str(attachment_key).upper()}

        try:
            self.webdav.put(paths[0], archive)
            self.webdav.put(paths[1], prop)
            remote_archive, remote_prop = self.webdav.get(paths[0]), self.webdav.get(paths[1])
            if remote_archive is None or remote_prop is None:
                raise RuntimeError("WebDAV attachment verification read failed")
            self._unpack(remote_archive, remote_prop, filename, digest)
            self._zotero_update_attachment(attachment, filename, digest, mtime)
        except Exception as exc:
            return {
                "success": False, "error": str(exc), "attachment_key": str(attachment_key).upper(),
                "recovered": self._restore(paths, previous),
            }
        return {
            "success": True, "attachment_key": attachment["key"], "filename": filename,
            "remote_paths": list(paths), "md5": digest, "mtime": mtime,
        }

    def download(self, attachment_key: str, target_path: str, *, expected_title: str | None = None) -> dict:
        dest = download.destination(self.root, target_path)
        if dest is None:
            return {"success": False, "error": "target_path must be under wiki/raw"}
        try:
            attachment = self._zotero_attachment(attachment_key)
            zip_path, prop_path = self._attachment_paths(attachment["key"])
            archive, prop = self.webdav.get(zip_path), self.webdav.get(prop_path)
            if archive is None or prop is None:
                return {
                    "success": False,
                    "error": "Zotero WebDAV attachment package missing",
                    "attachment_key": attachment["key"],
                    "hint": "该命令仅读取 Zotero WebDAV，不访问 Zotero Desktop 或本机 storage。请检查 WebDAV 附件包同步；此错误不代表 Zotero 条目或本机附件不存在。",
                }
            data = attachment["data"]
            filename, content = self._unpack(archive, prop, data.get("filename"), data.get("md5"))
            invalid = download.save_download(
                self.root, dest, content, filename=filename, content_type=data.get("contentType"),
                expected_title=expected_title,
            )
            if invalid:
                return invalid
            return {
                "success": True, "attachment_key": attachment["key"], "filename": filename,
                "downloaded_path": str(dest), "remote_paths": [zip_path, prop_path],
            }
        except Exception as exc:
            return {"success": False, "error": str(exc), "attachment_key": str(attachment_key).upper()}
