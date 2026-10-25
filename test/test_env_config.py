from __future__ import annotations

import os
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scripts import utils


class EnvConfigTests(unittest.TestCase):
    def test_root_config_is_grouped_and_contains_no_private_fields(self):
        settings = json.loads((Path(__file__).resolve().parents[1] / "src" / "config.json").read_text(encoding="utf-8"))

        self.assertEqual(set(settings), {"search", "summarize", "manage"})
        self.assertEqual(settings["manage"]["validation"]["forbidden_root_items"], [])
        self.assertNotIn("backup", settings["manage"])
        self.assertFalse((Path(__file__).resolve().parents[1] / "src" / ".env.example").exists())

    def test_validation_override_applies_only_to_manage(self):
        with patch.dict(os.environ, {
            "USERPROFILE": str(Path.home()),
            "VALIDATION_FORBIDDEN_ROOT_ITEMS": "index.md,temporary",
        }, clear=True), patch.object(utils, "load_local_env", return_value={}):
            settings = utils.config()

        self.assertEqual(settings["manage"]["validation"]["forbidden_root_items"], ["index.md", "temporary"])
        self.assertNotIn("validation", settings["search"])

    def test_defaults_work_without_configuration_file(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.dict(os.environ, {"USERPROFILE": temp}, clear=True), patch.object(utils, "load_local_env", return_value={}):
                settings = utils.config()

        self.assertEqual(settings["manage"]["zotero"]["web_api_url"], "https://api.zotero.org")
        self.assertEqual(settings["manage"]["webdav"]["zotero_path"], "zotero")
        self.assertEqual(settings["manage"]["webdav"]["url"], "https://dav.jianguoyun.com/dav/")
        self.assertEqual(settings["summarize"]["api_base"], "https://api.deepseek.com")
        self.assertEqual(settings["summarize"]["model"], "deepseek-chat")
        self.assertEqual(set(settings), {"search", "summarize", "manage"})

    def test_summarize_environment_names_configure_summary_provider(self):
        with patch.dict(os.environ, {
            "USERPROFILE": str(Path.home()),
            "SUMMARIZE_API_KEY": "summary-test-key",
            "SUMMARIZE_API_BASE": "https://summary.example.test",
            "SUMMARIZE_MODEL": "summary-model",
            "SUMMARIZE_TIMEOUT": "42",
        }, clear=True), patch.object(utils, "load_local_env", return_value={}):
            settings = utils.config()

        self.assertEqual(settings["summarize"]["api_key"], "summary-test-key")
        self.assertEqual(settings["summarize"]["api_base"], "https://summary.example.test")
        self.assertEqual(settings["summarize"]["model"], "summary-model")
        self.assertEqual(settings["summarize"]["timeout"], 42)

    def test_summarizer_uses_summarize_api_key(self):
        from scripts.summarize.summarizer import Summarizer

        response = {"choices": [{"message": {"content": '{"one_sentence_summary":"研究发现记忆表现得到改善。","key_points":["记忆表现得到改善。","效果体现在回忆任务中。","结论限于研究所用任务。"]}'}}]}
        with patch.dict(os.environ, {"SUMMARIZE_API_KEY": "summary-test-key"}, clear=True):
            summarizer = Summarizer({"deepseek": {}})
            with patch.object(summarizer, "_deepseek_completion", return_value=response) as complete:
                result = summarizer._call_deepseek("经核验的摘要")

        self.assertEqual(result["one_sentence_summary"], "研究发现记忆表现得到改善。")
        self.assertEqual(complete.call_args.args[1], "summary-test-key")

    def test_summarizer_does_not_use_legacy_deepseek_api_key(self):
        from scripts.summarize.summarizer import Summarizer

        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "legacy-test-key"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "SUMMARIZE_API_KEY"):
                Summarizer({"deepseek": {}})._call_deepseek("经核验的摘要")

    def test_webdav_uses_standardized_environment_names(self):
        with patch.dict(os.environ, {
            "USERPROFILE": str(Path.home()),
            "RESEARCHER_WEBDAV_URL": "https://dav.example.test/dav/files/user/zotero",
            "RESEARCHER_WEBDAV_USER": "researcher-user",
            "RESEARCHER_WEBDAV_PASSWORD": "not-a-real-secret",
        }, clear=True), patch.object(utils, "load_local_env", return_value={}):
            settings = utils.config()

        self.assertEqual(settings["manage"]["webdav"]["url"], "https://dav.example.test/dav/files/user")
        self.assertEqual(settings["manage"]["webdav"]["zotero_path"], "zotero")
        self.assertEqual(settings["manage"]["webdav"]["username"], "researcher-user")
        self.assertEqual(settings["manage"]["webdav"]["password"], "not-a-real-secret")

    def test_webdav_standardized_names_load_from_env_file(self):
        with tempfile.TemporaryDirectory() as temp:
            env_file = Path(temp) / ".env"
            env_file.write_text(
                "RESEARCHER_WEBDAV_URL=https://dav.example.test/dav/files/user/zotero\n"
                "RESEARCHER_WEBDAV_USER=file-user\n"
                "RESEARCHER_WEBDAV_PASSWORD=file-password\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"USERPROFILE": temp}, clear=True):
                settings = utils.config(env_file)

        self.assertEqual(settings["manage"]["webdav"]["url"], "https://dav.example.test/dav/files/user")
        self.assertEqual(settings["manage"]["webdav"]["zotero_path"], "zotero")
        self.assertEqual(settings["manage"]["webdav"]["username"], "file-user")
        self.assertEqual(settings["manage"]["webdav"]["password"], "file-password")

    def test_webdav_rejects_partial_configuration(self):
        with patch.dict(os.environ, {
            "USERPROFILE": str(Path.home()),
            "RESEARCHER_WEBDAV_URL": "https://dav.example.test/user/zotero",
        }, clear=True), patch.object(utils, "load_local_env", return_value={}):
            with self.assertRaisesRegex(ValueError, "must be set together"):
                utils.config()

    def test_legacy_webdav_names_are_ignored(self):
        with patch.dict(os.environ, {
            "USERPROFILE": str(Path.home()),
            "WEBDAV_URL": "https://legacy.example.test/",
            "JIANGUOYUN_USER": "legacy-user",
            "JIANGUOYUN_PASSWORD": "legacy-password",
        }, clear=True), patch.object(utils, "load_local_env", return_value={}):
            settings = utils.config()

        self.assertEqual(settings["manage"]["webdav"]["url"], "https://dav.jianguoyun.com/dav/")
        self.assertEqual(settings["manage"]["webdav"]["username"], "")
        self.assertEqual(settings["manage"]["webdav"]["password"], "")

    def test_explicit_env_file_and_process_precedence(self):
        with tempfile.TemporaryDirectory() as temp:
            env_file = Path(temp) / ".env"
            env_file.write_text(
                "ZOTERO_USER_ID=12345\n"
                "ZOTERO_API_KEY=file-secret\n"
                "ZOTERO_PULL_EXCLUDED_PARENT_TITLES=Addon Item,Other\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"ZOTERO_API_KEY": "process-secret", "USERPROFILE": temp}, clear=True):
                settings = utils.config(env_file)

        self.assertEqual(settings["manage"]["zotero"]["library_id"], "12345")
        self.assertEqual(settings["manage"]["zotero"]["api_key"], "process-secret")
        self.assertEqual(settings["manage"]["zotero"]["pull_excluded_parent_titles"], ["Addon Item", "Other"])

    def test_missing_explicit_file_is_visible(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"USERPROFILE": temp}, clear=True):
            with self.assertRaises(FileNotFoundError):
                utils.config(Path(temp) / "missing.env")

    def test_researcher_env_selects_file(self):
        with tempfile.TemporaryDirectory() as temp:
            env_file = Path(temp) / "researcher.env"
            env_file.write_text("WIKI_ROOT=custom/wiki\n", encoding="utf-8")
            with patch.dict(os.environ, {"USERPROFILE": temp, "RESEARCHER_ENV": str(env_file)}, clear=True):
                settings = utils.config()

        self.assertEqual(settings["manage"]["wiki_root"], "custom/wiki")

    def test_attachment_destination_uses_configured_wiki_root(self):
        from scripts.manage.attachments import AttachmentManager

        with tempfile.TemporaryDirectory() as temp:
            manager = AttachmentManager({"wiki_root": temp, "webdav": {}})
            destination = manager._destination("raw/paper.pdf")

        self.assertEqual(destination, Path(temp) / "raw" / "paper.pdf")


if __name__ == "__main__":
    unittest.main()
