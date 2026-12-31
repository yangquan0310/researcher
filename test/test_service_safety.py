"""离线验证业务请求、Wiki 目录和附件文件边界。"""

import hashlib
import io
import os
import stat
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher import download
from researcher.download import _OriginScopedRefererRedirectHandler, download_url
from researcher.extensions import deepseek
from researcher.extensions.summarize import Summarizer
from researcher.extensions.webdav import WebDAV
from researcher.extensions.zotero.attachments import ZoteroAttachments
from researcher.extensions.zotero.bindings import Bindings
from researcher.extensions.zotero.client import ZoteroClient
from researcher.extensions.zotero.items import ZoteroItems
from researcher.extensions.zotero.property_sync import ItemPropertySync
from researcher.paths import wiki_path, wiki_root
from researcher.search.arxiv import ArxivSearcher
from researcher.search.semantic_scholar import SemanticScholarSearcher
from researcher.transport import ServiceConfigurationError, open_service
from researcher.wiki import query, validation


@pytest.fixture
def cfg(tmp_path):
    root = tmp_path / "wiki"
    for folder in ("sources", "reports", "raw"):
        (root / folder).mkdir(parents=True)
    return {
        "wiki_root": str(root),
        "zotero": {"library_id": "123", "api_key": "fake"},
        "webdav": {"url": "https://storage.example/dav", "username": "demo", "password": "fake"},
    }


def test_arxiv_valid_empty_feed_only():
    searcher = ArxivSearcher({"arxiv": {"request_interval": 0}})
    feed = b'<feed xmlns="http://www.w3.org/2005/Atom">%s</feed>'
    with patch("researcher.search.arxiv.open_service") as request:
        request.return_value = io.BytesIO(feed % b"")
        assert searcher.search(keyword="demo") == []
        assert request.call_args.args[0].full_url.startswith("https://export.arxiv.org/api/query?")
        entry = b"<entry><title>Demo</title><id>https://arxiv.org/abs/123</id></entry>"
        request.return_value = io.BytesIO(feed % entry)
        assert searcher.search(keyword="demo")[0].title == "Demo"


@pytest.mark.parametrize("response", [
    b"<html/>", b"private", b'<feed xmlns="http://www.w3.org/2005/Atom"><entry/></feed>',
    b'<!DOCTYPE feed><feed xmlns="http://www.w3.org/2005/Atom"/>', OSError("private"),
])
def test_arxiv_failure_raises_without_leaking(response, capsys):
    with patch("researcher.search.arxiv.open_service") as request:
        if isinstance(response, bytes):
            request.return_value = io.BytesIO(response)
        else:
            request.side_effect = response
        with pytest.raises(RuntimeError) as failure:
            ArxivSearcher({"arxiv": {"request_interval": 0}}).search(keyword="private")
        assert "private" not in str(failure.value)
        assert capsys.readouterr().err == ""


def test_semantic_explicit_key_and_redirect_policy():
    searcher = SemanticScholarSearcher({"semantic_scholar": {}})
    with patch.object(searcher.session, "get") as request:
        with pytest.raises(RuntimeError, match="SEMANTIC_SCHOLAR_API_KEY"):
            searcher.search(keyword="demo")
        request.assert_not_called()
        searcher.api_key = "fake"
        request.return_value = SimpleNamespace(status_code=302, reason="private")
        with pytest.raises(RuntimeError, match="HTTP 302") as failure:
            searcher.search(keyword="demo")
        assert "private" not in str(failure.value)
        assert request.call_args.kwargs["allow_redirects"] is False
        assert request.call_args.kwargs["headers"]["x-api-key"] == "fake"
        assert "x-api-key" not in searcher.session.headers


def test_private_opener_rejects_redirects_and_http():
    req = urllib.request.Request("https://first.example/data", headers={"Authorization": "fake"})
    with patch("researcher.transport.urllib.request.build_opener") as build:
        with pytest.raises(ValueError):
            open_service(urllib.request.Request("http://first.example"), timeout=1)
        build.assert_not_called()
        open_service(req, timeout=1)
        handler = build.call_args.args[0]
        for target in ("https://second.example/", "http://first.example/"):
            assert handler.redirect_request(req, None, 302, "", {}, target) is None


@pytest.mark.parametrize("changes", [
    {"api_key": ""}, {"web_api_url": "https://api.zotero.org.example"},
    {"web_api_url": "http://api.zotero.org"}, {"library_id": "../groups"},
])
def test_zotero_rejects_untrusted_destination_and_missing_credentials(cfg, changes):
    cfg["zotero"].update(changes)
    client = ZoteroClient(cfg["zotero"])
    with patch("researcher.extensions.zotero.client.open_service") as request:
        with pytest.raises(ServiceConfigurationError):
            ZoteroItems(wiki_root(cfg), client).zotero_item("ABCDEFGH")
        with pytest.raises(ServiceConfigurationError):
            client.zotero_web_get_root("/itemTypes")
        request.assert_not_called()


def test_private_response_never_echoed(cfg):
    cases = [
        ("researcher.extensions.zotero.client", lambda: ZoteroClient(cfg["zotero"]).zotero_web_get("/items")),
        ("researcher.extensions.webdav", lambda: WebDAV(cfg["webdav"]).get("demo.zip")),
        ("researcher.extensions.deepseek", lambda: deepseek._completion("https://service.example", "fake", 10, {})),
    ]
    for module, invoke in cases:
        error = urllib.error.HTTPError("https://service.example/?private", 403, "private", {}, io.BytesIO(b"private"))
        with patch(f"{module}.open_service", side_effect=error):
            with pytest.raises(RuntimeError, match="HTTP 403") as failure:
                invoke()
            assert "private" not in str(failure.value)


def test_public_download_https_redirect_and_signed_url(cfg):
    req = urllib.request.Request("https://publisher.example/file", headers={"Referer": "https://publisher.example/"})
    handler = _OriginScopedRefererRedirectHandler()
    redirected = handler.redirect_request(req, None, 302, "", {}, "https://cdn.example/file")
    assert not redirected.has_header("Referer")
    with pytest.raises(RuntimeError):
        handler.redirect_request(req, None, 302, "", {}, "http://publisher.example/other")
    with patch("urllib.request.OpenerDirector.open", return_value=io.BytesIO(b"text")) as request:
        result = download_url(wiki_root(cfg), "https://publisher.example/file?sig=private", "raw/download.txt", timeout=10)
        assert result["success"] and "private" not in str(result)
        assert not request.call_args.args[0].has_header("Authorization")


def test_dry_run_upload_and_webdav_path_validation(cfg, tmp_path):
    dav = WebDAV(cfg["webdav"])
    file = tmp_path / "file.txt"
    file.write_text("demo", encoding="utf-8")
    with patch("researcher.extensions.webdav.open_service") as request:
        assert dav.upload(str(file), dry_run=True)["dry_run"]
        for target in ("../file", "dir/%2e%2e/file", "https://other.example/file"):
            assert not dav.upload(str(file), remote_path=target)["success"]
        request.assert_not_called()


@pytest.mark.parametrize("name, mode", [("../file.pdf", stat.S_IFREG), ("file.pdf", stat.S_IFLNK)])
def test_attachment_archive_only_regular_file(name, mode):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as package:
        entry = zipfile.ZipInfo(name)
        entry.external_attr = (mode | 0o600) << 16
        package.writestr(entry, b"demo")
    prop = ZoteroAttachments._prop(1, hashlib.md5(b"demo").hexdigest())
    with pytest.raises(ValueError):
        ZoteroAttachments._unpack(archive.getvalue(), prop, None, None)


@pytest.mark.parametrize("name", ["sources/../raw/file.md", r"sources\..\file.md", "sources/file:stream.md", "sources/NUL.md"])
def test_reject_ambiguous_names(cfg, name):
    with pytest.raises(ValueError):
        wiki_path(Path(cfg["wiki_root"]), name, "sources")


def test_reports_and_source_previews_reject_other_directories_before_request(cfg):
    root = wiki_root(cfg)
    bindings = Bindings(ZoteroItems(root, ZoteroClient(cfg["zotero"])))
    sync = ItemPropertySync(bindings)
    with patch("researcher.extensions.zotero.client.open_service") as request:
        assert not bindings.audit(report="sources/wrong.md")["success"]
        assert not sync.pull(source_file="reports/wrong.md")["success"]
        assert not sync.push(source_file="../wrong.md")["success"]
        request.assert_not_called()
    assert download.destination(wiki_root(cfg), "raw/../sources/wrong.md") is None


def test_hardlinked_source_blocks_reads_previews_and_full_scan(cfg, tmp_path):
    root = wiki_root(cfg)
    bindings = Bindings(ZoteroItems(root, ZoteroClient(cfg["zotero"])))
    sync = ItemPropertySync(bindings)
    outside = tmp_path / "outside.md"
    outside.write_text("private", encoding="utf-8")
    (root / "sources" / "page.md").hardlink_to(outside)
    lint = validation.lint(root)
    assert lint["success"] is False and lint["errors"][0]["code"] == "invalid-path"
    for invoke in (lambda: query.list_sources(root), lambda: query.get(root, "source.page"),
                   lambda: sync.pull(source_file="sources/page.md"),
                   lambda: sync.push(source_file="sources/page.md"),
                   lambda: bindings.audit()):
        with pytest.raises(ValueError, match="硬链接"):
            invoke()
    assert outside.read_text(encoding="utf-8") == "private"


def test_block_linked_ancestors_without_following_them(cfg, monkeypatch):
    root = wiki_root(cfg)
    original = Path.lstat

    def junction(path, *args, **kwargs):
        if path.name == "raw":
            return SimpleNamespace(st_mode=stat.S_IFDIR, st_reparse_tag=0xA0000003)
        assert path.parent.name != "raw"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", junction)
    assert download.destination(wiki_root(cfg), "raw/file.pdf") is None
    assert not validation._link_target_exists(root, "sources/page.md", "../raw/file.pdf", set(), wikilink=False)


def test_raw_reference_and_markdown_links(cfg, tmp_path):
    root = wiki_root(cfg)
    page = root / "sources" / "page.md"
    page.write_text("---\nid: source.page\nzotero_item_key: ABCDEFGH\nraw_path: raw/file.txt\n---\n", encoding="utf-8")
    file = root / "raw" / "file.txt"
    file.write_text("private", encoding="utf-8")
    assert validation._link_target_exists(root, "sources/page.md", "../raw/file.txt", set(), wikilink=False)
    (tmp_path / "outside.txt").hardlink_to(file)
    for link in ("../../outside.txt", "..%2F..%2Foutside.txt", "../raw/file.txt", "file:///outside.txt"):
        assert not validation._link_target_exists(root, "sources/page.md", link, set(), wikilink=False)
    with pytest.raises(ValueError, match="硬链接"):
        summarizer = Summarizer(cfg)
        summarizer._bound_source_abstract(summarizer._unique_source("ABCDEFGH"))


def test_validate_checks_root_and_comparison_wiki(cfg, tmp_path):
    source = tmp_path / "comparison"
    source.mkdir()
    page = source / "demo.md"
    page.write_text("demo", encoding="utf-8")
    root = wiki_root(cfg)
    assert validation.validate(root, str(source))["source_file_missing"] == ["demo.md"]
    (tmp_path / "other.md").hardlink_to(page)
    with pytest.raises(ValueError, match="硬链接"):
        validation.validate(root, str(source))


def test_oversized_file_transfer_leaves_targets_untouched(cfg, tmp_path):
    dav = WebDAV(cfg["webdav"])
    attachment = ZoteroAttachments(wiki_root(cfg), ZoteroClient(cfg["zotero"]), dav)
    upload = tmp_path / "demo.txt"
    upload.write_bytes(b"long")
    dest = Path(cfg["wiki_root"]) / "raw" / "demo.txt"
    dest.write_bytes(b"old")
    with patch("researcher.download.MAX_ATTACHMENT", 3):
        with (
            patch("researcher.extensions.webdav.open_service") as request,
            patch("researcher.extensions.zotero.client.open_service") as zotero,
        ):
            assert not dav.upload(str(upload))["success"]
            assert not attachment.upload(str(upload), attachment_key="ABCDEFGH", yes=True)["success"]
            request.assert_not_called()
            zotero.assert_not_called()
        response = io.BytesIO(b"longer")
        with patch("urllib.request.OpenerDirector.open", return_value=response):
            assert not download_url(wiki_root(cfg), "https://publisher.example/demo", "raw/demo.txt", timeout=10)["success"]
        assert dest.read_bytes() == b"old"


def test_incomplete_download_never_overwrites(cfg):
    responses = [io.BytesIO(b"text") for _ in range(3)]
    for response in responses:
        response.headers = {"Content-Length": "8"}
    with patch("urllib.request.OpenerDirector.open", side_effect=responses), patch("time.sleep"):
        assert not download_url(wiki_root(cfg), "https://publisher.example/demo", "raw/demo.txt", timeout=10)["success"]
    assert not (Path(cfg["wiki_root"]) / "raw" / "demo.txt").exists()
