import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from scripts.manage.manager import WikiSourceManager
from scripts.utils import frontmatter


class ItemPropertySyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manager = WikiSourceManager({"wiki_root": str(self.root)})
        self.source = self.root / "sources" / "example.md"
        self.source.parent.mkdir(parents=True)
        self.source.write_text(
            "---\ntitle: Old title\npageType: source\nid: source.example\n"
            "createdAt: 2026-10-18T10:00:00+08:00\nupdatedAt: 2026-10-18T10:00:00+08:00\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: review\nzotero_publication_title: Old Journal\nraw_path: raw/papers/example.pdf\n"
            "zotero_doi: 10.1234/old\n---\n\n## 一句话总结\n\n保持正文不变。\n",
            encoding="utf-8",
        )
        self.item = {
            "key": "ABCDEFGH", "version": 3,
            "data": {"key": "ABCDEFGH", "itemType": "journalArticle", "title": "New title", "publicationTitle": "Journal of Examples", "DOI": "10.1234/new", "ISSN": "", "url": "", "volume": "", "issue": "", "pages": "", "version": 3, "tags": []},
        }
        self.manager.zotero_web_get = Mock(return_value=self.item)
        self.manager.zotero_web_put = Mock(return_value={})
        self.manager.zotero_web_patch = Mock(return_value={})

    def test_zotero_web_patch_uses_version_guard_and_patch_method(self):
        manager = WikiSourceManager({
            "wiki_root": str(self.root),
            "zotero": {"library_id": "123", "api_key": "test-key"},
        })
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b""
        with patch("scripts.manage.manager.urllib.request.urlopen", return_value=response) as urlopen:
            result = manager.zotero_web_patch("/items/ABCDEFGH", {"volume": ""}, version=3)

        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), "PATCH")
        self.assertEqual(request.get_header("If-unmodified-since-version"), "3")
        self.assertEqual(request.data, b'{"volume": ""}')
        self.assertEqual(result, {})

    def test_pull_previews_mapped_fields_without_editing(self):
        original = self.source.read_text(encoding="utf-8")
        result = self.manager.pull(source_file="sources/example.md")
        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["items"][0]["changes"]["title"]["after"], "New title")
        self.assertEqual(result["items"][0]["changes"]["zotero_publication_title"]["after"], "Journal of Examples")
        self.assertEqual(result["items"][0]["changes"]["zotero_doi"]["after"], "10.1234/new")
        self.assertNotIn("zotero_type", result["items"][0]["changes"])
        self.assertEqual(self.source.read_text(encoding="utf-8"), original)

    def test_pull_writes_only_frontmatter_after_confirmation(self):
        result = self.manager.pull(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertTrue(result["success"])
        self.assertFalse(result["dry_run"])
        meta, body = frontmatter(self.source.read_text(encoding="utf-8"))
        self.assertEqual(meta["title"], "New title")
        self.assertEqual(meta["zotero_publication_title"], "Journal of Examples")
        self.assertEqual(meta["zotero_doi"], "10.1234/new")
        self.assertEqual(meta["zotero_type"], "review")
        self.assertEqual(meta["raw_path"], "raw/papers/example.pdf")
        self.assertIn("保持正文不变。", body)
        self.manager.zotero_web_put.assert_not_called()

    def test_pull_does_not_clear_source_when_zotero_field_is_empty(self):
        self.item["data"]["DOI"] = ""
        result = self.manager.pull(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "unresolved-empty-zotero-fields")
        meta, _ = frontmatter(self.source.read_text(encoding="utf-8"))
        self.assertEqual(meta["zotero_doi"], "10.1234/old")

    def test_push_previews_item_fields_without_writing(self):
        result = self.manager.push(source_file="sources/example.md")
        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["items"][0]["changes"]["title"]["after"], "Old title")
        self.assertEqual(result["items"][0]["changes"]["publicationTitle"]["after"], "Old Journal")
        self.assertEqual(result["items"][0]["changes"]["DOI"]["after"], "10.1234/old")
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_previews_explicit_field_clear(self):
        self.item["data"]["volume"] = "5"
        result = self.manager.push(source_file="sources/example.md", clear_fields=["zotero_volume"])
        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["items"][0]["clear_fields"], ["zotero_volume"])
        self.assertEqual(result["items"][0]["changes"]["volume"], {"before": "5", "after": None, "source_field": "zotero_volume"})
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_clears_explicit_field_and_verifies_readback(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_publication_title: Old Journal", "zotero_publication_title: Journal of Examples"), encoding="utf-8")
        self.item["data"]["volume"] = "5"
        self.item["data"]["title"] = "Old title"
        self.item["data"]["DOI"] = "10.1234/old"
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "version": 4, "volume": ""}}
        self.manager.zotero_web_get.side_effect = [self.item, updated]
        result = self.manager.push(source_file="sources/example.md", clear_fields=["zotero_volume"], yes=True, dry_run=False)
        self.assertTrue(result["success"])
        self.assertTrue(result["stats"]["written"])
        args, kwargs = self.manager.zotero_web_patch.call_args
        self.assertEqual(args[1], {"volume": ""})
        self.assertEqual(kwargs["version"], 3)

    def test_push_rejects_clearing_nonempty_source_field(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_volume: '5'\nzotero_doi:"), encoding="utf-8")
        result = self.manager.push(source_file="sources/example.md", clear_fields=["zotero_volume"])
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "clear-field-not-empty-in-source")
        self.manager.zotero_web_get.assert_not_called()

    def test_push_rejects_unmapped_clear_field(self):
        result = self.manager.push(source_file="sources/example.md", clear_fields=["zotero_item_key"])
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "unsupported-clear-field")
        self.manager.zotero_web_get.assert_not_called()

    def test_push_uses_version_and_verifies_readback(self):
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "title": "Old title", "publicationTitle": "Old Journal", "DOI": "10.1234/old", "version": 4}}
        self.manager.zotero_web_get.side_effect = [self.item, updated]
        result = self.manager.push(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertTrue(result["success"])
        self.assertTrue(result["stats"]["written"])
        args, kwargs = self.manager.zotero_web_patch.call_args
        self.assertEqual(args[0], "/items/ABCDEFGH")
        self.assertEqual(args[1]["title"], "Old title")
        self.assertEqual(args[1]["publicationTitle"], "Old Journal")
        self.assertEqual(args[1]["DOI"], "10.1234/old")
        self.assertEqual(kwargs["version"], 3)
        self.assertEqual(self.source.read_text(encoding="utf-8").count("保持正文不变。"), 1)

    def test_push_rejects_duplicate_source_binding_before_remote_read(self):
        (self.source.parent / "duplicate.md").write_text(self.source.read_text(encoding="utf-8"), encoding="utf-8")
        result = self.manager.push(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "source-binding-not-unique")
        self.manager.zotero_web_get.assert_not_called()

    def test_push_rejects_unsupported_item_field(self):
        del self.item["data"]["DOI"]
        result = self.manager.push(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "unsupported-zotero-fields")
        self.manager.zotero_web_patch.assert_not_called()

    def test_note_item_cannot_be_used_for_property_sync(self):
        self.item["data"]["itemType"] = "note"
        result = self.manager.pull(item_key="ABCDEFGH")
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-zotero-item")

    def test_child_item_cannot_be_used_for_property_sync(self):
        self.item["data"]["parentItem"] = "PARENT12"
        result = self.manager.push(item_key="ABCDEFGH", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-zotero-item")
        self.manager.zotero_web_patch.assert_not_called()

    def test_pull_rejects_invalid_remote_doi(self):
        self.item["data"]["DOI"] = "not-a-doi"
        result = self.manager.pull(item_key="ABCDEFGH", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-zotero-doi")
        self.assertIn("zotero_doi: 10.1234/old", self.source.read_text(encoding="utf-8"))

    def test_pull_preserves_one_issn_already_in_zotero_multivalue(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_issn: 0965-8211\nzotero_doi:"), encoding="utf-8")
        self.item["data"]["ISSN"] = "0965-8211, 1464-0686"
        result = self.manager.pull(item_key="ABCDEFGH")
        self.assertTrue(result["success"])
        self.assertNotIn("zotero_issn", result["items"][0]["changes"])

    def test_push_preserves_other_zotero_issn(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_issn: 0965-8211\nzotero_doi:"), encoding="utf-8")
        self.item["data"]["ISSN"] = "0965-8211, 1464-0686"
        result = self.manager.push(item_key="ABCDEFGH")
        self.assertTrue(result["success"])
        self.assertNotIn("ISSN", result["items"][0]["changes"])
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_blocks_loss_of_multivalue_issn(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_issn: 9999-9999\nzotero_doi:"), encoding="utf-8")
        self.item["data"]["ISSN"] = "0965-8211, 1464-0686"
        result = self.manager.push(item_key="ABCDEFGH", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "multivalue-issn-loss")
        self.manager.zotero_web_patch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
