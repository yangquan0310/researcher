import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.main import main, standard_manage_result
from researcher.search.base import Paper
from researcher.search.manager import SearchManager
from researcher.search.semantic_scholar import SemanticScholarSearcher


class CliEnvelopeTests(unittest.TestCase):
    def test_search_success_uses_manage_envelope_fields(self):
        paper = Paper(title="Test paper", doi="10.1234/test")

        class FakeManager:
            def __init__(self, cfg):
                pass

            def search(self, **kwargs):
                return {"success": True, "primary_engine": "fake", "papers": [paper.to_dict()]}

        stdout = io.StringIO()
        with patch("researcher.main.config", return_value={}), patch("researcher.search.SearchManager", FakeManager):
            with contextlib.redirect_stdout(stdout):
                exit_code = main(["search", "--keyword", "test"])

        payload = json.loads(stdout.getvalue())
        self.assertEqual(exit_code, 0)
        self.assertEqual(payload["action"], "search")
        self.assertEqual(payload["items"], payload["papers"])
        self.assertEqual(payload["stats"]["papers_count"], 1)
        self.assertEqual(payload["scope"], "literature-search")
        self.assertFalse(payload["dry_run"])
        self.assertIsNotNone(payload["snapshot_at"])
        self.assertEqual(payload["errors"], [])

    def test_search_failure_is_one_json_envelope(self):
        stdout = io.StringIO()
        with patch("researcher.main.config", side_effect=RuntimeError("config unavailable")):
            with contextlib.redirect_stdout(stdout):
                exit_code = main(["search", "--keyword", "test"])

        payload = json.loads(stdout.getvalue())
        self.assertEqual(exit_code, 1)
        self.assertFalse(payload["success"])
        self.assertEqual(payload["errors"][0]["code"], "operation-failed")
        self.assertEqual(payload["items"], [])

    def test_semantic_scholar_http_failure_is_a_failed_json_envelope(self):
        class FailedManager:
            def __init__(self, cfg):
                pass

            def search(self, **kwargs):
                raise RuntimeError("Semantic Scholar API 请求失败: 403 Forbidden")

        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch("researcher.main.config", return_value={}), \
                patch("researcher.search.SearchManager", FailedManager), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = main(["search", "--keyword", "test", "--source", "semantic_scholar"])

        payload = json.loads(stdout.getvalue())
        self.assertEqual(exit_code, 1)
        self.assertFalse(payload["success"])
        self.assertEqual(payload["items"], [])
        self.assertEqual(payload["errors"][0]["code"], "operation-failed")
        self.assertIn("403 Forbidden", payload["errors"][0]["message"])
        self.assertEqual(stderr.getvalue(), "")

    def test_semantic_scholar_search_raises_instead_of_returning_empty_on_http_error(self):
        searcher = SemanticScholarSearcher({"semantic_scholar": {"api_key": "fake-key"}})
        response = type("Response", (), {
            "status_code": 403,
            "raise_for_status": lambda self: (_ for _ in ()).throw(RuntimeError("403 Forbidden")),
        })()
        with patch.object(searcher.session, "get", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "403 Forbidden"):
                searcher.search(keyword="test")

    def test_invalid_arguments_use_json_envelope(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            with self.assertRaises(SystemExit) as exc:
                main(["search"])

        payload = json.loads(stdout.getvalue())
        self.assertEqual(exc.exception.code, 2)
        self.assertEqual(payload["action"], "parse")
        self.assertFalse(payload["success"])
        self.assertEqual(payload["errors"][0]["code"], "invalid-arguments")

    def test_manage_write_commands_default_to_preview(self):
        commands = {
            "backfill": (["manage", "backfill"], "backfill", ("all", None, None, True, False)),
            "bind": (["manage", "bind", "--source-file", "sources/example.md", "--item-key", "ABCDEFGH"], "bind", ("sources/example.md", "ABCDEFGH", True, False)),
            "refresh": (["manage", "refresh"], "refresh", (None, None, None, True, False)),
            "publish": (["manage", "publish", "--source-file", "sources/example.md"], "publish", ("sources/example.md", None, None, True, False)),
            "tag": (["manage", "tag"], "tag", (None, True, False)),
        }
        for name, (argv, method, arguments) in commands.items():
            with self.subTest(command=name):
                stdout = io.StringIO()
                with (
                    patch("researcher.main.config", return_value={}),
                    patch("researcher.extensions.zotero.items.ZoteroItems") as items,
                    patch("researcher.extensions.zotero.bindings.Bindings") as bindings,
                ):
                    target = items.return_value if method == "publish" else bindings.return_value
                    kwargs = {"bindings": bindings.return_value} if method == "publish" else {}
                    operation = getattr(target, method)
                    operation.return_value = {"success": True, "dry_run": True}
                    with contextlib.redirect_stdout(stdout):
                        exit_code = main(argv)
                    bindings.assert_called_once_with(items.return_value)
                    operation.assert_called_once_with(*arguments, **kwargs)
                self.assertEqual(exit_code, 0)
                self.assertTrue(json.loads(stdout.getvalue())["dry_run"])

    def test_manage_action_keeps_subcommand_name(self):
        result = standard_manage_result({"success": True, "action": "create"}, SimpleNamespace(manage_cmd="push"))
        self.assertEqual(result["action"], "push")
        self.assertEqual(result["operation"], "create")

    def test_manage_push_defaults_to_preview(self):
        stdout = io.StringIO()
        with patch("researcher.main.config", return_value={}):
            with patch("researcher.extensions.zotero.property_sync.ItemPropertySync") as cls:
                cls.return_value.push.return_value = {"success": True, "dry_run": True, "items": [{"changes": {}}]}
                with contextlib.redirect_stdout(stdout):
                    exit_code = main(["manage", "push", "--source-file", "sources/example.md"])
                cls.return_value.push.assert_called_once_with(source_file="sources/example.md", item_key=None, yes=False, dry_run=True, clear_fields=[], replace_issn=False)

        self.assertEqual(exit_code, 0)
        self.assertTrue(json.loads(stdout.getvalue())["dry_run"])

    def test_manage_pull_defaults_to_preview(self):
        stdout = io.StringIO()
        with patch("researcher.main.config", return_value={}):
            with patch("researcher.extensions.zotero.property_sync.ItemPropertySync") as cls:
                cls.return_value.pull.return_value = {"success": True, "dry_run": True, "items": [{"changes": {}}]}
                with contextlib.redirect_stdout(stdout):
                    exit_code = main(["manage", "pull", "--item-key", "ABCDEFGH"])
                cls.return_value.pull.assert_called_once_with(source_file=None, item_key="ABCDEFGH", yes=False, dry_run=True)
        self.assertEqual(exit_code, 0)
        self.assertTrue(json.loads(stdout.getvalue())["dry_run"])

    def test_manage_push_passes_explicit_clear_fields(self):
        stdout = io.StringIO()
        with patch("researcher.main.config", return_value={}):
            with patch("researcher.extensions.zotero.property_sync.ItemPropertySync") as cls:
                cls.return_value.push.return_value = {"success": True, "dry_run": True, "items": [{"changes": {}}]}
                with contextlib.redirect_stdout(stdout):
                    exit_code = main([
                        "manage", "push", "--source-file", "sources/example.md",
                        "--clear-field", "zotero_volume", "--clear-field", "zotero_issue",
                        "--replace-issn",
                    ])
                cls.return_value.push.assert_called_once_with(
                    source_file="sources/example.md", item_key=None, yes=False, dry_run=True,
                    clear_fields=["zotero_volume", "zotero_issue"], replace_issn=True,
                )

        self.assertEqual(exit_code, 0)
        self.assertTrue(json.loads(stdout.getvalue())["dry_run"])

    def test_wanfang_missing_key_is_a_failed_json_envelope(self):
        stdout = io.StringIO()
        with patch("researcher.main.config", return_value={}), contextlib.redirect_stdout(stdout):
            code = main(["search", "--source", "wanfang", "--keyword", "记忆"])
        self.assertEqual(code, 1)
        payload = json.loads(stdout.getvalue())
        self.assertFalse(payload["success"])
        self.assertIn("WFDATA_APP_KEY", payload["errors"][0]["message"])

    def test_multi_source_search_deduplicates_paper_objects(self):
        class FakeSearcher:
            def __init__(self, paper):
                self.paper = paper

            def search(self, **kwargs):
                return [self.paper]

        manager = SearchManager.__new__(SearchManager)
        paper = Paper(title="Test paper", doi="10.1234/test")
        manager.sources = {"first": FakeSearcher(paper), "second": FakeSearcher(paper)}

        result = manager.search(keyword="test", sources=["first", "second"], write_report=False)

        self.assertEqual(len(result["papers"]), 1)
        self.assertEqual(result["deduplicated_count"], 1)

    def test_external_search_does_not_create_wiki_reports(self):
        class FakeSearcher:
            name = "fake"

            def search(self, **kwargs):
                return [Paper(title="Test paper")]

        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"WIKI_ROOT": temp}):
            manager = SearchManager({})
            manager.sources["fake"] = FakeSearcher()
            result = manager.search(keyword="test", source="fake")

            self.assertTrue(result["success"])
            self.assertFalse((Path(temp) / "reports").exists())


if __name__ == "__main__":
    unittest.main()
