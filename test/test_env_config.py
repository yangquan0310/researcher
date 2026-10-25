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
    def test_process_environment_supplies_credentials_and_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            env_file = Path(temp) / "researcher.env"
            env_file.write_text(
                "ZOTERO_USER_ID=file-user\n"
                "ZOTERO_API_KEY=file-secret\n"
                "JIANGUOYUN_USER=file-user\n"
                "DEEPSEEK_API_KEY=file-secret\n",
                encoding="utf-8",
            )
            environ = {
                "USERPROFILE": temp,
                "RESEARCHER_ENV": str(env_file),
                "ZOTERO_USER_ID": "12345",
                "ZOTERO_API_KEY": "process-secret",
                "DEEPSEEK_API_KEY": "process-deepseek-secret",
                "ZOTERO_PULL_EXCLUDED_PARENT_TITLES": "Addon Item,Other",
            }
            with patch.dict(os.environ, environ, clear=True):
                settings = utils.config()

        self.assertEqual(settings["zotero"]["library_id"], "12345")
        self.assertEqual(settings["zotero"]["api_key"], "process-secret")
        self.assertEqual(settings["deepseek"]["api_key"], "process-deepseek-secret")
        self.assertEqual(settings["webdav"]["username"], "")
        self.assertEqual(settings["zotero"]["pull_excluded_parent_titles"], ["Addon Item", "Other"])
        self.assertNotIn("file-secret", str(settings))

    def test_dotenv_and_researcher_env_are_ignored(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / ".codex").mkdir()
            (home / ".codex" / ".env").write_text(
                "ZOTERO_API_KEY=private-file-secret\nJIANGUOYUN_USER=private-user\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"USERPROFILE": temp}, clear=True), patch.object(utils.Path, "home", return_value=home):
                settings = utils.config()

        self.assertEqual(settings["zotero"]["api_key"], "")
        self.assertEqual(settings["webdav"]["username"], "")

    def test_defaults_work_without_environment_overrides(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {}, clear=True), patch.object(
            utils.Path, "home", return_value=Path(temp)
        ):
            settings = utils.config()

        self.assertEqual(settings["zotero"]["web_api_url"], "https://api.zotero.org")
        self.assertEqual(settings["webdav"]["zotero_path"], "zotero")

    def test_attachment_destination_uses_configured_wiki_root(self):
        from scripts.manage.attachments import AttachmentManager

        with tempfile.TemporaryDirectory() as temp:
            manager = AttachmentManager({"wiki_root": temp, "webdav": {}})
            destination = manager._destination("raw/paper.pdf")

        self.assertEqual(destination, Path(temp) / "raw" / "paper.pdf")


if __name__ == "__main__":
    unittest.main()
