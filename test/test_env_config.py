from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scripts import utils


class EnvConfigTests(unittest.TestCase):
    def test_defaults_work_without_configuration_file(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.dict(os.environ, {"USERPROFILE": temp}, clear=True), patch.object(utils, "load_local_env", return_value={}):
                settings = utils.config()

        self.assertEqual(settings["zotero"]["web_api_url"], "https://api.zotero.org")
        self.assertEqual(settings["backup"]["enabled"], True)
        self.assertEqual(settings["webdav"]["zotero_path"], "zotero")

    def test_explicit_env_file_and_process_precedence(self):
        with tempfile.TemporaryDirectory() as temp:
            env_file = Path(temp) / ".env"
            env_file.write_text(
                "ZOTERO_USER_ID=12345\n"
                "ZOTERO_API_KEY=file-secret\n"
                "BACKUP_ENABLED=false\n"
                "BACKUP_EXCLUDE=raw/assets,raw/books\n"
                "ZOTERO_PULL_EXCLUDED_PARENT_TITLES=Addon Item,Other\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"ZOTERO_API_KEY": "process-secret", "USERPROFILE": temp}, clear=True):
                settings = utils.config(env_file)

        self.assertEqual(settings["zotero"]["library_id"], "12345")
        self.assertEqual(settings["zotero"]["api_key"], "process-secret")
        self.assertFalse(settings["backup"]["enabled"])
        self.assertEqual(settings["backup"]["exclude"], ["raw/assets", "raw/books"])
        self.assertEqual(settings["zotero"]["pull_excluded_parent_titles"], ["Addon Item", "Other"])

    def test_missing_explicit_file_is_visible(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"USERPROFILE": temp}, clear=True):
            with self.assertRaises(FileNotFoundError):
                utils.config(Path(temp) / "missing.env")

    def test_researcher_env_selects_file(self):
        with tempfile.TemporaryDirectory() as temp:
            env_file = Path(temp) / "researcher.env"
            env_file.write_text("WIKI_ROOT=custom/wiki\nBACKUP_ENABLED=false\n", encoding="utf-8")
            with patch.dict(os.environ, {"USERPROFILE": temp, "RESEARCHER_ENV": str(env_file)}, clear=True):
                settings = utils.config()

        self.assertEqual(settings["wiki_root"], "custom/wiki")
        self.assertFalse(settings["backup"]["enabled"])

    def test_attachment_destination_uses_configured_wiki_root(self):
        from scripts.manage.attachments import AttachmentManager

        with tempfile.TemporaryDirectory() as temp:
            manager = AttachmentManager({"wiki_root": temp, "webdav": {}})
            destination = manager._destination("raw/paper.pdf")

        self.assertEqual(destination, Path(temp) / "raw" / "paper.pdf")


if __name__ == "__main__":
    unittest.main()
