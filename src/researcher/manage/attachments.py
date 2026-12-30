from __future__ import annotations

import base64
import hashlib
import http.client
import io
import json
import os
import posixpath
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from researcher.utils import WIKI_ROOT, config


def _https_origin(url: str) -> tuple[str, str, int] | None:
    try:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
            return None
        return ("https", parsed.hostname.lower(), parsed.port or 443)
    except ValueError:
        return None


class _OriginScopedRefererRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and _https_origin(req.full_url) != _https_origin(newurl):
            redirected.remove_header("Referer")
        return redirected


class AttachmentManager:
    """通过坚果云 WebDAV 传递普通文件和 Zotero 存储型附件。"""

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or config()
        manage_cfg = self.cfg.get("manage", self.cfg)
        self.webdav = manage_cfg.get("webdav", {})
        self.zotero = manage_cfg.get("zotero", {})
        self.wiki_root = Path(manage_cfg.get("wiki_root") or WIKI_ROOT).expanduser()

    def _secret(self, value_key: str, environment_key: str) -> str:
        value = str(self.webdav.get(value_key) or "")
        environment = str(self.webdav.get(environment_key) or "").strip("${}")
        return value or os.environ.get(environment, "")

    def _auth_header(self) -> str | None:
        username = self._secret("username", "username_env")
        password = self._secret("password", "password_env")
        if not username or not password or username.startswith("${") or password.startswith("${"):
            return None
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        return f"Basic {token}"

    def _webdav_base(self) -> str:
        return str(self.webdav.get("url") or self.webdav.get("remote_root") or "").rstrip("/")

    def _webdav_url(self, remote_path: str) -> str:
        base = self._webdav_base()
        if not base:
            raise RuntimeError("missing webdav.url")
        return f"{base}/{urllib.parse.quote(remote_path.lstrip('/'), safe='/')}"

    def _webdav_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = dict(extra or {})
        auth = self._auth_header()
        if auth:
            headers["Authorization"] = auth
        return headers

    def _remote_url_auth_opener(self, remote_url: str, scope_referer: bool = False):
        base = urllib.parse.urlsplit(self._webdav_base())
        target = urllib.parse.urlsplit(remote_url)
        if base.scheme.lower() != "https" or target.scheme.lower() != "https":
            return None
        if base.username or base.password or target.username or target.password:
            return None
        try:
            base_origin = (base.scheme.lower(), (base.hostname or "").lower(), base.port or 443)
            target_origin = (target.scheme.lower(), (target.hostname or "").lower(), target.port or 443)
        except ValueError:
            return None
        if not base_origin[1] or target_origin != base_origin:
            return None

        base_path = posixpath.normpath(urllib.parse.unquote(base.path or "/"))
        target_path = posixpath.normpath(urllib.parse.unquote(target.path or "/"))
        if base_path != "/" and target_path != base_path and not target_path.startswith(base_path.rstrip("/") + "/"):
            return None

        username = self._secret("username", "username_env")
        password = self._secret("password", "password_env")
        if not username or not password or username.startswith("${") or password.startswith("${"):
            return None

        auth_scope = urllib.parse.urlunsplit((base.scheme, base.netloc, base_path, "", ""))
        password_manager = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        password_manager.add_password(None, [auth_scope, auth_scope.rstrip("/") + "/"], username, password)
        handlers = [urllib.request.HTTPBasicAuthHandler(password_manager)]
        if scope_referer:
            handlers.append(_OriginScopedRefererRedirectHandler())
        return urllib.request.build_opener(*handlers)

    @staticmethod
    def _validated_referer(remote_url: str, referer: str | None) -> tuple[str | None, str | None]:
        if referer is None:
            return None, None
        if not isinstance(referer, str) or not referer or referer.strip() != referer:
            return None, "referer must be a non-empty absolute HTTPS URL"
        if any(ord(char) < 0x20 or ord(char) == 0x7F for char in referer):
            return None, "referer must not contain control characters"
        if _https_origin(remote_url) is None or _https_origin(referer) is None:
            return None, "referer and remote_url must be HTTPS URLs without user information"
        if _https_origin(remote_url) != _https_origin(referer):
            return None, "referer must have the same HTTPS origin as remote_url"
        parsed = urllib.parse.urlsplit(referer)
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, "")), None

    def _webdav_get(self, remote_path: str) -> bytes | None:
        request = urllib.request.Request(self._webdav_url(remote_path), headers=self._webdav_headers())
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:300]
            if exc.code == 404 or (exc.code == 409 and "AncestorsNotFound" in body):
                return None
            raise RuntimeError(f"WebDAV GET failed: HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"WebDAV GET failed: {exc.reason}") from exc

    def _webdav_put(self, remote_path: str, content: bytes) -> None:
        request = urllib.request.Request(
            self._webdav_url(remote_path),
            data=content,
            method="PUT",
            headers=self._webdav_headers({"Content-Type": "application/octet-stream"}),
        )
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                if not 200 <= getattr(response, "status", 200) < 300:
                    raise RuntimeError(f"WebDAV PUT failed: HTTP {getattr(response, 'status', 200)}")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"WebDAV PUT failed: HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"WebDAV PUT failed: {exc.reason}") from exc

    def _webdav_mkcol(self, remote_path: str) -> None:
        request = urllib.request.Request(self._webdav_url(remote_path), method="MKCOL", headers=self._webdav_headers())
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                status = getattr(response, "status", 201)
                if not 200 <= status < 300:
                    raise RuntimeError(f"WebDAV MKCOL failed: HTTP {status}")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:300]
            if exc.code == 405:
                return
            raise RuntimeError(f"WebDAV MKCOL failed: HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"WebDAV MKCOL failed: {exc.reason}") from exc

    def _webdav_ensure_parent(self, remote_path: str) -> None:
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
            self._webdav_mkcol(current)

    def _webdav_delete(self, remote_path: str) -> None:
        request = urllib.request.Request(self._webdav_url(remote_path), method="DELETE", headers=self._webdav_headers())
        try:
            with urllib.request.urlopen(request, timeout=180):
                return
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise RuntimeError(f"WebDAV DELETE failed: HTTP {exc.code}") from exc

    def _zotero_base(self) -> str:
        library_id = str(self.zotero.get("library_id") or self.zotero.get("library_id_env") or "").strip()
        api_key = str(self.zotero.get("api_key") or self.zotero.get("api_key_env") or "").strip()
        if not library_id or library_id.startswith("${"):
            raise RuntimeError("Zotero Web API requires zotero.library_id or zotero.library_id_env")
        if not api_key or api_key.startswith("${"):
            raise RuntimeError("Zotero Web API requires zotero.api_key or zotero.api_key_env")
        if self.zotero.get("library_type", "users").strip("/") != "users":
            raise RuntimeError("Zotero WebDAV attachments support personal libraries only")
        base = str(self.zotero.get("web_api_url") or "https://api.zotero.org").rstrip("/")
        return f"{base}/users/{library_id}"

    def _zotero_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        api_key = str(self.zotero.get("api_key") or self.zotero.get("api_key_env") or "").strip()
        headers = {"Zotero-API-Version": "3", "Zotero-API-Key": api_key, "Content-Type": "application/json"}
        if extra:
            headers.update(extra)
        return headers

    def _zotero_attachment(self, attachment_key: str) -> dict:
        key = str(attachment_key or "").strip().upper()
        request = urllib.request.Request(f"{self._zotero_base()}/items/{urllib.parse.quote(key)}", headers=self._zotero_headers())
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                item = json.loads(response.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"Zotero Web API attachment lookup failed: HTTP {exc.code}: {body}") from exc
        data = item.get("data", item) if isinstance(item, dict) else {}
        if data.get("itemType") != "attachment":
            raise RuntimeError(f"not a Zotero attachment: {key}")
        if data.get("linkMode") not in {"imported_file", "imported_url"}:
            raise RuntimeError(f"attachment is not a stored file: {key}")
        return {"key": key, "version": item.get("version") or data.get("version"), "data": data}

    def _zotero_update_attachment(self, attachment: dict, filename: str, md5: str, mtime: int) -> None:
        data = dict(attachment["data"])
        data.update({"filename": filename, "md5": md5, "mtime": str(mtime)})
        headers = self._zotero_headers({"If-Unmodified-Since-Version": str(attachment["version"])})
        request = urllib.request.Request(
            f"{self._zotero_base()}/items/{urllib.parse.quote(attachment['key'])}",
            data=json.dumps(data, ensure_ascii=False).encode("utf-8"),
            method="PUT",
            headers=headers,
        )
        try:
            with urllib.request.urlopen(request, timeout=30):
                return
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"Zotero Web API attachment update failed: HTTP {exc.code}: {body}") from exc

    def _attachment_paths(self, attachment_key: str) -> tuple[str, str]:
        base = attachment_key.upper()
        return f"{base}.zip", f"{base}.prop"

    @staticmethod
    def _prop(mtime: int, md5: str) -> bytes:
        return f'<?xml version="1.0" encoding="UTF-8"?><properties version="1"><mtime>{mtime}</mtime><hash>{md5}</hash></properties>'.encode("utf-8")

    @staticmethod
    def _archive(filename: str, content: bytes) -> bytes:
        safe_name = Path(filename).name
        if safe_name != filename or not safe_name:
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
            and filename not in {".", ".."}
        )

    @staticmethod
    def _unpack(archive_content: bytes, prop_content: bytes, expected_filename: str | None, expected_md5: str | None) -> tuple[str, bytes]:
        try:
            root = ET.fromstring(prop_content)
            prop_hash = (root.findtext("hash") or "").strip().lower()
            if not re.fullmatch(r"[0-9a-f]{32}", prop_hash):
                raise ValueError("missing or invalid WebDAV attachment hash")
            with zipfile.ZipFile(io.BytesIO(archive_content)) as archive:
                names = archive.namelist()
                if len(names) != 1 or Path(names[0]).name != names[0]:
                    raise ValueError("invalid Zotero WebDAV archive layout")
                filename = names[0]
                content = archive.read(filename)
        except (ET.ParseError, zipfile.BadZipFile, ValueError) as exc:
            raise ValueError(f"invalid Zotero WebDAV attachment package: {exc}") from exc
        digest = hashlib.md5(content).hexdigest()
        if digest != prop_hash or (expected_md5 and digest != expected_md5.lower()):
            raise ValueError("Zotero WebDAV attachment checksum mismatch")
        if expected_filename and filename != expected_filename:
            raise ValueError("Zotero WebDAV attachment filename mismatch")
        return filename, content

    def _reserved_zotero_path(self, remote_path: str) -> bool:
        value = str(remote_path or "").strip()
        parsed = urllib.parse.urlsplit(value)
        path = parsed.path if parsed.scheme else value
        base_path = urllib.parse.urlsplit(self._webdav_base()).path.rstrip("/")
        if parsed.scheme:
            if base_path and path.startswith(f"{base_path}/"):
                path = path[len(base_path) + 1 :]
            else:
                return False
        elif base_path and (path == base_path or path.startswith(f"{base_path}/")):
            path = path[len(base_path) :]
        path = path.strip("/")
        return bool(re.fullmatch(r"[A-Z0-9]{8}\.(?:zip|prop)", path, flags=re.IGNORECASE))

    def _destination(self, target_path: str) -> Path | None:
        dest = Path(target_path).expanduser()
        if not dest.is_absolute():
            if not dest.parts or dest.parts[0] != "raw":
                return None
            dest = self.wiki_root / dest
        try:
            dest.resolve().relative_to((self.wiki_root / "raw").resolve())
        except ValueError:
            return None
        return dest

    @staticmethod
    def _invalid_pdf_download(dest: Path, content: bytes, filename: str | None = None, content_type: str | None = None) -> dict | None:
        content_type = str(content_type or "").split(";", 1)[0].strip().lower()
        expects_pdf = (
            dest.suffix.lower() == ".pdf"
            or str(filename or "").lower().endswith(".pdf")
            or content_type == "application/pdf"
        )
        if expects_pdf and not content.startswith(b"%PDF-"):
            return {
                "success": False,
                "code": "invalid-download-content",
                "error": "downloaded content is not a valid PDF (missing %PDF- signature)",
                "target_path": str(dest),
            }
        if expects_pdf:
            return AttachmentManager._invalid_pdf_structure(content, dest)
        return None

    @staticmethod
    def _invalid_pdf_structure(content: bytes, dest: Path) -> dict | None:
        page_counts: list[int] = []
        errors: list[str] = []
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(content), strict=False)
            if reader.is_encrypted and not reader.decrypt(""):
                raise ValueError("PDF is encrypted and cannot be opened without a password")
            page_counts.append(len(reader.pages))
        except Exception as exc:
            errors.append(f"pypdf: {exc}")
        try:
            import pdfplumber

            with pdfplumber.open(io.BytesIO(content)) as pdf:
                page_counts.append(len(pdf.pages))
        except Exception as exc:
            errors.append(f"pdfplumber: {exc}")

        if any(count > 0 for count in page_counts):
            return None
        return {
            "success": False,
            "code": "invalid-download-content",
            "error": "downloaded content is not a structurally readable PDF with at least one page",
            "details": errors[:2],
            "target_path": str(dest),
        }

    @staticmethod
    def _invalid_pdf_title(content: bytes, expected_title: str | None) -> dict | None:
        if expected_title is None:
            return None
        if not isinstance(expected_title, str) or not expected_title.strip():
            return {"success": False, "code": "invalid-expected-title", "error": "expected_title must be non-empty"}
        normalize = lambda value: "".join(char.casefold() for char in value if char.isalnum())
        expected = normalize(expected_title)
        if not expected:
            return {"success": False, "code": "invalid-expected-title", "error": "expected_title contains no letters or digits"}

        extracted_text = []
        extraction_errors = []
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(content), strict=False)
            extracted_text.append(" ".join(page.extract_text() or "" for page in reader.pages[:2]))
        except Exception as exc:
            extraction_errors.append(str(exc))
        try:
            import pdfplumber

            with pdfplumber.open(io.BytesIO(content)) as pdf:
                extracted_text.append(" ".join(page.extract_text(x_tolerance=1.5) or "" for page in pdf.pages[:2]))
        except Exception as exc:
            extraction_errors.append(str(exc))

        supplement_markers = (
            "supplementto",
            "supplementarymaterialfor",
            "supplementarymaterialto",
            "supportinginformationfor",
            "appendixto",
            "reprintedfrom",
        )
        supplement_marker_patterns = (
            r"\bsupplement\s+to\b",
            r"\bsupplementary\s+material\s+(?:for|to)\b",
            r"\bsupporting\s+information\s+for\b",
            r"\bappendix\s+to\b",
            r"\breprinted\s+from\b",
        )
        title_match_found = False
        title_match_only_in_supplement_reference = False
        for text in extracted_text:
            normalized_text = normalize(text)
            title_positions = [
                match.start()
                for match in re.finditer(re.escape(expected), normalized_text)
            ]
            if not title_positions:
                continue
            title_match_found = True
            marker_positions = [
                normalized_text.find(marker)
                for marker in supplement_markers
                if normalized_text.find(marker) >= 0
            ]
            if not marker_positions or any(
                title_position <= min(marker_positions) for title_position in title_positions
            ):
                return None
            title_match_only_in_supplement_reference = True
        if title_match_only_in_supplement_reference:
            return {
                "success": False,
                "code": "pdf-title-mismatch",
                "error": "expected title appears only in a supplement or reprint reference, not as the PDF title",
                "expected_title": expected_title,
            }
        if title_match_found:
            return None
        if not any(text.strip() for text in extracted_text):
            return {"success": False, "code": "pdf-title-validation-failed", "error": "could not extract PDF text to verify the expected title", "details": extraction_errors[:2]}

        stop_words = {
            "a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with"
        }
        expected_words = [
            word for word in re.findall(r"[^\W_]+", expected_title.casefold()) if word not in stop_words
        ]

        def ordered_title_coverage(candidate: str) -> bool:
            candidate_words = re.findall(r"[^\W_]+", candidate.casefold())[:5000]
            if not set(expected_words).issubset(candidate_words):
                return False
            previous = [0] * (len(candidate_words) + 1)
            for expected_word in expected_words:
                current = [0]
                for index, candidate_word in enumerate(candidate_words, start=1):
                    if expected_word == candidate_word:
                        current.append(previous[index - 1] + 1)
                    else:
                        current.append(max(previous[index], current[-1]))
                previous = current
            return previous[-1] / len(expected_words) >= 0.75

        if 3 <= len(expected_words) <= 250:
            for text in extracted_text:
                normalized_text = normalize(text)
                for marker_pattern in supplement_marker_patterns:
                    marker_match = re.search(marker_pattern, text, flags=re.IGNORECASE)
                    if marker_match and ordered_title_coverage(text[marker_match.end() :][:1000]):
                        return {
                            "success": False,
                            "code": "pdf-title-mismatch",
                            "error": "expected title appears only in a supplement or reprint reference, not as the PDF title",
                            "expected_title": expected_title,
                        }
            if any(ordered_title_coverage(text) for text in extracted_text):
                return None
        return {"success": False, "code": "pdf-title-mismatch", "error": "expected title was not found in the first two PDF pages", "expected_title": expected_title}

    @staticmethod
    def _invalid_xml_download(dest: Path, content: bytes, content_type: str | None = None) -> dict | None:
        if dest.suffix.lower() != ".xml":
            return None
        normalized_type = str(content_type or "").split(";", 1)[0].strip().lower()
        try:
            if normalized_type == "text/html":
                raise ET.ParseError("response is marked as HTML")
            ET.fromstring(content)
        except (ET.ParseError, ValueError) as exc:
            return {
                "success": False,
                "code": "invalid-download-content",
                "error": f"downloaded content is not valid XML ({exc})",
                "target_path": str(dest),
            }
        return None

    def _restore(self, paths: tuple[str, str], previous: tuple[bytes | None, bytes | None]) -> bool:
        try:
            for remote_path, content in zip(paths, previous):
                if content is None:
                    self._webdav_delete(remote_path)
                else:
                    self._webdav_put(remote_path, content)
            return True
        except RuntimeError:
            return False

    def upload(
        self,
        file_path: str,
        remote_path: str | None = None,
        attachment_key: str | None = None,
        yes: bool = False,
        dry_run: bool = False,
        attachment_filename: str | None = None,
    ) -> dict:
        path = Path(file_path).expanduser()
        if not path.exists():
            return {"success": False, "error": f"file not found: {file_path}"}
        if attachment_filename and not attachment_key:
            return {"success": False, "error": "attachment_filename requires attachment_key"}
        if attachment_filename:
            attachment_filename = str(attachment_filename).strip()
            if not self._valid_attachment_filename(attachment_filename):
                return {"success": False, "error": "invalid Zotero attachment filename"}
        if attachment_key:
            if remote_path:
                return {"success": False, "error": "remote_path cannot be combined with attachment_key"}
            if not yes:
                return {"success": False, "error": "attachment upload requires --yes", "dry_run": dry_run}
            upload_started = False
            try:
                attachment = self._zotero_attachment(attachment_key)
                original = path.read_bytes()
                filename = str(attachment_filename or attachment["data"].get("filename") or path.name).strip()
                if not self._valid_attachment_filename(filename):
                    raise ValueError("invalid Zotero attachment filename")
                mtime = int(path.stat().st_mtime * 1000)
                digest = hashlib.md5(original).hexdigest()
                archive = self._archive(filename, original)
                prop = self._prop(mtime, digest)
                paths = self._attachment_paths(attachment["key"])
                previous = (self._webdav_get(paths[0]), self._webdav_get(paths[1]))
                if dry_run:
                    return {"success": True, "dry_run": True, "attachment_key": attachment["key"], "filename": filename, "remote_paths": list(paths)}
                self._webdav_ensure_parent(paths[0])
                upload_started = True
                self._webdav_put(paths[0], archive)
                self._webdav_put(paths[1], prop)
                remote_archive, remote_prop = self._webdav_get(paths[0]), self._webdav_get(paths[1])
                if remote_archive is None or remote_prop is None:
                    raise RuntimeError("WebDAV attachment verification read failed")
                self._unpack(remote_archive, remote_prop, filename, digest)
                self._zotero_update_attachment(attachment, filename, digest, mtime)
                return {"success": True, "attachment_key": attachment["key"], "filename": filename, "remote_paths": list(paths), "md5": digest, "mtime": mtime}
            except Exception as exc:
                if upload_started and "paths" in locals() and "previous" in locals():
                    restored = self._restore(paths, previous)
                    return {"success": False, "error": str(exc), "attachment_key": str(attachment_key).upper(), "recovered": restored}
                return {"success": False, "error": str(exc), "attachment_key": str(attachment_key).upper()}

        target = str(remote_path or path.name)
        if self._reserved_zotero_path(target):
            return {"success": False, "error": "reserved Zotero WebDAV attachment path"}
        try:
            self._webdav_put(target, path.read_bytes())
            return {"success": True, "remote_path": self._webdav_url(target)}
        except RuntimeError as exc:
            return {"success": False, "error": str(exc), "remote_path": target}

    def download(
        self,
        remote_url: str | None,
        target_path: str,
        attachment_key: str | None = None,
        referer: str | None = None,
        expected_title: str | None = None,
    ) -> dict:
        dest = self._destination(target_path)
        if dest is None:
            return {"success": False, "error": "target_path must be under wiki/raw"}
        if attachment_key:
            if referer is not None:
                return {"success": False, "error": "referer can only be used with remote_url"}
            try:
                attachment = self._zotero_attachment(attachment_key)
                zip_path, prop_path = self._attachment_paths(attachment["key"])
                archive, prop = self._webdav_get(zip_path), self._webdav_get(prop_path)
                if archive is None or prop is None:
                    return {
                        "success": False,
                        "error": "Zotero WebDAV attachment package missing",
                        "attachment_key": attachment["key"],
                        "hint": "该命令仅读取 Zotero WebDAV，不访问 Zotero Desktop 或本机 storage。请检查 WebDAV 附件包同步；此错误不代表 Zotero 条目或本机附件不存在。",
                    }
                filename, content = self._unpack(archive, prop, attachment["data"].get("filename"), attachment["data"].get("md5"))
                invalid = self._invalid_pdf_download(
                    dest, content, filename, attachment["data"].get("contentType")
                )
                if invalid:
                    return invalid
                invalid = self._invalid_pdf_title(content, expected_title)
                if invalid:
                    return invalid
                invalid = self._invalid_xml_download(
                    dest, content, attachment["data"].get("contentType")
                )
                if invalid:
                    return invalid
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(content)
                return {"success": True, "attachment_key": attachment["key"], "filename": filename, "downloaded_path": str(dest), "remote_paths": [zip_path, prop_path]}
            except Exception as exc:
                return {"success": False, "error": str(exc), "attachment_key": str(attachment_key).upper()}
        if not remote_url:
            return {"success": False, "error": "remote_url is required without attachment_key"}
        referer, referer_error = self._validated_referer(remote_url, referer)
        if referer_error:
            return {"success": False, "error": referer_error}
        if self._reserved_zotero_path(urllib.parse.urlparse(remote_url).path):
            return {"success": False, "error": "reserved Zotero WebDAV attachment path"}
        try:
            for attempt in range(3):
                try:
                    headers = {"User-Agent": "Mozilla/5.0"}
                    if referer:
                        headers["Referer"] = referer
                    request = urllib.request.Request(remote_url, headers=headers)
                    opener = self._remote_url_auth_opener(remote_url, scope_referer=bool(referer))
                    if referer and opener is None:
                        opener = urllib.request.build_opener(_OriginScopedRefererRedirectHandler())
                    response_context = opener.open(request, timeout=180) if opener else urllib.request.urlopen(request, timeout=180)
                    with response_context as response:
                        content = response.read()
                        content_type = getattr(response, "headers", {}).get("Content-Type")
                    break
                except (http.client.HTTPException, urllib.error.URLError, TimeoutError, ConnectionError):
                    if attempt == 2:
                        raise
                    time.sleep(0.5 * (attempt + 1))
            invalid = self._invalid_pdf_download(dest, content, content_type=content_type)
            if invalid:
                return invalid
            invalid = self._invalid_pdf_title(content, expected_title)
            if invalid:
                return invalid
            invalid = self._invalid_xml_download(dest, content, content_type=content_type)
            if invalid:
                return invalid
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
            return {"success": True, "downloaded_path": str(dest), "remote_url": remote_url}
        except Exception as exc:
            return {"success": False, "error": str(exc)}
