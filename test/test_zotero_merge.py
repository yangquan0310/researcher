from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from researcher.manage.interoperability import InteroperabilityManager


class FakeManager:
    def __init__(self):
        client = SimpleNamespace(
            zotero_web_get=self._get,
            zotero_web_patch=self._patch,
            zotero_web_delete=self._delete,
        )
        self.zotero_items = SimpleNamespace(client=client, zotero_item=self._lookup)
        self.items = {
            "KEEP0001": self.item("KEEP0001", {
                "title": "A discounting framework for choice with delayed and probabilistic rewards",
                "date": "2004 Sep",
                "url": "https://pubmed.ncbi.nlm.nih.gov/15367080/",
                "creators": [{"creatorType": "author", "firstName": "L.", "lastName": "Green"}],
                "abstractNote": "Verified abstract",
                "extra": "PMID: 15367080\ntitleTranslation: 延迟与概率奖励",
                "tags": [{"tag": "research"}],
                "collections": ["COLL0001"],
                "relations": {"dc:relation": ["https://example.org/a"]},
            }),
            "REMOVE01": self.item("REMOVE01", {
                "title": "A Discounting Framework for Choice With Delayed and Probabilistic Rewards.",
                "date": "2004",
                "url": "https://doi.org/10.1037/0033-2909.130.5.769",
                "creators": [{"creatorType": "author", "firstName": "Leonard", "lastName": "Green"}],
                "abstractNote": "",
                "extra": "Imported from Crossref",
                "tags": [{"tag": "review"}],
                "collections": ["COLL0002"],
                "relations": {"dc:relation": ["https://example.org/b"]},
            }),
        }
        self.children = {"REMOVE01": []}
        self.bound = []
        self.deleted = []
        self.deleted_items = []
        self.patches = []

    @staticmethod
    def item(key, fields):
        data = {
            "key": key,
            "itemType": "journalArticle",
            "DOI": "10.1037/0033-2909.130.5.769",
            "issue": "5",
            "pages": "769-792",
            "publicationTitle": "Psychological Bulletin",
            "version": 7,
        }
        data.update(fields)
        return {"key": key, "version": 7, "data": data}

    def _lookup(self, key, strict=False):
        item = self.items.get(key)
        return copy.deepcopy(item) if item else None

    def _get(self, path):
        if path.endswith("/children"):
            key = path.split("/")[-2]
            return copy.deepcopy(self.children.get(key, []))
        if path == "/deleted?since=0":
            return {"items": list(self.deleted_items)}
        if path.startswith("/items/") and path.count("/") == 2:
            key = path.rsplit("/", 1)[-1]
            return copy.deepcopy(self.items[key])
        if path.startswith("/items?itemKey="):
            key = path.split("=", 1)[1]
            return [copy.deepcopy(self.items[key])] if key in self.items else []
        raise AssertionError(path)

    def binding_sources(self):
        return list(self.bound)

    def _patch(self, path, payload, version):
        key = path.rsplit("/", 1)[-1]
        self.patches.append((key, copy.deepcopy(payload), version))
        self.items[key]["data"].update(copy.deepcopy(payload))
        self.items[key]["version"] += 1
        self.items[key]["data"]["version"] = self.items[key]["version"]

    def _delete(self, path, version):
        key = path.rsplit("/", 1)[-1]
        self.deleted.append((key, version))
        self.items.pop(key)
        self.deleted_items.append(key)


class TestInteroperabilityManager(InteroperabilityManager):
    __test__ = False  # 仅用于替代测试数据源，实际测试在 ZoteroMergeTests 中。

    def binding_sources(self):
        return list(self.m.bound)


class ZoteroMergeTests(unittest.TestCase):
    def test_preview_requires_resolution_for_conflicting_url(self):
        manager = FakeManager()
        result = TestInteroperabilityManager(manager).merge("KEEP0001", "REMOVE01")
        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["evidence"]["fields"][0]["field"], "url")
        self.assertEqual(manager.patches, [])
        self.assertIn("REMOVE01", manager.items)

    def test_preview_shows_safe_merged_payload_without_writes(self):
        manager = FakeManager()
        result = TestInteroperabilityManager(manager).merge(
            "KEEP0001", "REMOVE01", prefer_keep_fields=["url"]
        )
        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        plan = result["items"][0]
        self.assertEqual(plan["patch"]["creators"][0]["firstName"], "Leonard")
        self.assertNotIn("date", plan["patch"])
        self.assertIn("Imported from Crossref", plan["patch"]["extra"])
        self.assertEqual({row["tag"] for row in plan["patch"]["tags"]}, {"research", "review"})
        self.assertEqual(plan["patch"]["collections"], ["COLL0001", "COLL0002"])
        self.assertEqual(set(plan["patch"]["relations"]["dc:relation"]), {"https://example.org/a", "https://example.org/b"})
        self.assertEqual(manager.patches, [])
        self.assertIn("REMOVE01", manager.items)

    def test_confirmed_merge_patches_then_version_deletes_and_verifies(self):
        manager = FakeManager()
        result = TestInteroperabilityManager(manager).merge(
            "KEEP0001", "REMOVE01", prefer_keep_fields=["url"], dry_run=False, yes=True
        )
        self.assertTrue(result["success"])
        self.assertFalse(result["dry_run"])
        self.assertEqual(manager.patches[0][0], "KEEP0001")
        self.assertEqual(manager.patches[0][2], 7)
        self.assertEqual(manager.deleted, [("REMOVE01", 7)])
        self.assertTrue(result["items"][0]["verified_merged"])
        self.assertTrue(result["items"][0]["verified_deleted"])

    def test_identifier_conflict_blocks(self):
        manager = FakeManager()
        manager.items["REMOVE01"]["data"]["DOI"] = "10.9999/other"
        result = TestInteroperabilityManager(manager).merge("KEEP0001", "REMOVE01", prefer_keep_fields=["url"])
        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "strong-identifier-mismatch")

    def test_children_and_source_binding_block(self):
        manager = FakeManager()
        manager.children["REMOVE01"] = [{"key": "ATTACH01", "data": {"itemType": "attachment"}}]
        result = TestInteroperabilityManager(manager).merge("KEEP0001", "REMOVE01", prefer_keep_fields=["url"])
        self.assertEqual(result["conflicts"][0]["issue"], "merge-item-has-children")

        manager = FakeManager()
        manager.bound = [{"zotero_item_key": "REMOVE01", "file": "sources/duplicate.md"}]
        result = TestInteroperabilityManager(manager).merge("KEEP0001", "REMOVE01", prefer_keep_fields=["url"])
        self.assertEqual(result["conflicts"][0]["issue"], "merge-item-still-source-bound")


if __name__ == "__main__":
    unittest.main()
