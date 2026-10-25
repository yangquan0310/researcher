import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(ROOT / "src")))

from scripts.manage.interoperability import InteroperabilityManager
from scripts.manage.manager import WikiSourceManager


def item(key, *, title="Example paper", doi="10.1234/example", authors=None, tags=None, collections=None, version=7):
    return {
        "key": key,
        "version": version,
        "data": {
            "key": key,
            "itemType": "journalArticle",
            "title": title,
            "DOI": doi,
            "date": "2019",
            "creators": authors or [
                {"creatorType": "author", "firstName": "Gerd T.", "lastName": "Waldhauser"},
                {"creatorType": "author", "firstName": "Mikael", "lastName": "Johansson"},
            ],
            "publicationTitle": "Journal of Examples",
            "volume": "4",
            "issue": "2",
            "pages": "10-20",
            "tags": tags or [],
            "collections": collections or [],
        },
    }


class ManageRemoveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manager = WikiSourceManager({"wiki_root": str(self.root)})
        for name in ("sources", "syntheses", "concepts", "entities", "reports", "raw"):
            (self.root / name).mkdir(exist_ok=True)
        (self.root / "AGENTS.md").write_text("# Wiki\n", encoding="utf-8")
        self.interop = InteroperabilityManager(self.manager)
        self.keep_key = "ABCDEFGH"
        self.remove_key = "IJKLMNOP"
        self.keep = item(self.keep_key)
        self.remove = item(
            self.remove_key,
            authors=[
                {"creatorType": "author", "firstName": "G. T.", "lastName": "Waldhauser"},
                {"creatorType": "author", "firstName": "M.", "lastName": "Johansson"},
            ],
        )
        records = {self.keep_key: self.keep, self.remove_key: self.remove}
        self.manager.zotero_item = Mock(side_effect=lambda key, strict=False: records.get(key))
        self.manager.zotero_web_get = Mock(return_value=[])
        self.manager.zotero_web_delete = Mock(return_value={"status": 204})

    def test_dry_run_previews_duplicate_without_deleting(self):
        result = self.interop.remove(self.keep_key, self.remove_key, dry_run=True)

        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["items"][0]["identity"]["doi"], "10.1234/example")
        self.manager.zotero_web_delete.assert_not_called()

    def test_requires_exact_strong_identity(self):
        self.remove["data"]["DOI"] = "10.1234/different"

        result = self.interop.remove(self.keep_key, self.remove_key, dry_run=True)

        self.assertFalse(result["success"])
        self.assertIn("doi", {row["field"] for row in result["conflicts"][0]["evidence"]})
        self.manager.zotero_web_delete.assert_not_called()

    def test_blocks_author_identity_mismatch(self):
        self.remove["data"]["creators"][0]["lastName"] = "Other"

        result = self.interop.remove(self.keep_key, self.remove_key, dry_run=True)

        self.assertFalse(result["success"])
        self.assertIn("creators", {row["field"] for row in result["conflicts"][0]["evidence"]})

    def test_blocks_deleting_more_detailed_creator_names(self):
        self.keep["data"]["creators"][0]["firstName"] = "G. T."
        self.remove["data"]["creators"][0]["firstName"] = "Gerd T."

        result = self.interop.remove(self.keep_key, self.remove_key, dry_run=True)

        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "remove-item-has-unmerged-metadata")

    def test_blocks_source_bound_item(self):
        (self.root / "sources" / "duplicate.md").write_text(
            f"---\ntitle: Duplicate\npageType: source\nid: source.duplicate\nzotero_item_key: {self.remove_key}\n---\n",
            encoding="utf-8",
        )

        result = self.interop.remove(self.keep_key, self.remove_key, dry_run=True)

        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "remove-item-has-source-binding")

    def test_blocks_item_with_children(self):
        self.manager.zotero_web_get.return_value = [{"key": "CHILD123", "data": {"itemType": "attachment"}}]

        result = self.interop.remove(self.keep_key, self.remove_key, dry_run=True)

        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "remove-item-has-children")

    def test_blocks_unique_tags_or_collections(self):
        self.remove["data"]["tags"] = [{"tag": "keep-this"}]

        result = self.interop.remove(self.keep_key, self.remove_key, dry_run=True)

        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "remove-item-has-unmerged-metadata")

    def test_delete_requires_confirmation_and_verifies_result(self):
        self.manager.zotero_item = Mock(side_effect=[self.keep, self.remove, self.keep, None])

        result = self.interop.remove(self.keep_key, self.remove_key, dry_run=False, yes=True)

        self.assertTrue(result["success"], result)
        self.assertFalse(result["dry_run"])
        self.manager.zotero_web_delete.assert_called_once_with(f"/items/{self.remove_key}", version=7)
        self.assertEqual(result["items"][0]["verification"], "deleted-and-keep-item-present")

    def test_delete_fails_if_removed_item_still_resolves(self):
        self.manager.zotero_item = Mock(side_effect=[self.keep, self.remove, self.keep, self.remove])

        result = self.interop.remove(self.keep_key, self.remove_key, dry_run=False, yes=True)

        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "delete-verification-failed")

    def test_delete_endpoint_uses_version_guard(self):
        manager = WikiSourceManager({
            "wiki_root": str(self.root),
            "zotero": {"library_id": "123", "api_key": "test-key"},
        })
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.status = 204
        response.headers = {"Last-Modified-Version": "9"}
        response.read.return_value = b""

        with patch("scripts.manage.manager.urllib.request.urlopen", return_value=response) as urlopen:
            result = manager.zotero_web_delete("/items/IJKLMNOP", version=7)

        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), "DELETE")
        self.assertEqual(request.get_header("If-unmodified-since-version"), "7")
        self.assertEqual(result["status"], 204)
        self.assertEqual(result["last_modified_version"], "9")


if __name__ == "__main__":
    unittest.main()
