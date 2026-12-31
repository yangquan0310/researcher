"""使用虚构题录和离线响应，验证万方接口、路由和命令输出。"""

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher import configuration
from researcher.main import main
from researcher.search import Paper, SearchManager, WanfangSearcher


def record(identifier="p1"):
    return {
        "resourceType": "Periodical", "fields": {},
        "Periodical": {
            "Id": identifier, "Title": ["测试题名", "Test title"], "Creator": ["甲", "乙"],
            "PublishYear": 2022, "PeriodicalTitle": ["测试刊名"], "DOI": "10.1234/EXAMPLE",
            "Abstract": ["测试摘要"], "CitedCount": 3,
        },
    }


def sentence(identifier):
    return {
        "resourceType": "Periodical", "fields": {
            "Id": {"stringValue": identifier}, "Type": {"stringValue": "Periodical"},
            "__sentence__": {"stringValue": "测试命中句"}, "PublishYear": {"numberValue": 2021},
        },
    }


class WanfangTests(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(
            os.environ, {"WFDATA_APP_KEY": "fake-key", "HOME": home, "USERPROFILE": home}, clear=True,
        ):
            self.cfg = configuration.config()
        self.post = self.enter_patch(patch("requests.Session.post"))
        self.get = self.enter_patch(patch("requests.Session.get", side_effect=AssertionError("意外的 GET 请求")))
        self.enter_patch(patch("urllib.request.urlopen", side_effect=AssertionError("意外的 arXiv 请求")))
        self.post.return_value.status_code = 200
        self.post.return_value.json.return_value = {"documents": [record()], "numFound": 10}

    def enter_patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def cli(self, *args):
        stdout = io.StringIO()
        with patch("researcher.main.config", return_value=self.cfg), contextlib.redirect_stdout(stdout):
            try:
                code = main(["search", *args])
            except SystemExit as exc:
                code = exc.code
        self.assertNotIn("fake-key", stdout.getvalue())
        return code, json.loads(stdout.getvalue())

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "需要 MCP 可选依赖")
    def test_real_dispatch_matches_mcp_search_sentences_detail_and_refusal(self):
        from researcher.mcp_server import _invoke

        cases = [
            ("search_papers", {"keyword": "示例", "source": "wanfang", "limit": 2},
             ["--keyword", "示例", "--limit", "2"], {"documents": [record()]}),
            ("search_wanfang_sentences", {"keyword": "示例", "limit": 2},
             ["--keyword", "示例", "--vector", "--limit", "2"],
             {"documents": [sentence("p1^2^3"), sentence("p1^4^5")]}),
            ("get_wanfang_document", {"collection": "OpenPeriodical", "doc_id": "p1"},
             ["--collection", "OpenPeriodical", "--doc-id", "p1"], record()),
        ]
        for tool, params, args, data in cases:
            with self.subTest(tool=tool), patch("researcher.main.config", return_value=self.cfg):
                self.post.reset_mock()
                self.post.return_value.json.return_value = data
                code, cli = self.cli("--source", "wanfang", *args)
                self.assertEqual(code, 0)
                mcp = _invoke(tool, params)
                self.assertTrue(mcp["success"])
                self.assertEqual(len(cli["items"]), 1)
                for key in ("items", "papers", "stats", "primary_engine", "errors"):
                    self.assertEqual(cli[key], mcp[key])
                self.assertEqual(self.post.call_count, 2)
                self.assertEqual(self.post.call_args_list[0], self.post.call_args_list[1])
        self.post.reset_mock()
        self.post.return_value.status_code = 403
        self.post.return_value.json.return_value = {"code": "AUTH_PAYMENT_FAILED", "app_key": "fake-key"}
        with patch("researcher.main.config", return_value=self.cfg):
            result = _invoke(cases[0][0], cases[0][1])
        self.assertFalse(result["success"])
        self.assertIn("AUTH_PAYMENT_FAILED", result["errors"][0]["message"])
        self.assertNotIn("fake-key", json.dumps(result))
        self.post.assert_called_once()

    def test_keyword_query_and_standard_result(self):
        code, out = self.cli("--keyword", "认知 OR 记忆", "--source", "wanfang", "--year-min", "2019",
                             "--collections", "OpenPeriodical, OpenThesis", "--limit", "60", "--start", "2")
        self.assertEqual(code, 0)
        self.post.assert_called_once_with(
            "https://api.wfdata.com/openwanfang/getQuery",
            headers={"X-App-Key": "fake-key"}, timeout=30, allow_redirects=False,
            json={"query": "(认知 OR 记忆) AND PublishYear:[2019 TO *]", "rows": 50, "start": 2,
                  "collections": ["OpenPeriodical", "OpenThesis"]},
        )
        self.assertEqual(out["items"], out["papers"])
        self.assertEqual(out["primary_engine"], "wanfang")
        self.assertEqual(out["items"][0], {
            "paperId": "p1", "source": "wanfang", "title": "测试题名", "authors": ["甲", "乙"],
            "year": 2022, "venue": "测试刊名", "abstract": "测试摘要", "citationCount": 3,
            "doi": "10.1234/EXAMPLE", "url": "",
            "externalIds": {"Wanfang": "p1", "WanfangCollection": "OpenPeriodical", "DOI": "10.1234/EXAMPLE"},
        })

    def test_empty_and_upper_bound(self):
        self.post.return_value.json.return_value = {"documents": [], "num_found": 0}
        code, out = self.cli("--source", "wanfang", "--keyword", "测试", "--year-max", "2023")
        self.assertEqual((code, out["items"], out["errors"]), (0, [], []))
        self.assertEqual(self.post.call_args.kwargs["json"], {
            "query": "(测试) AND PublishYear:[* TO 2023]", "collections": ["OpenPeriodical"],
            "rows": 20, "start": 0,
        })

    def test_detail_typed_fields(self):
        self.post.return_value.json.return_value = {
            "resource_type": "Thesis", "id": "d1",
            "fields": {
                "Title": {"listValue": {"values": [{"stringValue": "测试学位论文"}]}},
                "Creator": {"stringValue": "甲"}, "OriginalOrganization": ["测试大学"],
                "PublishYear": {"numberValue": 2020}, "Abstract": "测试摘要",
            },
        }
        code, out = self.cli("--source", "wanfang", "--doc-id", "d1", "--collection", "OpenThesis")
        self.assertEqual(code, 0)
        self.post.assert_called_once()
        self.assertTrue(self.post.call_args.args[0].endswith("/openwanfang/getDoc"))
        self.assertEqual(self.post.call_args.kwargs["json"], {"collection": "OpenThesis", "id": "d1"})
        paper = out["items"][0]
        self.assertEqual((paper["title"], paper["authors"], paper["venue"], paper["year"]),
                         ("测试学位论文", ["甲"], "测试大学", 2020))
        code, out = self.cli("--source", "wanfang", "--doc-id", "d2", "--collection", "OpenThesis")
        self.assertEqual((code, out["success"]), (1, False))

    def test_vector_deduplicates_documents_without_detail_requests(self):
        self.post.return_value.json.return_value = {
            "documents": [sentence("p1^2^3"), sentence("p1^4^5"), sentence("p2^7^3")],
        }
        code, out = self.cli("--source", "wanfang", "--vector", "--keyword", "如何学习", "--limit", "3")
        self.assertEqual(code, 0)
        self.post.assert_called_once()
        self.assertTrue(self.post.call_args.args[0].endswith("/vectorsearch/query"))
        self.assertEqual(self.post.call_args.kwargs["json"], {
            "collections": ["OpenPeriodicalFulltext"],
            "vectorParameter": {"vector_field": "SentenceVec", "vector_value": "如何学习", "top_n": 3},
        })
        self.assertEqual(out["stats"], {"papers_count": 2, "deduplicated_count": 1})
        self.assertEqual([item["paperId"] for item in out["items"]], ["p1", "p2"])
        first = out["items"][0]
        self.assertEqual(first["externalIds"]["WanfangCollection"], "OpenPeriodical")
        self.assertEqual((first["sentenceId"], first["matchedSentence"], first["abstract"]),
                         ("p1^2^3", "测试命中句", ""))

    def test_invalid_options_never_send_requests(self):
        for args in (
            ["--source", "cnki"], ["--source", "google_scholar"], ["--sources", "wanfang,invalid"],
            ["--sources", "wanfang,"], ["--source", "wanfang", "--sources", "arxiv"],
            ["--source", "wanfang", "--limit", "0"], ["--source", "wanfang", "--start", "-1"],
            ["--source", "wanfang", "--collections", "OpenThesisFulltext"],
            ["--source", "wanfang", "--vector", "--collections", "OpenThesis"],
            ["--source", "wanfang", "--vector", "--year-min", "2020"],
            ["--source", "wanfang", "--collection", "OpenThesis"],
            ["--source", "arxiv", "--vector"], ["--year-min", "2021", "--year-max", "2019"],
        ):
            with self.subTest(args=args):
                code, out = self.cli("--keyword", "知识", *args)
                self.assertNotEqual(code, 0)
                self.assertTrue(out["errors"])
        for args in ([], ["--source", "wanfang"], ["--source", "wanfang", "--collection", "OpenThesisFulltext"]):
            self.assertNotEqual(self.cli("--doc-id", "d1", *args)[0], 0)
        self.post.assert_not_called()
        self.get.assert_not_called()

    def test_http_errors_and_bad_documents_do_not_leak_secrets(self):
        for status, body in (
            (403, {"code": "AUTH_PAYMENT_FAILED", "app_key": "fake-key"}),
            (302, {}), (200, {"success": False, "message": "fake-key", "documents": []}),
            (200, {"code": 500, "documents": []}), (200, {"msg": "fake-key"}),
            (200, {"documents": [None]}), (200, {"documents": [{"fields": {}}]}),
        ):
            self.post.return_value.status_code = status
            self.post.return_value.json.return_value = body
            code, out = self.cli("--keyword", "记忆")
            self.assertEqual((code, out["items"], out["success"]), (1, [], False))
            self.assertTrue(out["errors"])
            if status == 403:
                self.assertIn("AUTH_PAYMENT_FAILED", out["errors"][0]["message"])
        self.post.return_value.json.side_effect = ValueError("fake-key")
        self.assertEqual(self.cli("--keyword", "记忆")[0], 1)
        self.post.side_effect = requests.Timeout("fake-key")
        self.assertEqual(self.cli("--keyword", "记忆")[0], 1)
        self.get.assert_not_called()

    def test_routing_and_fallback(self):
        mgr = SearchManager(self.cfg)
        self.assertEqual(set(mgr.sources), {"wanfang", "semantic_scholar", "arxiv"})
        self.assertIsInstance(mgr.pick(keyword="工作记忆"), WanfangSearcher)
        self.assertEqual(mgr.pick(keyword="quantum optics").name, "arxiv")
        scholar = mgr.sources["semantic_scholar"]
        scholar.search = Mock(return_value=[Paper(title="示例", source=scholar.name)])
        result = mgr.search(keyword="工作记忆", limit=2)
        self.assertEqual(result["fallback_used"], scholar.name)
        scholar.search.assert_called_once_with(keyword="工作记忆", limit=1)
        self.assertEqual(mgr.search(keyword="working memory", limit=3)["fallback_used"], None)
        self.post.assert_called_once()

    def test_multi_source_doi_dedup_and_id_scope(self):
        mgr = SearchManager(self.cfg)
        mgr.sources["semantic_scholar"].search = Mock(return_value=[
            Paper(doi="https://doi.org/10.1234/example"), Paper(source="semantic_scholar", paper_id="p1"),
        ])
        result = mgr.search(keyword="学习", sources=["wanfang", "semantic_scholar", "wanfang"])
        self.assertEqual(len(result["papers"]), 2)
        self.assertEqual(result["deduplicated_count"], 1)
        self.post.assert_called_once()

    def test_configured_rows_apply_to_automatic_and_explicit_queries(self):
        self.cfg["search"]["wanfang"]["rows"] = 1
        for args in ([], ["--source", "wanfang"]):
            code, out = self.cli("--keyword", "记忆", *args)
            self.assertEqual(code, 0)
            self.assertIsNone(out["fallback_used"])
            self.assertEqual(self.post.call_args.kwargs["json"]["rows"], 1)
        self.get.assert_not_called()

    def test_detail_checks_collection_even_for_matching_id(self):
        self.post.return_value.json.return_value = record()
        code, out = self.cli("--source", "wanfang", "--doc-id", "p1", "--collection", "OpenThesis")
        self.assertEqual((code, out["items"]), (1, []))
        self.assertIn("资源库", out["errors"][0]["message"])

    def test_local_chronicle_collections_and_id_scope(self):
        self.post.return_value.json.return_value = {"documents": [
            {"resourceType": kind, "fields": {"Id": "a", "Title": "测试方志"}}
            for kind in ("LocalChronicle", "LocalChronicleItem")
        ]}
        collections = ["OpenFZLocalChronicle", "OpenFZLocalChronicleItem"]
        code, out = self.cli("--keyword", "方志", "--source", "wanfang", "--collections", ",".join(collections))
        self.assertEqual(code, 0)
        self.assertEqual([p["externalIds"]["WanfangCollection"] for p in out["items"]], collections)

    def test_other_sources_do_not_require_wanfang_key(self):
        self.cfg["search"]["wanfang"]["app_key"] = ""
        with patch("researcher.search.SemanticScholarSearcher.search", return_value=[]):
            self.assertEqual(self.cli("--keyword", "study")[0], 0)
        self.assertEqual(self.cli("--keyword", "测试")[0], 1)
        self.post.assert_not_called()
