from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from researcher.manage.interoperability import InteroperabilityManager
from researcher.manage.manager import WikiSourceManager


class FakeManager:
    def __init__(self):
        self.sources_dir = Path("sources")
        self.items = {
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
        row = self.items.get(key)
        if not row:
            return None
        data = row["data"]
        return {"key": key, "version": row["version"], "data": data}

    def zotero_web_get(self, path):
        if path.endswith("/children"):
            return self.children
        if path == "/deleted?since=0":
            return {"items": self.deleted_items}
        if path.startswith("/items?"):
            return self.active
        raise AssertionError(path)

    def zotero_inventory(self):
        rows = [self.zotero_item(key) for key in self.items]
        return rows, {"zotero_total": len(rows)}

    def binding_sources(self):
        return self.bound

    def zotero_web_delete(self, path, version):
        self.deleted.append((path, version))
        self.deleted_items = ["REMOVE01"]

    def files(self, _directory):
        return []

    def rel(self, path):
        return str(path)


class ZoteroDuplicateTests(unittest.TestCase):
    def test_preview_requires_identical_metadata_and_shared_strong_id(self):
        manager = FakeManager()
        tool = InteroperabilityManager(manager)
        result = tool.remove("KEEP0001", "REMOVE01")
        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(manager.deleted, [])

    def test_different_metadata_blocks(self):
        manager = FakeManager()
        manager.items["REMOVE01"] = manager.record("REMOVE01", title="Different title")
        result = InteroperabilityManager(manager).remove("KEEP0001", "REMOVE01")
        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "editable-fields-differ")

    def test_child_or_source_binding_blocks(self):
        manager = FakeManager()
        manager.children = [{"key": "CHILD000"}]
        result = InteroperabilityManager(manager).remove("KEEP0001", "REMOVE01")
        self.assertEqual(result["conflicts"][0]["issue"], "remove-item-has-children")

        manager = FakeManager()
        manager.bound = [{"zotero_item_key": "REMOVE01", "file": "sources/duplicate.md"}]
        tool = InteroperabilityManager(manager)
        tool.binding_sources = lambda: manager.bound
        result = tool.remove("KEEP0001", "REMOVE01")
        self.assertEqual(result["conflicts"][0]["issue"], "remove-item-still-source-bound")

    def test_explicit_write_uses_version_and_verifies_trash(self):
        manager = FakeManager()
        result = InteroperabilityManager(manager).remove("KEEP0001", "REMOVE01", dry_run=False, yes=True)
        self.assertTrue(result["success"])
        self.assertEqual(manager.deleted, [("/items/REMOVE01", 7)])
        self.assertTrue(result["items"][0]["verified_deleted"])

    def test_missing_shared_identifier_blocks(self):
        manager = FakeManager()
        manager.items["REMOVE01"] = manager.record("REMOVE01", DOI="10.9999/other")
        result = InteroperabilityManager(manager).remove("KEEP0001", "REMOVE01")
        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "no-shared-strong-identifier")

    def test_delete_request_is_version_conditional(self):
        manager = WikiSourceManager({"wiki_root": str(ROOT)})
        manager.zotero_web_base = lambda: "https://api.zotero.org/users/1"
        manager.zotero_api_key = "test-key"
        response = MagicMock()
        response.status = 204
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        with patch("researcher.manage.manager.open_service", return_value=response) as open_request:
            manager.zotero_web_delete("/items/REMOVE01", 17)
        request = open_request.call_args.args[0]
        self.assertEqual(request.get_method(), "DELETE")
        self.assertEqual(request.get_header("If-unmodified-since-version"), "17")
        with self.assertRaises(RuntimeError):
            manager.zotero_web_delete("/items/REMOVE01", None)


if __name__ == "__main__":
    unittest.main()
