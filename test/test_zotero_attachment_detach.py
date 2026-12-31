from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.main import build_parser, standard_manage_result
from researcher.manage.interoperability import InteroperabilityManager


ATTACHMENT_KEY = "YQ8ARD3C"
PARENT_KEY = "M5F7BPXU"


class FakeManager:
    def __init__(self, *, link_mode="imported_file", content_type="application/pdf"):
        client = SimpleNamespace(
            zotero_web_get=self._get,
            zotero_web_patch=self._patch,
        )
        self.zotero_items = SimpleNamespace(client=client, zotero_item=self._lookup)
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

    def _lookup(self, key, strict=False):
        return self.parent if key == PARENT_KEY else None

    def _patch(self, path, payload, version=None):
        self.patch_calls.append((path, payload, version))
        self.attachment["data"]["parentItem"] = payload["parentItem"]
        self.attachment["version"] += 1
        return {"success": True}


class ZoteroAttachmentDetachTests(unittest.TestCase):
    def setUp(self):
        self.manager = FakeManager()
        self.interop = InteroperabilityManager(self.manager)

    def test_dry_run_previews_verified_detach_without_writing(self):
        result = self.interop.detach(ATTACHMENT_KEY, PARENT_KEY)

        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["items"][0]["from_parent_item_key"], PARENT_KEY)
        self.assertIsNone(result["items"][0]["parent_item_key"])
        self.assertEqual(self.manager.patch_calls, [])

    def test_write_sets_parent_false_with_version_and_verifies_readback(self):
        result = self.interop.detach(ATTACHMENT_KEY, PARENT_KEY, dry_run=False, yes=True)

        self.assertTrue(result["success"])
        self.assertTrue(result["consistent"])
        self.assertEqual(self.manager.patch_calls, [(f"/items/{ATTACHMENT_KEY}", {"parentItem": False}, 7)])
        self.assertIs(self.manager.attachment["data"]["parentItem"], False)
        self.assertIsNone(result["items"][0]["verified_parent_item_key"])

    def test_wrong_current_parent_blocks_write(self):
        result = self.interop.detach(ATTACHMENT_KEY, "ABCD1234")

        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "attachment-parent-mismatch")
        self.assertEqual(self.manager.patch_calls, [])

    def test_rejects_non_file_attachment_modes(self):
        manager = FakeManager(link_mode="linked_url", content_type="text/html")
        result = InteroperabilityManager(manager).detach(ATTACHMENT_KEY, PARENT_KEY)

        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "unsupported-top-level-attachment")
        self.assertEqual(manager.patch_calls, [])

    def test_requires_explicit_confirmation_for_write(self):
        result = self.interop.detach(ATTACHMENT_KEY, PARENT_KEY, dry_run=False, yes=False)

        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "confirmation-required")
        self.assertEqual(self.manager.patch_calls, [])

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
