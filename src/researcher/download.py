"""普通 HTTPS 下载与附件共用的限长读取、内容校验和本地保存。"""

from __future__ import annotations

import http.client
import io
import os
import posixpath
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from researcher.paths import wiki_path
from researcher.transport import https_url, public_url


# 限制压缩包与展开文件各自的最大体积，避免一次读入过量的用户数据。
MAX_ATTACHMENT = 512 * 1024 * 1024


def bounded_read(stream, limit: int) -> bytes:
    """逐块读取文件或 HTTP 响应，超限及传输不完整时拒绝落盘。"""
    declared = getattr(stream, "headers", {}).get("Content-Length")
    if declared is not None and not re.fullmatch(r"[0-9]{1,20}", str(declared)):
        raise ValueError("文件长度无效")
    expected = int(declared) if declared is not None else None
    if expected is not None and not 0 <= expected <= limit:
        raise ValueError("文件长度无效或超过允许大小")
    buffer = io.BytesIO()
    while True:
        size = min(1024 * 1024, limit + 1 - buffer.tell())
        chunk = stream.read(size)
        buffer.write(chunk)
        if buffer.tell() > limit:
            raise ValueError("文件超过允许大小")
        if len(chunk) < size:
            break
    if expected is not None and expected != buffer.tell():
        raise http.client.IncompleteRead(b"")
    return buffer.getvalue()


def _https_origin(url: str) -> tuple[str, str, int] | None:
    try:
        parsed = urllib.parse.urlsplit(https_url(url))
        return ("https", parsed.hostname.lower(), parsed.port or 443)
    except ValueError:
        return None


class _OriginScopedRefererRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, protected_directory: str = ""):
        super().__init__()
        self.protected_directory = protected_directory

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _https_origin(newurl) is None:
            raise RuntimeError("普通下载仅允许跳转到 HTTPS 地址")
        if within_directory(newurl, self.protected_directory) or _reserved_url(newurl):
            raise RuntimeError("普通下载不能跳转到受保护的目录或附件包")
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and _https_origin(req.full_url) != _https_origin(newurl):
            redirected.remove_header("Referer")
        return redirected


def public_opener(protected_directory: str = ""):
    """普通文献下载可跳转到出版方的 HTTPS 内容分发站点。"""
    return urllib.request.build_opener(_OriginScopedRefererRedirectHandler(protected_directory))


def within_directory(remote_url: str, base_url: str) -> bool:
    """按 HTTPS 源和目录段匹配。拒绝同源下可能改变授权范围的歧义路径。"""
    origin = _https_origin(remote_url)
    if not origin or not base_url:
        return False
    # 用户配置的目录可含尚未编码的空格。先匹配目录，再由配置层完整校验选中的地址。
    try:
        base = urllib.parse.urlsplit(base_url)
    except ValueError:
        return False
    if (base.scheme, base.hostname) != origin[:2] or (base.port or 443) != origin[2]:
        return False
    target = urllib.parse.urlsplit(remote_url)

    def checked_path(path: str) -> str:
        decoded = urllib.parse.unquote(path, errors="strict")
        if ("\\" in decoded or "//" in decoded or any(part in {".", ".."} for part in decoded.split("/"))
                or re.search(r"%2[fF]", path) or re.search(r"%[0-9a-fA-F]{2}|[\x00-\x1f\x7f]", decoded)):
            raise ValueError("下载路径无效")
        return decoded.rstrip("/") or "/"

    folder, file = checked_path(base.path), checked_path(target.path)
    return file == folder or file.startswith(folder.rstrip("/") + "/")


def reserved_attachment_path(path: str) -> bool:
    """普通传输不能直接访问根目录下的附件包和校验文件。"""
    return bool(re.fullmatch(r"[A-Z0-9]{8}\.(?:zip|prop)", path.strip("/"), flags=re.IGNORECASE))


def _reserved_url(remote_url: str) -> bool:
    path = urllib.parse.unquote(urllib.parse.urlparse(remote_url).path)
    return reserved_attachment_path(posixpath.normpath(path))


def validated_referer(remote_url: str, referer: str | None) -> tuple[str | None, str | None]:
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


def destination(root: Path, target_path: str) -> Path | None:
    try:
        dest = wiki_path(root, target_path, "raw")
        if dest == root.absolute() / "raw" or dest.is_dir():
            return None
        return dest
    except ValueError:
        return None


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
        return _invalid_pdf_structure(content, dest)
    return None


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
        errors.append(f"pypdf: {type(exc).__name__}")
    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(content)) as pdf:
            page_counts.append(len(pdf.pages))
    except Exception as exc:
        errors.append(f"pdfplumber: {type(exc).__name__}")

    if any(count > 0 for count in page_counts):
        return None
    return {
        "success": False,
        "code": "invalid-download-content",
        "error": "downloaded content is not a structurally readable PDF with at least one page",
        "details": errors[:2],
        "target_path": str(dest),
    }


def _invalid_pdf_title(content: bytes, expected_title: str | None) -> dict | None:
    if expected_title is None:
        return None
    if not isinstance(expected_title, str) or not expected_title.strip():
        return {"success": False, "code": "invalid-expected-title", "error": "expected_title must be non-empty"}

    def normalize(value: str) -> str:
        return "".join(char.casefold() for char in value if char.isalnum())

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
        extraction_errors.append(type(exc).__name__)
    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(content)) as pdf:
            extracted_text.append(" ".join(page.extract_text(x_tolerance=1.5) or "" for page in pdf.pages[:2]))
    except Exception as exc:
        extraction_errors.append(type(exc).__name__)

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


def _invalid_xml_download(dest: Path, content: bytes, content_type: str | None = None) -> dict | None:
    if dest.suffix.lower() != ".xml":
        return None
    normalized_type = str(content_type or "").split(";", 1)[0].strip().lower()
    try:
        if normalized_type == "text/html":
            raise ET.ParseError("response is marked as HTML")
        ET.fromstring(content)
    except (ET.ParseError, ValueError, LookupError) as exc:
        return {
            "success": False,
            "code": "invalid-download-content",
            "error": f"downloaded content is not valid XML ({exc})",
            "target_path": str(dest),
        }
    return None


def save_download(
    root: Path,
    dest: Path,
    content: bytes,
    *,
    filename: str | None = None,
    content_type: str | None = None,
    expected_title: str | None = None,
) -> dict | None:
    invalid = (
        _invalid_pdf_download(dest, content, filename, content_type)
        or _invalid_pdf_title(content, expected_title)
        or _invalid_xml_download(dest, content, content_type)
    )
    if invalid:
        return invalid

    # 网络传输期间路径可能已变化。完整写入同目录临时文件，再复检目标并原子替换。
    dest = wiki_path(root, dest, "raw")
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = tempfile.NamedTemporaryFile(dir=dest.parent, delete=False)
    try:
        with temp:
            temp.write(content)
        os.replace(temp.name, wiki_path(root, dest, "raw"))
    finally:
        Path(temp.name).unlink(missing_ok=True)
    return None


def download_url(
    root: Path,
    remote_url: str,
    target_path: str,
    *,
    timeout: int,
    opener=None,
    referer: str | None = None,
    expected_title: str | None = None,
) -> dict:
    dest = destination(root, target_path)
    if dest is None:
        return {"success": False, "error": "target_path must be under wiki/raw"}
    if not remote_url:
        return {"success": False, "error": "remote_url is required without attachment_key"}
    if _https_origin(remote_url) is None:
        return {"success": False, "error": "remote_url must be a valid HTTPS URL without user information"}
    referer, referer_error = validated_referer(remote_url, referer)
    if referer_error:
        return {"success": False, "error": referer_error}
    if _reserved_url(remote_url):
        return {"success": False, "error": "reserved Zotero WebDAV attachment path"}
    try:
        if opener is None:
            opener = public_opener()
        for attempt in range(3):
            try:
                headers = {"User-Agent": "Mozilla/5.0"}
                if referer:
                    headers["Referer"] = referer
                request = urllib.request.Request(remote_url, headers=headers)
                with opener.open(request, timeout=timeout) as response:
                    content = bounded_read(response, MAX_ATTACHMENT)
                    content_type = getattr(response, "headers", {}).get("Content-Type")
                break
            except urllib.error.HTTPError:
                raise
            except (http.client.HTTPException, urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt == 2:
                    raise
                time.sleep(0.5 * (attempt + 1))
        invalid = save_download(root, dest, content, content_type=content_type, expected_title=expected_title)
        if invalid:
            return invalid
        return {"success": True, "downloaded_path": str(dest), "remote_url": public_url(remote_url)}
    except urllib.error.HTTPError as exc:
        return {"success": False, "error": f"下载失败（HTTP {exc.code}）"}
    except (OSError, http.client.HTTPException, ValueError, RuntimeError):
        return {"success": False, "error": "下载失败，请检查链接、网络或目标路径"}
