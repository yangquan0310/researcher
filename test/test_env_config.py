from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher import configuration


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
                "USERPROFILE": temp, "HOME": temp,
                "RESEARCHER_ENV": str(env_file),
                "ZOTERO_USER_ID": "12345",
                "ZOTERO_API_KEY": "process-secret",
                "DEEPSEEK_API_KEY": "fake-legacy-key",
                "SUMMARIZE_MODEL": "must-not-override-config",
                "ZOTERO_PULL_EXCLUDED_PARENT_TITLES": "Addon Item,Other",
            }
            with patch.dict(os.environ, environ, clear=True):
                settings = configuration.config()

        self.assertEqual(settings["manage"]["zotero"]["library_id"], "12345")
        self.assertEqual(settings["manage"]["zotero"]["api_key"], "process-secret")
        self.assertEqual(settings["summarize"]["api_key"], "")
        self.assertEqual(settings["summarize"]["model"], "deepseek-flash")
        self.assertEqual(settings["manage"]["webdav"]["username"], "")
        self.assertEqual(settings["manage"]["zotero"]["pull_excluded_parent_titles"], ["Addon Item", "Other"])
        self.assertNotIn("file-secret", str(settings))

    def test_default_private_env_file_is_loaded(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / ".codex").mkdir()
            env_file = home / ".codex" / ".env"
            env_file.write_text(
                "ZOTERO_API_KEY=private-file-secret\nSUMMARIZE_API_KEY=summary-file-secret\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"USERPROFILE": temp, "HOME": temp}, clear=True):
                settings = configuration.config()

                self.assertNotIn("ZOTERO_API_KEY", os.environ)
                self.assertNotIn("SUMMARIZE_API_KEY", os.environ)

        self.assertEqual(settings["manage"]["zotero"]["api_key"], "private-file-secret")
        self.assertEqual(settings["summarize"]["api_key"], "summary-file-secret")

    def test_defaults_work_without_environment_overrides(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {}, clear=True), patch.object(
            Path, "home", return_value=Path(temp)
        ):
            settings = configuration.config()

        self.assertEqual(settings["manage"]["zotero"]["web_api_url"], "https://api.zotero.org")
        self.assertEqual(settings["manage"]["webdav"]["url"], "https://dav.jianguoyun.com/dav/zotero")
        self.assertNotIn("zotero_path", settings["manage"]["webdav"])
        self.assertEqual(settings["summarize"]["model"], "deepseek-flash")
        self.assertEqual(settings["summarize"]["max_tokens"], 100000)
        self.assertIs(settings["summarize"]["thinking_enabled"], False)
        self.assertEqual(set(settings), {"search", "summarize", "manage"})

    def test_webdav_environment_url_is_used_as_complete_zotero_root(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            os.environ,
            {
                "USERPROFILE": temp, "HOME": temp,
                "RESEARCHER_WEBDAV_URL": "https://dav.example.test/dav/user/zotero",
                "RESEARCHER_WEBDAV_USER": "user",
                "RESEARCHER_WEBDAV_PASSWORD": "secret",
            },
            clear=True,
        ):
            settings = configuration.config()

        webdav = settings["manage"]["webdav"]
        self.assertEqual(webdav["url"], "https://dav.example.test/dav/user/zotero")
        self.assertNotIn("zotero_path", webdav)

    def test_local_settings_do_not_mutate_public_defaults(self):
        from researcher._settings import DEFAULTS, build_settings
        from researcher.search import SearchManager

        original = DEFAULTS["search"]["wanfang"]["rows"]
        config = build_settings({"WFDATA_APP_KEY": "fake-key"}, {})
        config["search"]["wanfang"]["rows"] = original + 1
        self.assertEqual(DEFAULTS["search"]["wanfang"]["rows"], original)
        self.assertNotIn("app_key", DEFAULTS["search"]["wanfang"])
        for name in DEFAULTS["search"]:
            with self.subTest(engine=name):
                config["search"][name]["api_url"] = "https://untrusted.example.test"
                searcher = SearchManager(config).pick(name)
                self.assertEqual(searcher.api_url, DEFAULTS["search"][name]["api_url"])
                self.assertEqual(searcher.default_limit, config["search"][name]["rows"])

    def test_attachment_destination_uses_configured_wiki_root(self):
        from researcher import download
        from researcher.paths import wiki_root

        with tempfile.TemporaryDirectory() as temp:
            root = wiki_root({"wiki_root": temp, "webdav": {}})
            destination = download.destination(root, "raw/paper.pdf")

        self.assertEqual(destination, Path(temp) / "raw" / "paper.pdf")


if __name__ == "__main__":
    unittest.main()
