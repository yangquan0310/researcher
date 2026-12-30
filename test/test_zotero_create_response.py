from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from researcher.manage.manager import WikiSourceManager


class ZoteroCreateResponseTests(unittest.TestCase):
    def make_manager(self):
        manager = WikiSourceManager({"wiki_root": str(ROOT)})
        manager.zotero_web_post = MagicMock()
        return manager

    def test_single_item_success_mapping_returns_key(self):
        manager = self.make_manager()
        response = {"success": {"0": "ABCD2345"}, "unchanged": {}, "failed": {}}
        manager.zotero_web_post.return_value = response

        result = manager.zotero_create_item({"itemType": "book"})

        self.assertEqual(result["key"], "ABCD2345")
        self.assertEqual(result["response"], response)

    def test_batch_success_mapping_accepts_saved_object(self):
        manager = self.make_manager()
        response = {"successful": {"0": {"key": "EFGH2345"}}, "failed": {}}
        manager.zotero_web_post.return_value = response

        self.assertEqual(manager.zotero_create_item({})["key"], "EFGH2345")

    def test_failed_result_exposes_zotero_diagnostic(self):
        manager = self.make_manager()
        manager.zotero_web_post.return_value = {
            "success": {},
            "failed": {"0": {"code": 400, "message": "Invalid field"}},
        }

        with self.assertRaisesRegex(RuntimeError, "Invalid field"):
            manager.zotero_create_item({})

    def test_rejects_malformed_key(self):
        manager = self.make_manager()
        manager.zotero_web_post.return_value = {"success": {"0": "not-a-key"}}

        with self.assertRaisesRegex(RuntimeError, "no item key"):
            manager.zotero_create_item({})


if __name__ == "__main__":
    unittest.main()
