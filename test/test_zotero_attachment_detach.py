from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.main import build_parser, standard_manage_result
from researcher.extensions.zotero.items import ZoteroItems


ATTACHMENT_KEY = "YQ8ARD3C"
PARENT_KEY = "M5F7BPXU"


class FakeItems(ZoteroItems):
    def __init__(self, *, link_mode="imported_file", content_type="application/pdf"):
        client = SimpleNamespace(
            zotero_web_get=self._get,
            zotero_web_patch=self._patch,
        )
        super().__init__(Path("unused"), client)
        self.attachment = {
            "key": ATTACHMENT_KEY,
            "version": 7,
            "data": {
                "itemType": "attachment",
                "title": "old-edition.pdf",
                "parentItem": PARENT_KEY,
                "linkMode": link_mode,
                "contentType": content_type,
            },
        }
        self.parent = {"key": PARENT_KEY, "title": "Mismatched edition", "data": {"itemType": "book"}}
        self.patch_calls = []

    def _get(self, path):
        if path.endswith(ATTACHMENT_KEY):
            return self.attachment
        raise AssertionError(f"unexpected direct lookup: {path}")

    def zotero_item(self, key, strict=False):
        return self.parent if key == PARENT_KEY else None

    def _patch(self, path, payload, version=None):
        self.patch_calls.append((path, payload, version))
        self.attachment["data"]["parentItem"] = payload["parentItem"]
        self.attachment["version"] += 1
        return {"success": True}


class ZoteroAttachmentDetachTests(unittest.TestCase):
    def setUp(self):
        self.items = FakeItems()

    def test_dry_run_previews_verified_detach_without_writing(self):
        result = self.items.detach(ATTACHMENT_KEY, PARENT_KEY)

        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["items"][0]["from_parent_item_key"], PARENT_KEY)
        self.assertIsNone(result["items"][0]["parent_item_key"])
        self.assertEqual(self.items.patch_calls, [])

    def test_write_sets_parent_false_with_version_and_verifies_readback(self):
        result = self.items.detach(ATTACHMENT_KEY, PARENT_KEY, dry_run=False, yes=True)

        self.assertTrue(result["success"])
        self.assertTrue(result["consistent"])
        self.assertEqual(self.items.patch_calls, [(f"/items/{ATTACHMENT_KEY}", {"parentItem": False}, 7)])
        self.assertIs(self.items.attachment["data"]["parentItem"], False)
        self.assertIsNone(result["items"][0]["verified_parent_item_key"])

    def test_invalid_attachment_version_blocks_patch(self):
        self.items.attachment["version"] = 0
        result = self.items.detach(ATTACHMENT_KEY, PARENT_KEY, dry_run=False, yes=True)
        self.assertEqual(self.items.patch_calls, [])
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "attachment-version-missing")

    def test_detach_accepts_missing_parent_after_identity_check(self):
        updated = {"data": {"key": ATTACHMENT_KEY, "itemType": "attachment"}}
        self.items.client.zotero_web_get = Mock(side_effect=[self.items.attachment, updated])
        result = self.items.detach(ATTACHMENT_KEY, PARENT_KEY, dry_run=False, yes=True)
        self.assertTrue(result["success"])
        self.assertIsNone(result["items"][0]["verified_parent_item_key"])
        self.assertEqual(self.items.patch_calls, [(f"/items/{ATTACHMENT_KEY}", {"parentItem": False}, 7)])

    def test_detach_rejects_invalid_parent_on_readback(self):
        for value in (0, [], {}, "WRONG001"):
            with self.subTest(parent=value):
                items = FakeItems()
                updated = {"key": ATTACHMENT_KEY, "data": {"itemType": "attachment", "parentItem": value}}
                items.client.zotero_web_get = Mock(side_effect=[items.attachment, updated])
                result = items.detach(ATTACHMENT_KEY, PARENT_KEY, dry_run=False, yes=True)
                self.assertFalse(result["success"])
                self.assertEqual(result["errors"][0]["code"], "readback-mismatch")
                self.assertEqual(items.patch_calls, [(f"/items/{ATTACHMENT_KEY}", {"parentItem": False}, 7)])

    def test_wrong_current_parent_blocks_write(self):
        result = self.items.detach(ATTACHMENT_KEY, "ABCD1234")

        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "attachment-parent-mismatch")
        self.assertEqual(self.items.patch_calls, [])

    def test_rejects_non_file_attachment_modes(self):
        items = FakeItems(link_mode="linked_url", content_type="text/html")
        result = items.detach(ATTACHMENT_KEY, PARENT_KEY)

        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "unsupported-top-level-attachment")
        self.assertEqual(items.patch_calls, [])

    def test_requires_explicit_confirmation_for_write(self):
        result = self.items.detach(ATTACHMENT_KEY, PARENT_KEY, dry_run=False, yes=False)

        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "confirmation-required")
        self.assertEqual(self.items.patch_calls, [])

    def test_cli_parser_exposes_single_verb_and_json_dry_run(self):
        args = build_parser().parse_args([
            "manage", "detach", "--attachment-key", ATTACHMENT_KEY,
            "--from-parent-item-key", PARENT_KEY,
        ])

        self.assertEqual(args.manage_cmd, "detach")
        envelope = standard_manage_result({"success": True, "action": "detach"}, args)
        self.assertTrue(envelope["dry_run"])


if __name__ == "__main__":
    unittest.main()
