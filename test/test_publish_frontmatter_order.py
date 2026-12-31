import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.extensions.zotero.bindings import Bindings
from researcher.extensions.zotero.client import ZoteroClient
from researcher.extensions.zotero.items import ZoteroItems
from researcher.main import execute
from researcher.wiki.frontmatter import frontmatter


class PublishFrontmatterOrderTests(unittest.TestCase):
    def test_source_binding_fields_follow_required_order_and_preserve_body(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_path = root / "sources" / "paper.md"
            source_path.parent.mkdir(parents=True)
            body = "\n## 一句话总结\n\n原有正文保持不变。\n"
            source_path.write_text(
                "---\n"
                "title: Paper\n"
                "pageType: source\n"
                "id: source.paper\n"
                "createdAt: '2026-10-20T10:00:00+08:00'\n"
                "updatedAt: '2026-10-20T10:00:00+08:00'\n"
                "zotero_type: paper\n"
                "zotero_doi: 10.1234/example\n"
                "---\n"
                + body,
                encoding="utf-8",
            )
            bindings = Bindings(ZoteroItems(root, ZoteroClient({})))

            bindings._update_source(
                source_path,
                {"zotero_item_key": "ABCDEFGH", "zotero_type": "paper"},
            )

            updated = source_path.read_text(encoding="utf-8")
            metadata, updated_body = frontmatter(updated)
            self.assertEqual(
                list(metadata),
                [
                    "title",
                    "pageType",
                    "id",
                    "createdAt",
                    "updatedAt",
                    "zotero_item_key",
                    "zotero_type",
                    "zotero_doi",
                ],
            )
            self.assertEqual(metadata["zotero_item_key"], "ABCDEFGH")
            self.assertEqual(updated_body, body.lstrip("\n"))


@pytest.mark.parametrize("command", ["pull", "refresh"])
@pytest.mark.parametrize("eol,body", [
    (b"\n", b"\n\n  first line\nlast"),
    (b"\r\n", b"\r\n\r\n  first line\r\nlast\r\n"),
    (b"\n", b"\n\r\n  first line\nlast\r\n"),
    (b"\n", b"\n"),
], ids=["lf", "crlf", "mixed", "empty"])
def test_writes_preserve_body_bytes(tmp_path, command, eol, body):
    path = tmp_path / "sources" / "example.md"
    path.parent.mkdir()
    header = eol.join([
        b"---", b"title: Before", b"pageType: source", b"id: source.demo",
        b"zotero_item_key: ABCD1234", b"zotero_type: review", b"---",
    ])
    path.write_bytes(header + body)
    remote = {"key": "ABCD1234", "version": 1, "data": {"title": "After", "itemType": "journalArticle"}}
    with patch.object(ZoteroClient, "zotero_web_get", return_value=remote) as fetch:
        code, result = execute(
            ["manage", command, "--source-file", "sources/example.md", "--yes"],
            cfg={"manage": {"wiki_root": str(tmp_path)}},
        )
    assert code == 0 and result["success"], result
    fetch.assert_called_once_with("/items/ABCD1234")
    assert frontmatter(path.read_text(encoding="utf-8"))[0]["title"] == "After"
    assert path.read_bytes().split(b"---", 2)[2] == body


@pytest.mark.parametrize("command", ["pull", "refresh", "push"])
@pytest.mark.parametrize("marker", [b"--- # end YAML", b"----", b"---text"])
@pytest.mark.parametrize("eol", [b"\n", b"\r\n"], ids=["lf", "crlf"])
def test_ambiguous_yaml_end_rejects_later_horizontal_rule(tmp_path, command, marker, eol):
    path = tmp_path / "sources" / "example.md"
    path.parent.mkdir()
    original = eol.join([
        b"---", b"title: Before", b"pageType: source", b"id: source.demo", b"zotero_item_key: ABCD1234",
        marker, b"", b"  First paragraph", b"", b"---", b"", b"Second paragraph", b"",
    ])
    path.write_bytes(original)
    remote = {"key": "ABCD1234", "version": 1, "data": {"title": "After", "itemType": "journalArticle"}}
    with (
        patch.object(ZoteroClient, "zotero_web_get", return_value=remote) as fetch,
        patch.object(ZoteroClient, "zotero_web_patch") as update,
    ):
        code, result = execute(
            ["manage", command, "--source-file", "sources/example.md", "--yes"],
            cfg={"wiki_root": str(tmp_path)},
        )
        assert path.read_bytes() == original
        assert code == 1 and not result["success"], result
        assert result["errors"][0]["code"] == "invalid-source-yaml"
        fetch.assert_not_called()
        update.assert_not_called()


@pytest.mark.parametrize("command", ["pull", "refresh"])
@pytest.mark.parametrize("eol", [b"\n", b"\r\n"], ids=["lf", "crlf"])
def test_yaml_delimiter_whitespace_and_body_survive_updates(tmp_path, command, eol):
    path = tmp_path / "sources" / "example.md"
    path.parent.mkdir()
    prefix = b"\xef\xbb\xbf--- \t" + eol
    suffix = eol.join([b"--- \t", b"", b"  First paragraph", b"---", b"Second paragraph"])
    path.write_bytes(prefix + eol.join([
        b"title: Before", b"pageType: source", b"id: source.demo", b"zotero_item_key: ABCD1234", suffix,
    ]))
    remote = {"key": "ABCD1234", "version": 1, "data": {"title": "After", "itemType": "journalArticle"}}
    with patch.object(ZoteroClient, "zotero_web_get", return_value=remote) as fetch:
        code, result = execute(
            ["manage", command, "--source-file", "sources/example.md", "--yes"],
            cfg={"wiki_root": str(tmp_path)},
        )
    assert code == 0 and result["success"], result
    assert path.read_bytes().startswith(prefix) and path.read_bytes().endswith(suffix)
    assert frontmatter(path.read_text(encoding="utf-8-sig"))[0]["title"] == "After"
    fetch.assert_called_once_with("/items/ABCD1234")


def test_publish_previews_then_binds_the_readback_to_nested_source(tmp_path):
    source = "sources/nested/paper.md"
    path = tmp_path / source
    path.parent.mkdir(parents=True)
    original = (
        b"\xef\xbb\xbf---\ntitle: Example\npageType: source\nid: source.example\n"
        b"zotero_type: review\nzotero_doi: 10.1234/example\n---\n\n  body\r\n"
    )
    path.write_bytes(original)
    ris = tmp_path / "example.ris"
    ris.write_text("TY  - JOUR\nTI  - Example\nDO  - 10.1234/example\nER  -\n", encoding="utf-8")
    cfg = {"wiki_root": str(tmp_path)}
    argv = ["manage", "publish", "--source-file", source, "--ris", str(ris)]
    created = {"successful": {"0": {"key": "PUBL2345"}}}
    remote = {
        "key": "PUBL2345", "version": 1,
        "data": {"title": "Example", "itemType": "journalArticle", "DOI": "10.1234/example", "citationKey": "example"},
    }
    with (
        patch.object(ZoteroClient, "zotero_web_get", side_effect=[[], [], remote]) as fetch,
        patch.object(ZoteroClient, "zotero_web_post", return_value=created) as create,
    ):
        code, result = execute(argv, cfg=cfg)
        assert code == 0 and result["dry_run"], result
        payload = result["items"][0]["payload"]
        assert payload["DOI"] == "10.1234/example" and payload["itemType"] == "journalArticle"
        create.assert_not_called()
        assert path.read_bytes() == original
        code, result = execute([*argv, "--yes"], cfg=cfg)
        assert code == 0 and result["success"] and not result["dry_run"], result
        assert fetch.call_count == 3 and fetch.call_args.args == ("/items/PUBL2345",)
        create.assert_called_once_with("/items", [payload])
    meta, _ = frontmatter(path.read_text(encoding="utf-8-sig"))
    assert meta["zotero_item_key"] == "PUBL2345" and meta["zotero_citekey"] == "example"
    assert meta["zotero_type"] == "review"
    assert path.read_bytes().startswith(b"\xef\xbb\xbf---\n")
    assert path.read_bytes().split(b"---", 2)[2] == original.split(b"---", 2)[2]


if __name__ == "__main__":
    unittest.main()
