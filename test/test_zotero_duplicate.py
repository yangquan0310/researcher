from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(ROOT / "src")))

from researcher.extensions.zotero.bindings import Bindings
from researcher.extensions.zotero.client import ZoteroClient
from researcher.extensions.zotero.items import ZoteroItems


class FakeItems(ZoteroItems):
    def __init__(self):
        client = SimpleNamespace(
            zotero_web_get=self._get,
            zotero_web_delete=self._delete,
        )
        super().__init__(Path("unused"), client)
        self.bindings = Bindings(self)
        self.bindings.binding_sources = lambda: list(self.bound)
        self.records = {
            "KEEP0001": self.record("KEEP0001"),
            "REMOVE01": self.record("REMOVE01"),
        }
        self.children = []
        self.bound = []
        self.deleted = []
        self.deleted_items = []
        self.active = []

    @staticmethod
    def record(key, **changes):
        data = {
            "itemType": "journalArticle",
            "title": "A duplicate article",
            "DOI": "10.1234/example",
            "creators": [{"creatorType": "author", "firstName": "A", "lastName": "Author"}],
            "tags": [],
            "collections": [],
            "relations": {},
        }
        data.update(changes)
        return {"key": key, "version": 7, "data": data}

    def zotero_item(self, key, strict=False):
        row = self.records.get(key)
        if not row:
            return None
        data = row["data"]
        return {"key": key, "version": row["version"], "data": data}

    def _get(self, path):
        if path.endswith("/children"):
            return self.children
        if path == "/deleted?since=0":
            return {"items": self.deleted_items}
        if path.startswith("/items?"):
            return self.active
        raise AssertionError(path)

    def _delete(self, path, version):
        self.deleted.append((path, version))
        self.deleted_items = ["REMOVE01"]


class ZoteroDuplicateTests(unittest.TestCase):
    def test_preview_requires_identical_metadata_and_shared_strong_id(self):
        items = FakeItems()
        result = items.remove("KEEP0001", "REMOVE01", bindings=items.bindings)
        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(items.deleted, [])

    def test_different_metadata_blocks(self):
        items = FakeItems()
        items.records["REMOVE01"] = items.record("REMOVE01", title="Different title")
        result = items.remove("KEEP0001", "REMOVE01", bindings=items.bindings)
        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "editable-fields-differ")

    def test_child_or_source_binding_blocks(self):
        items = FakeItems()
        items.children = [{"key": "CHILD000"}]
        result = items.remove("KEEP0001", "REMOVE01", bindings=items.bindings)
        self.assertEqual(result["conflicts"][0]["issue"], "remove-item-has-children")

        items = FakeItems()
        items.bound = [{"zotero_item_key": "REMOVE01", "file": "sources/duplicate.md"}]
        result = items.remove("KEEP0001", "REMOVE01", bindings=items.bindings)
        self.assertEqual(result["conflicts"][0]["issue"], "remove-item-still-source-bound")

    def test_explicit_write_uses_version_and_verifies_trash(self):
        items = FakeItems()
        result = items.remove("KEEP0001", "REMOVE01", bindings=items.bindings, dry_run=False, yes=True)
        self.assertTrue(result["success"])
        self.assertEqual(items.deleted, [("/items/REMOVE01", 7)])
        self.assertTrue(result["items"][0]["verified_deleted"])

    def test_missing_shared_identifier_blocks(self):
        items = FakeItems()
        items.records["REMOVE01"] = items.record("REMOVE01", DOI="10.9999/other")
        result = items.remove("KEEP0001", "REMOVE01", bindings=items.bindings)
        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "no-shared-strong-identifier")

    def test_delete_request_is_version_conditional(self):
        client = ZoteroClient({"library_id": "1", "api_key": "test-key"})
        response = MagicMock()
        response.status = 204
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        with patch("researcher.extensions.zotero.client.open_service", return_value=response) as open_request:
            client.zotero_web_delete("/items/REMOVE01", 17)
        request = open_request.call_args.args[0]
        self.assertEqual(request.get_method(), "DELETE")
        self.assertEqual(request.get_header("If-unmodified-since-version"), "17")
        with self.assertRaises(RuntimeError):
            client.zotero_web_delete("/items/REMOVE01", None)


if __name__ == "__main__":
    unittest.main()
