from __future__ import annotations

import copy
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(ROOT / "src")))

from researcher.extensions.zotero.bindings import Bindings
from researcher.extensions.zotero.items import ZoteroItems


class FakeItems(ZoteroItems):
    def __init__(self):
        client = SimpleNamespace(
            zotero_web_get=self._get,
            zotero_web_patch=self._patch,
            zotero_web_delete=self._delete,
        )
        super().__init__(Path("unused"), client)
        self.bindings = Bindings(self)
        self.bindings.binding_sources = lambda: list(self.bound)
        self.records = {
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

    def zotero_item(self, key, strict=False):
        item = self.records.get(key)
        return copy.deepcopy(item) if item else None

    def _get(self, path):
        if path.endswith("/children"):
            key = path.split("/")[-2]
            return copy.deepcopy(self.children.get(key, []))
        if path == "/deleted?since=0":
            return {"items": list(self.deleted_items)}
        if path.startswith("/items/") and path.count("/") == 2:
            key = path.rsplit("/", 1)[-1]
            return copy.deepcopy(self.records[key])
        if path.startswith("/items?itemKey="):
            key = path.split("=", 1)[1]
            return [copy.deepcopy(self.records[key])] if key in self.records else []
        raise AssertionError(path)

    def _patch(self, path, payload, version):
        key = path.rsplit("/", 1)[-1]
        self.patches.append((key, copy.deepcopy(payload), version))
        self.records[key]["data"].update(copy.deepcopy(payload))
        self.records[key]["version"] += 1
        self.records[key]["data"]["version"] = self.records[key]["version"]

    def _delete(self, path, version):
        key = path.rsplit("/", 1)[-1]
        self.deleted.append((key, version))
        self.records.pop(key)
        self.deleted_items.append(key)


class ZoteroMergeTests(unittest.TestCase):
    def test_preview_requires_resolution_for_conflicting_url(self):
        items = FakeItems()
        result = items.merge("KEEP0001", "REMOVE01", bindings=items.bindings)
        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["evidence"]["fields"][0]["field"], "url")
        self.assertEqual(items.patches, [])
        self.assertIn("REMOVE01", items.records)

    def test_preview_shows_safe_merged_payload_without_writes(self):
        items = FakeItems()
        result = items.merge(
            "KEEP0001", "REMOVE01", bindings=items.bindings, prefer_keep_fields=["url"]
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
        self.assertEqual(items.patches, [])
        self.assertIn("REMOVE01", items.records)

    def test_confirmed_merge_patches_then_version_deletes_and_verifies(self):
        items = FakeItems()
        result = items.merge(
            "KEEP0001", "REMOVE01", bindings=items.bindings, prefer_keep_fields=["url"], dry_run=False, yes=True
        )
        self.assertTrue(result["success"])
        self.assertFalse(result["dry_run"])
        self.assertEqual(items.patches[0][0], "KEEP0001")
        self.assertEqual(items.patches[0][2], 7)
        self.assertEqual(items.deleted, [("REMOVE01", 7)])
        self.assertTrue(result["items"][0]["verified_merged"])
        self.assertTrue(result["items"][0]["verified_deleted"])

    def test_merge_readback_requires_same_top_level_item_before_deletion(self):
        for field, outer, inner in (
            ("key", {"key": "OTHER234"}, {"key": "OTHER234", "itemType": "note"}),
            ("key", {"key": "OTHER234"}, {}),
            ("key", {}, {"key": "OTHER234"}),
            ("itemType", {}, {"itemType": "note"}),
            ("itemType", {}, {"itemType": "book"}),
            ("parentItem", {}, {"parentItem": "OTHER234"}),
            ("deleted", {}, {"deleted": True}),
        ):
            with self.subTest(outer=outer, inner=inner):
                items = FakeItems()
                calls = []

                def fetch(path):
                    calls.append(path)
                    record = items._get(path)
                    if path == "/items/KEEP0001":
                        record.update(outer)
                        record["data"].update(inner)
                    return record

                items.client.zotero_web_get = fetch
                result = items.merge(
                    "KEEP0001", "REMOVE01", bindings=items.bindings, prefer_keep_fields=["url"],
                    dry_run=False, yes=True,
                )
                self.assertEqual(items.deleted, [])
                self.assertIn("REMOVE01", items.records)
                self.assertEqual(calls, ["/items/REMOVE01/children", "/items/KEEP0001"])
                self.assertEqual(len(items.patches), 1)
                self.assertFalse(result["success"])
                self.assertEqual(result["errors"][0]["code"], "merge-readback-mismatch")
                self.assertIn(field, result["items"][0]["mismatch_fields"])
                self.assertFalse(result["items"][0]["remove_deleted"])

    def test_merge_requires_both_valid_versions_before_writes(self):
        for key in ("KEEP0001", "REMOVE01"):
            with self.subTest(key=key):
                items = FakeItems()
                items.records[key]["version"] = 0
                result = items.merge(
                    "KEEP0001", "REMOVE01", bindings=items.bindings, prefer_keep_fields=["url"],
                    dry_run=False, yes=True,
                )
                self.assertEqual(items.patches, [])
                self.assertEqual(items.deleted, [])
                self.assertFalse(result["success"])
                expected = "missing-keep-version" if key == "KEEP0001" else "missing-remove-version"
                self.assertEqual(result["errors"][0]["code"], expected)

    def test_identifier_conflict_blocks(self):
        items = FakeItems()
        items.records["REMOVE01"]["data"]["DOI"] = "10.9999/other"
        result = items.merge("KEEP0001", "REMOVE01", bindings=items.bindings, prefer_keep_fields=["url"])
        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "strong-identifier-mismatch")

    def test_children_and_source_binding_block(self):
        items = FakeItems()
        items.children["REMOVE01"] = [{"key": "ATTACH01", "data": {"itemType": "attachment"}}]
        result = items.merge("KEEP0001", "REMOVE01", bindings=items.bindings, prefer_keep_fields=["url"])
        self.assertEqual(result["conflicts"][0]["issue"], "merge-item-has-children")

        items = FakeItems()
        items.bound = [{"zotero_item_key": "REMOVE01", "file": "sources/duplicate.md"}]
        result = items.merge("KEEP0001", "REMOVE01", bindings=items.bindings, prefer_keep_fields=["url"])
        self.assertEqual(result["conflicts"][0]["issue"], "merge-item-still-source-bound")


if __name__ == "__main__":
    unittest.main()
