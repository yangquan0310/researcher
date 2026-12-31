import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from researcher.extensions.zotero.client import ZoteroClient
from researcher.extensions.zotero.items import ZoteroItems


class FakeResponse:
    def __init__(self, payload, total):
        self.payload = payload
        self.headers = {"Total-Results": str(total)}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class ZoteroInventoryTopTests(unittest.TestCase):
    def setUp(self):
        client = ZoteroClient({
            "web_api_url": "https://api.zotero.org", "library_type": "users",
            "library_id": "123456", "api_key": "fake-key",
        })
        self.items = ZoteroItems(ROOT, client)

    def _assert_inventory_route(self, collection_key, expected_route):
        item = {
            "key": "ABCDEFGH",
            "version": 1,
            "data": {"itemType": "journalArticle", "title": "Test paper", "tags": []},
        }
        response = FakeResponse([item], 1)
        with patch("researcher.extensions.zotero.client.open_service", return_value=response) as urlopen:
            records, snapshot = self.items.zotero_inventory(collection_key=collection_key)

        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, f"https://api.zotero.org/users/123456{expected_route}?limit=100&start=0")
        self.assertEqual([row["key"] for row in records], ["ABCDEFGH"])
        self.assertEqual(snapshot["zotero_total"], 1)

    def test_full_inventory_uses_top_level_items_endpoint(self):
        self._assert_inventory_route(None, "/items/top")

    def test_collection_inventory_uses_top_level_items_endpoint(self):
        self._assert_inventory_route("COLLECT1", "/collections/COLLECT1/items/top")


if __name__ == "__main__":
    unittest.main()
