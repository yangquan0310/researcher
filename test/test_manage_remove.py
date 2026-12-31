import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(ROOT / "src")))

from researcher.extensions.zotero.bindings import Bindings
from researcher.extensions.zotero.client import ZoteroClient
from researcher.extensions.zotero.items import ZoteroItems
from researcher.main import execute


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
        self.client = Mock(spec=ZoteroClient)
        self.items = ZoteroItems(self.root, self.client)
        for name in ("sources", "syntheses", "concepts", "entities", "reports", "raw"):
            (self.root / name).mkdir(exist_ok=True)
        (self.root / "AGENTS.md").write_text("# Wiki\n", encoding="utf-8")
        self.bindings = Bindings(self.items)
        self.keep_key = "ABCDEFGH"
        self.remove_key = "IJKLMNOP"
        self.keep = item(self.keep_key)
        self.remove = item(self.remove_key)
        records = {self.keep_key: self.keep, self.remove_key: self.remove}
        self.items.zotero_item = Mock(side_effect=lambda key, strict=False: records.get(key))
        self.client.zotero_web_get = Mock(side_effect=lambda endpoint: {"items": [self.remove_key]} if endpoint.startswith("/deleted?") else [])
        self.client.zotero_web_delete = Mock(return_value={"status": 204})

    def test_dry_run_previews_duplicate_without_deleting(self):
        result = self.items.remove(self.keep_key, self.remove_key, bindings=self.bindings, dry_run=True)

        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["items"][0]["shared_identifiers"]["doi"], "10.1234/example")
        self.client.zotero_web_delete.assert_not_called()

    def test_requires_exact_strong_identity(self):
        self.remove["data"]["DOI"] = "10.1234/different"

        result = self.items.remove(self.keep_key, self.remove_key, bindings=self.bindings, dry_run=True)

        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "no-shared-strong-identifier")
        self.client.zotero_web_delete.assert_not_called()

    def test_blocks_author_identity_mismatch(self):
        self.remove["data"]["creators"][0]["lastName"] = "Other"

        result = self.items.remove(self.keep_key, self.remove_key, bindings=self.bindings, dry_run=True)

        self.assertFalse(result["success"])
        self.assertIn("creators", result["conflicts"][0]["evidence"]["fields"])

    def test_blocks_deleting_more_detailed_creator_names(self):
        self.keep["data"]["creators"][0]["firstName"] = "G. T."
        self.remove["data"]["creators"][0]["firstName"] = "Gerd T."

        result = self.items.remove(self.keep_key, self.remove_key, bindings=self.bindings, dry_run=True)

        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "editable-fields-differ")

    def test_blocks_source_bound_item(self):
        (self.root / "sources" / "duplicate.md").write_text(
            f"---\ntitle: Duplicate\npageType: source\nid: source.duplicate\nzotero_item_key: {self.remove_key}\n---\n",
            encoding="utf-8",
        )

        result = self.items.remove(self.keep_key, self.remove_key, bindings=self.bindings, dry_run=True)

        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "remove-item-still-source-bound")

    def test_cli_remove_and_merge_reject_nested_binding_before_writes(self):
        page = self.root / "sources" / "nested" / "duplicate.md"
        page.parent.mkdir()
        original = b"---\npageType: source\nid: source.duplicate\nzotero_item_key: IJKLMNOP\n---\n"
        page.write_bytes(original)
        for action in ("remove", "merge"):
            with (
                self.subTest(action=action),
                patch.object(ZoteroClient, "zotero_web_get", side_effect=[self.keep, self.remove, []]) as fetch,
                patch.object(ZoteroClient, "zotero_web_delete") as delete,
                patch.object(ZoteroClient, "zotero_web_patch") as update,
            ):
                code, result = execute([
                    "manage", action, "--keep-item-key", self.keep_key,
                    "--remove-item-key", self.remove_key, "--yes",
                ], cfg={"wiki_root": str(self.root)})
                self.assertEqual(code, 1)
                self.assertFalse(result["success"])
                conflict = result["conflicts"][0]
                self.assertEqual(conflict["issue"], f"{action}-item-still-source-bound")
                self.assertEqual(conflict["evidence"]["sources"], ["sources/nested/duplicate.md"])
                self.assertEqual(fetch.call_count, 3)
                delete.assert_not_called()
                update.assert_not_called()
                self.assertEqual(page.read_bytes(), original)

    def test_blocks_item_with_children(self):
        self.client.zotero_web_get.side_effect = None
        self.client.zotero_web_get.return_value = [{"key": "CHILD123", "data": {"itemType": "attachment"}}]

        result = self.items.remove(self.keep_key, self.remove_key, bindings=self.bindings, dry_run=True)

        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "remove-item-has-children")

    def test_blocks_unique_tags_or_collections(self):
        self.remove["data"]["tags"] = [{"tag": "keep-this"}]

        result = self.items.remove(self.keep_key, self.remove_key, bindings=self.bindings, dry_run=True)

        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "editable-fields-differ")

    def test_duplicate_operations_verify_both_records_when_no_patch_is_needed(self):
        for operation in (self.items.remove, self.items.merge):
            for record in (self.keep, self.remove):
                with self.subTest(action=operation.__name__, record=record["key"]):
                    self.client.reset_mock()
                    with patch.dict(record, key="OTHER234"):
                        result = operation(
                            self.keep_key, self.remove_key, bindings=self.bindings, dry_run=False, yes=True,
                        )
                    self.client.zotero_web_delete.assert_not_called()
                    self.client.zotero_web_patch.assert_not_called()
                    self.assertFalse(result["success"])

    def test_remove_rejects_invalid_version_before_delete(self):
        self.remove["version"] = 0
        result = self.items.remove(self.keep_key, self.remove_key, bindings=self.bindings, dry_run=False, yes=True)
        self.client.zotero_web_delete.assert_not_called()
        self.assertFalse(result["success"])

    def test_delete_requires_confirmation_and_verifies_result(self):
        result = self.items.remove(self.keep_key, self.remove_key, bindings=self.bindings, dry_run=False, yes=True)

        self.assertTrue(result["success"], result)
        self.assertFalse(result["dry_run"])
        self.client.zotero_web_delete.assert_called_once_with(f"/items/{self.remove_key}", 7)
        self.assertTrue(result["items"][0]["verified_deleted"])

    def test_delete_fails_if_removed_item_still_resolves(self):
        self.client.zotero_web_get = Mock(side_effect=lambda endpoint: [{"key": self.remove_key}] if endpoint.startswith("/items?itemKey=") else ({"items": []} if endpoint.startswith("/deleted?") else []))

        result = self.items.remove(self.keep_key, self.remove_key, bindings=self.bindings, dry_run=False, yes=True)

        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "duplicate-preflight-failed")

    def test_delete_endpoint_uses_version_guard(self):
        client = ZoteroClient({"library_id": "123", "api_key": "test-key"})
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.status = 204
        response.headers = {"Last-Modified-Version": "9"}
        response.read.return_value = b""

        with patch("researcher.extensions.zotero.client.open_service", return_value=response) as urlopen:
            result = client.zotero_web_delete("/items/IJKLMNOP", version=7)

        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), "DELETE")
        self.assertEqual(request.get_header("If-unmodified-since-version"), "7")
        self.assertEqual(result["status"], 204)


if __name__ == "__main__":
    unittest.main()
