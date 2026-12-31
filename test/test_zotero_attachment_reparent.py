from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.main import build_parser, standard_manage_result
from researcher.extensions.zotero.items import ZoteroItems


ATTACHMENT_KEY = "YQ8ARD3C"
OLD_PARENT_KEY = "M5F7BPXU"
NEW_PARENT_KEY = "ABCD1234"


class FakeItems(ZoteroItems):
    def __init__(self):
        client = SimpleNamespace(
            zotero_web_get=self._get,
            zotero_web_patch=self._patch,
        )
        super().__init__(Path("unused"), client)
        self.attachment = {
            "key": ATTACHMENT_KEY,
            "version": 7,
            "data": {"itemType": "attachment", "title": "book.pdf", "parentItem": OLD_PARENT_KEY, "linkMode": "imported_file"},
        }
        self.parents = {
            OLD_PARENT_KEY: {"key": OLD_PARENT_KEY, "title": "Old edition", "data": {"itemType": "book"}},
            NEW_PARENT_KEY: {"key": NEW_PARENT_KEY, "title": "Correct edition", "data": {"itemType": "book"}},
        }
        self.patch_calls = []

    def _get(self, path):
        key = path.rsplit("/", 1)[-1]
        if key == ATTACHMENT_KEY:
            return self.attachment
        raise AssertionError(f"unexpected direct lookup: {path}")

    def zotero_item(self, key, strict=False):
        return self.parents.get(key)

    def _patch(self, path, payload, version=None):
        self.patch_calls.append((path, payload, version))
        self.attachment["data"]["parentItem"] = payload["parentItem"]
        self.attachment["version"] += 1
        return {"success": True}


class ZoteroAttachmentReparentTests(unittest.TestCase):
    def setUp(self):
        self.items = FakeItems()

    def test_dry_run_previews_verified_parent_change_without_writing(self):
        result = self.items.reparent(ATTACHMENT_KEY, OLD_PARENT_KEY, NEW_PARENT_KEY)

        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["items"][0]["from_parent_item_key"], OLD_PARENT_KEY)
        self.assertEqual(result["items"][0]["parent_item_key"], NEW_PARENT_KEY)
        self.assertEqual(self.items.patch_calls, [])

    def test_write_uses_attachment_version_and_verifies_readback(self):
        result = self.items.reparent(ATTACHMENT_KEY, OLD_PARENT_KEY, NEW_PARENT_KEY, dry_run=False, yes=True)

        self.assertTrue(result["success"])
        self.assertTrue(result["consistent"])
        self.assertEqual(self.items.patch_calls, [(f"/items/{ATTACHMENT_KEY}", {"parentItem": NEW_PARENT_KEY}, 7)])
        self.assertEqual(self.items.attachment["data"]["parentItem"], NEW_PARENT_KEY)
        self.assertEqual(result["items"][0]["verified_parent_item_key"], NEW_PARENT_KEY)

    def test_invalid_attachment_version_blocks_patch(self):
        self.items.attachment["version"] = 0
        result = self.items.reparent(ATTACHMENT_KEY, OLD_PARENT_KEY, NEW_PARENT_KEY, dry_run=False, yes=True)
        self.assertEqual(self.items.patch_calls, [])
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "attachment-version-missing")

    def test_wrong_current_parent_blocks_write(self):
        result = self.items.reparent(ATTACHMENT_KEY, NEW_PARENT_KEY, OLD_PARENT_KEY)

        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "attachment-parent-mismatch")
        self.assertEqual(self.items.patch_calls, [])

    def test_requires_explicit_confirmation_for_write(self):
        result = self.items.reparent(ATTACHMENT_KEY, OLD_PARENT_KEY, NEW_PARENT_KEY, dry_run=False, yes=False)

        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "confirmation-required")
        self.assertEqual(self.items.patch_calls, [])

    def test_rejects_non_distinct_or_invalid_keys(self):
        result = self.items.reparent(ATTACHMENT_KEY, OLD_PARENT_KEY, OLD_PARENT_KEY)

        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-item-keys")

    def test_cli_parser_exposes_single_verb_and_json_dry_run(self):
        args = build_parser().parse_args([
            "manage", "reparent", "--attachment-key", ATTACHMENT_KEY,
            "--from-parent-item-key", OLD_PARENT_KEY, "--parent-item-key", NEW_PARENT_KEY,
        ])

        self.assertEqual(args.manage_cmd, "reparent")
        envelope = standard_manage_result({"success": True, "action": "reparent"}, args)
        self.assertTrue(envelope["dry_run"])


if __name__ == "__main__":
    unittest.main()
