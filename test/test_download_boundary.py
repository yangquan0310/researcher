"""下载、远程凭据选用和附件恢复的离线边界。"""

import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.request
from unittest.mock import patch

import pytest

PACKAGE = os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, PACKAGE)

from researcher.main import execute


def test_referer_rejected_before_request():
    from researcher.download import validated_referer

    url = "https://paper.example.test/a.pdf"
    ref = "https://paper.example.test/source"
    assert validated_referer(url, ref) == (ref, None)
    value, error = validated_referer(url, "https://other.example.test/source")
    assert value is None and error


DAV = "https://dav.example.test/private"
AUTH = "Basic " + base64.b64encode(b"dav-test-user:dav-test-password").decode("ascii")
CREDENTIALS = {
    "RESEARCHER_WEBDAV_URL": DAV,
    "RESEARCHER_WEBDAV_USER": "dav-test-user",
    "RESEARCHER_WEBDAV_PASSWORD": "dav-test-password",
}


@pytest.fixture
def wiki(tmp_path, monkeypatch):
    root = tmp_path / "wiki"
    root.mkdir()
    monkeypatch.setenv("WIKI_ROOT", str(root))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return root


def fetch(url):
    return execute(["manage", "download", "--remote-url", url, "--target-path", "raw/result.txt"])


@pytest.mark.parametrize("url", ["https://paper.example.test/paper", DAV + "-public/file", DAV + "/file"])
def test_download_validates_only_the_selected_service(wiki, monkeypatch, url):
    monkeypatch.setenv("SUMMARIZE_TIMEOUT", "invalid")
    monkeypatch.setenv("ZOTERO_WEB_API_URL", "https://unexpected.example.test")
    protected = url == DAV + "/file"
    settings = CREDENTIALS if protected else {"RESEARCHER_WEBDAV_URL": DAV}
    with patch.dict(os.environ, settings), patch("urllib.request.build_opener") as opener:
        opener.return_value.open.return_value = io.BytesIO(b"demo")
        code, result = fetch(url)
        assert code == 0 and result["success"], result
        assert (wiki / "raw/result.txt").read_bytes() == b"demo"
        request = opener.return_value.open.call_args.args[0]
        assert request.full_url == url
        handlers = opener.call_args.args
        auth = [h for h in handlers if isinstance(h, urllib.request.HTTPBasicAuthHandler)]
        if protected:
            from researcher.transport import NoRedirect

            assert any(isinstance(h, NoRedirect) for h in handlers)
            assert not auth and request.get_header("Authorization") == AUTH
        else:
            assert not auth and not request.has_header("Authorization")
        assert execute(["config", "status"])[0] == 1


def test_public_download_does_not_load_extensions(wiki):
    script = r"""
import io
import sys
from unittest.mock import patch

sys.path.insert(0, sys.argv[1])
from researcher.main import execute
with patch("urllib.request.build_opener") as opener:
    opener.return_value.open.return_value = io.BytesIO(b"demo")
    code, result = execute(["manage", "download", "--remote-url", "https://paper.example.test/file",
                            "--target-path", "raw/demo.txt"])
    assert code == 0 and result["success"], result
assert {"researcher.manage", "researcher.extensions", "researcher.summarize"}.isdisjoint(sys.modules)
"""
    subprocess.run([sys.executable, "-I", "-B", "-c", script, PACKAGE], cwd=wiki, check=True, timeout=30)


@pytest.mark.parametrize("case", ["missing", "partial", "mixed", "placeholder", "bad-file"])
def test_selected_webdav_never_falls_back_to_public(wiki, monkeypatch, case):
    from researcher._settings import DEFAULTS

    url = DAV + "/file"
    if case == "missing":
        url = DEFAULTS["manage"]["webdav"]["url"] + "/file"
    elif case == "bad-file":
        monkeypatch.setenv("RESEARCHER_ENV", str(wiki / "missing.env"))
        url = "https://paper.example.test/file"
    else:
        monkeypatch.setenv("RESEARCHER_WEBDAV_URL", DAV)
        if case == "mixed":
            path = wiki / "test.env"
            path.write_text("RESEARCHER_WEBDAV_USER=demo\nRESEARCHER_WEBDAV_PASSWORD=fixture\n", encoding="utf-8")
            monkeypatch.setenv("RESEARCHER_ENV", str(path))
        elif case == "placeholder":
            monkeypatch.setenv("RESEARCHER_WEBDAV_USER", "demo")
            monkeypatch.setenv("RESEARCHER_WEBDAV_PASSWORD", "${MISSING}")
    with patch("urllib.request.build_opener") as opener:
        opener.return_value.open.return_value = io.BytesIO(b"must not write")
        code, result = fetch(url)
        assert code == 1 and not result["success"], case
        opener.assert_not_called()
        assert not (wiki / "raw/result.txt").exists()


def test_plain_webdav_preview_ignores_broken_zotero_and_summary(wiki):
    path = wiki / "paper.txt"
    path.write_text("demo", encoding="utf-8")
    settings = {**CREDENTIALS, "ZOTERO_LIBRARY_TYPE": "bad", "SUMMARIZE_TIMEOUT": "bad"}
    with patch.dict(os.environ, settings), patch("urllib.request.build_opener") as opener:
        code, result = execute(["manage", "upload", "--file-path", str(path), "--dry-run"])
        assert code == 0 and result["success"] and result["dry_run"], result
        assert execute(["config", "status"])[0] == 1
        opener.assert_not_called()


def test_zotero_pull_does_not_check_webdav_or_summary(wiki):
    page = wiki / "sources/test.md"
    page.parent.mkdir()
    page.write_text("---\npageType: source\nid: source.test\ntitle: Test\nzotero_item_key: ABCD1234\n---\n", encoding="utf-8")
    settings = {"RESEARCHER_WEBDAV_URL": DAV, "SUMMARIZE_TIMEOUT": "bad",
                "ZOTERO_USER_ID": "12345", "ZOTERO_API_KEY": "fixture-key"}
    with patch.dict(os.environ, settings), patch("researcher.extensions.zotero.client.open_service") as service:
        service.return_value = io.BytesIO(b'{"key":"ABCD1234","data":{"itemType":"book","title":"Test"}}')
        code, result = execute(["manage", "pull", "--source-file", "sources/test.md"])
        assert code == 0 and result["success"] and result["dry_run"], result
        service.assert_called_once()
        assert execute(["config", "status"])[0] == 1


def test_write_failure_keeps_original_and_removes_partial_file(wiki):
    from researcher.download import download_url

    target = wiki / "raw/result.txt"
    target.parent.mkdir()
    target.write_bytes(b"original")
    with (
        patch("urllib.request.OpenerDirector.open", return_value=io.BytesIO(b"replacement")),
        patch("os.replace", side_effect=OSError("private failure")),
    ):
        result = download_url(wiki, "https://paper.example.test/file", "raw/result.txt", timeout=10)
    assert not result["success"] and "private" not in str(result)
    assert target.read_bytes() == b"original"
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.parametrize("path", [
    "/private/ATTACH01.zip", "/private/%41TTACH01.prop", "/private/%252e%252e/file",
    "/private/../file", "/private/%2e%2e/file", "/private/a%5cb",
    "/private/./file", "/private/%2e/file", "/private/%2E/file", "/private//file", "//private/file",
])
def test_reserved_or_ambiguous_webdav_path_is_rejected_before_download(wiki, path):
    with patch.dict(os.environ, CREDENTIALS), patch("urllib.request.build_opener") as opener:
        opener.return_value.open.return_value = io.BytesIO(b"must not write")
        code, result = fetch("https://dav.example.test" + path)
        assert code == 1 and not result["success"]
        opener.return_value.open.assert_not_called()
        assert not (wiki / "raw/result.txt").exists()


def test_attachment_uses_client_version_and_attachment_timeout_after_readback(wiki):
    from researcher._settings import DEFAULTS
    from researcher.extensions.webdav import WebDAV
    from researcher.extensions.zotero.attachments import ZoteroAttachments
    from researcher.extensions.zotero.client import ZoteroClient

    client = ZoteroClient({"library_id": "12345", "api_key": "fixture-key", "attachment_timeout": 47})
    remote = {}
    dav = WebDAV({"url": DAV, "username": "demo", "password": "fixture"})
    manager = ZoteroAttachments(wiki, client, dav)
    item = {"key": "ATTACH01", "version": 8, "data": {
        "itemType": "attachment", "filename": "file.txt", "linkMode": "imported_file",
    }}
    path = wiki / "file.txt"
    path.write_bytes(b"new")
    with (
        patch.object(dav, "get", side_effect=remote.get) as read,
        patch.object(dav, "put", side_effect=remote.__setitem__),
        patch("researcher.extensions.zotero.client.open_service") as service,
    ):
        service.side_effect = [io.BytesIO(b"{}"), io.BytesIO(json.dumps(item).encode()), io.BytesIO(b"")]
        client.zotero_web_get("/items/ABCD1234")
        result = manager.upload(str(path), attachment_key="ATTACH01", yes=True)
        assert result["success"], result
        assert [call.args[0] for call in read.call_args_list] == ["ATTACH01.zip", "ATTACH01.prop"] * 2
        assert [call.kwargs["timeout"] for call in service.call_args_list] == [
            DEFAULTS["manage"]["zotero"]["timeout"], 47, 47,
        ]
        request = service.call_args.args[0]
        assert request.get_method() == "PUT"
        assert request.get_header("If-unmodified-since-version") == "8"
        assert json.loads(request.data)["md5"] == result["md5"]


@pytest.mark.parametrize("field,value", [("key", "WRONG123"), ("version", 7), ("version", False)])
def test_attachment_bad_identity_or_version_blocks_writes(wiki, field, value):
    from researcher.extensions.webdav import WebDAV
    from researcher.extensions.zotero.attachments import ZoteroAttachments
    from researcher.extensions.zotero.client import ZoteroClient

    client = ZoteroClient({"library_id": "12345", "api_key": "fixture-key"})
    dav = WebDAV({"url": DAV, "username": "demo", "password": "fixture"})
    manager = ZoteroAttachments(wiki, client, dav)
    item = {"key": "ATTACH01", "version": 8, "data": {
        "itemType": "attachment", "filename": "file.txt", "linkMode": "imported_file", field: value,
    }}
    path = wiki / "file.txt"
    path.write_bytes(b"new")
    with (
        patch.object(client, "request", return_value=item) as request,
        patch.object(dav, "get") as read,
        patch.object(dav, "put") as write,
    ):
        assert not manager.upload(str(path), attachment_key="ATTACH01", yes=True)["success"]
        request.assert_called_once()
        read.assert_not_called()
        write.assert_not_called()


@pytest.mark.parametrize("base, target, authorized", [
    (DAV + " files", DAV + "%20files/article", True),
    (DAV, "https://DAV.example.test:443/%70rivate/article", True),
    ("https://user@dav.example.test/private", DAV + "/article", False),
    (DAV, DAV + "%2Farticle", False),
])
def test_same_directory_uses_normalized_paths_without_auth_downgrade(wiki, base, target, authorized):
    settings = {**CREDENTIALS, "RESEARCHER_WEBDAV_URL": base}
    with patch.dict(os.environ, settings), patch("urllib.request.build_opener") as opener:
        opener.return_value.open.return_value = io.BytesIO(b"demo")
        code, result = fetch(target)
        if authorized:
            assert code == 0 and result["success"]
            request = opener.return_value.open.call_args.args[0]
            assert request.full_url == target and request.get_header("Authorization") == AUTH
        else:
            assert code == 1 and not result["success"]
            opener.return_value.open.assert_not_called()


def test_plain_upload_preview_needs_no_account_but_real_write_does(wiki):
    path = wiki / "file.txt"
    path.write_bytes(b"demo")
    argv = ["manage", "upload", "--file-path", str(path)]
    with patch("researcher.extensions.webdav.open_service") as service:
        assert execute([*argv, "--dry-run"])[0] == 0
        assert execute(argv)[0] == 1
        assert execute([*argv, "--dry-run", "--attachment-key", "ATTACH01"])[1]["error"] == "attachment upload requires --yes"
        service.assert_not_called()
        with patch.dict(os.environ, CREDENTIALS):
            service.return_value = io.BytesIO()
            assert execute(argv)[0] == 0
        service.assert_called_once()
        request = service.call_args.args[0]
        assert request.full_url == DAV + "/file.txt" and request.get_method() == "PUT"
        assert request.data == b"demo" and request.has_header("Authorization")


@pytest.mark.parametrize("reason", ["corrupt-readback", "version-conflict"])
def test_attachment_failure_restores_each_prior_object(wiki, reason):
    from researcher.extensions.webdav import WebDAV

    path = wiki / "file.txt"
    path.write_bytes(b"new")
    remote = {"ATTACH01.zip": b"original"}
    item = {"key": "ATTACH01", "version": 9, "data": {
        "itemType": "attachment", "filename": "file.txt", "linkMode": "imported_url",
    }}
    conflict = urllib.error.HTTPError("https://api.zotero.org/", 412, "private", {}, io.BytesIO(b"private"))

    def write(name, data):
        remote[name] = b"broken" if reason == "corrupt-readback" and name.endswith(".prop") else data

    settings = {**CREDENTIALS, "ZOTERO_USER_ID": "12345", "ZOTERO_API_KEY": "fixture-key", "SUMMARIZE_TIMEOUT": "bad"}
    with (
        patch.dict(os.environ, settings),
        patch.object(WebDAV, "get", side_effect=remote.get),
        patch.object(WebDAV, "put", side_effect=write),
        patch.object(WebDAV, "delete", side_effect=remote.pop),
        patch("researcher.extensions.zotero.client.open_service", side_effect=[
            io.BytesIO(json.dumps(item).encode()), conflict,
        ]) as service,
    ):
        code, result = execute(["manage", "upload", "--file-path", str(path), "--attachment-key", "ATTACH01", "--yes"])
        assert code == 1 and not result["success"] and result["recovered"], result
        assert remote == {"ATTACH01.zip": b"original"}
        assert service.call_count == (1 if reason == "corrupt-readback" else 2)
        assert "private" not in str(result)


@pytest.mark.parametrize("status", [403, 429])
def test_public_http_rejection_is_not_retried(wiki, status):
    from researcher.download import download_url

    url = "https://paper.example.test/file"
    error = urllib.error.HTTPError(url, status, "private", {}, io.BytesIO(b"private"))
    with patch("urllib.request.OpenerDirector.open", side_effect=error) as service:
        result = download_url(wiki, url, "raw/result.txt", timeout=10)
        assert not result["success"] and str(status) in result["error"] and "private" not in str(result)
        service.assert_called_once()


def test_public_redirect_cannot_enter_protected_directory(wiki):
    url = "https://paper.example.test/article"
    request = urllib.request.Request(url, headers={"Referer": "https://paper.example.test/source"})
    with patch.dict(os.environ, CREDENTIALS), patch("urllib.request.build_opener") as opener:
        opener.return_value.open.return_value = io.BytesIO(b"demo")
        assert fetch(url)[0] == 0
        handler, = opener.call_args.args
        for blocked in (DAV + "/file", DAV + "/ATTACH01.zip", "https://cdn.example.test/ATTACH01.prop"):
            with pytest.raises(RuntimeError):
                handler.redirect_request(request, None, 302, "Found", {}, blocked)
        allowed = handler.redirect_request(request, None, 302, "Found", {}, DAV + "-public/file")
        assert not allowed.has_header("Referer") and not allowed.has_header("Authorization")
        opener.assert_called_once()
        opener.return_value.open.assert_called_once()


@pytest.mark.parametrize("status, protected", [(200, True), (302, True), (401, True), (403, True), (200, False)])
def test_webdav_authenticates_the_first_https_request_without_resending(wiki, status, protected):
    from email.message import Message

    target = DAV + ("/protected.txt?file=sample" if protected else "-public/file.txt")
    sent = []

    def respond(request):
        sent.append((request.full_url, request.get_header("Authorization")))
        response = io.BytesIO(b"private" if sent[-1][1] == AUTH else b"guest")
        response.code = response.status = status
        response.msg = "fixture"
        response.headers = Message()
        response.headers["Location"] = "https://other.example.test/target"
        response.headers["WWW-Authenticate"] = 'Basic realm="example"'
        response.info = lambda: response.headers
        return response

    with patch.dict(os.environ, CREDENTIALS), patch("urllib.request.HTTPSHandler.https_open", side_effect=respond):
        code, result = fetch(target)
    assert sent == [(target, AUTH if protected else None)]
    assert code == (0 if status == 200 else 1)
    assert result["success"] is (status == 200)
    assert AUTH not in str(result)
    if status == 200:
        assert (wiki / "raw/result.txt").read_bytes() == (b"private" if protected else b"guest")
    else:
        assert not (wiki / "raw/result.txt").exists()


@pytest.mark.parametrize("problem", ["original-corrupt", "delete-ignored", "unreadable"])
def test_failed_recovery_is_never_reported_as_verified(wiki, problem):
    from researcher.extensions.webdav import WebDAV
    from researcher.extensions.zotero.attachments import ZoteroAttachments
    from researcher.extensions.zotero.client import ZoteroClient

    dav = WebDAV({"url": DAV, "username": "demo", "password": "fixture"})
    manager = ZoteroAttachments(wiki, ZoteroClient({}), dav)
    path = wiki / "file.txt"
    path.write_bytes(b"new")
    remote = {"ATTACH01.zip": b"original-archive"}
    if problem == "original-corrupt":
        remote["ATTACH01.prop"] = b"original-prop"
    reads = []

    def read(name):
        reads.append(name)
        if problem == "unreadable" and len(reads) == 5:
            raise RuntimeError("模拟回滚读取失败")
        return remote.get(name)

    def write(name, data):
        remote[name] = b"broken" if name.endswith(".prop") else data

    def delete(name):
        if problem != "delete-ignored":
            remote.pop(name, None)

    item = {"key": "ATTACH01", "version": 9, "data": {"filename": "file.txt"}}
    with (
        patch.object(manager, "_zotero_attachment", return_value=item),
        patch.object(manager, "_zotero_update_attachment") as update,
        patch.object(dav, "get", side_effect=read),
        patch.object(dav, "put", side_effect=write) as put,
        patch.object(dav, "delete", side_effect=delete) as remove,
    ):
        result = manager.upload(str(path), "ATTACH01", yes=True)
        assert not result["success"] and result["recovered"] is False
        assert reads == ["ATTACH01.zip", "ATTACH01.prop"] * 3
        assert put.call_count + remove.call_count == 4
        update.assert_not_called()
