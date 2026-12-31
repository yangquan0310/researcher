import tempfile
import unittest
import json
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.main import json_default
from researcher.manage.manager import WikiSourceManager
from researcher.manage.interoperability import InteroperabilityManager
from researcher.reading import layout, pdf
from researcher.reading.abstract import abstract_section
from researcher.reading.quality import abstract_appears_truncated, is_non_substantive_abstract
from researcher.reading.text import unlabelled_text_front_page_abstract
from researcher.summarize.summarizer import Summarizer


class DeprecatedSourceIdsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.cfg = {"wiki_root": self.temp_dir.name}

    def test_thesis_bibliography_uses_university_and_thesis_type(self):
        result = Summarizer(self.cfg)._bibliography({
            "key": "ABCDEFGH",
            "data": {
                "itemType": "thesis",
                "title": "青少年研究",
                "date": "2024",
                "university": "华中师范大学",
                "thesisType": "博士",
            },
            "identifiers": {},
        })

        self.assertEqual(result["venue"], "华中师范大学")
        self.assertEqual(result["thesis_type"], "博士")

    @staticmethod
    def _deepseek_http_response(summary, points):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps({
            "choices": [{"message": {"content": json.dumps({
                "one_sentence_summary": summary,
                "key_points": points,
            }, ensure_ascii=False)}}]
        }, ensure_ascii=False).encode("utf-8")
        return response

    def test_summarize_english_prose_detector_allows_names_and_acronyms(self):
        self.assertTrue(
            Summarizer._has_untranslated_english_prose(
                ["这些发现 largely 忽略了常规做法。"]
            )
        )
        self.assertFalse(
            Summarizer._has_untranslated_english_prose(
                ["Loewenstein 与 Prelec 提出的 ACT-R 模型支持该解释。"]
            )
        )

    def test_summarize_english_prose_detector_allows_n_back_identifier(self):
        self.assertFalse(
            Summarizer._has_untranslated_english_prose(
                ["研究采用N-back范式，并报告ERP指标。"]
            )
        )
        self.assertFalse(
            Summarizer._has_untranslated_english_prose(
                ["该任务采用N–back范式，结合ERP评估工作记忆。"]
            )
        )
        self.assertTrue(
            Summarizer._has_untranslated_english_prose(
                ["研究采用N-back task并报告结果。"]
            )
        )

    def test_summarize_does_not_retry_chinese_result_for_n_back_false_positive(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        response = self._deepseek_http_response(
            "研究采用N-back范式，发现工作记忆表现存在组间差异。",
            ["N-back任务中的P2与N2指标呈现组间差异。"],
        )

        with patch("researcher.summarize.summarizer.open_service", return_value=response) as complete:
            result = summarizer._call_deepseek("已核验摘要")

        self.assertEqual(complete.call_count, 1)
        self.assertIn("N-back", result["one_sentence_summary"])

    def test_summarize_retries_once_to_correct_english_prose(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        responses = [
            self._deepseek_http_response("研究 largely 支持该结论。", ["该结果 largely 稳健。"]),
            self._deepseek_http_response("研究总体支持该结论。", ["该结果总体稳健。"]),
        ]

        with patch("researcher.summarize.summarizer.open_service", side_effect=responses) as complete:
            result = summarizer._call_deepseek("已核验摘要")

        self.assertEqual(complete.call_count, 2)
        self.assertEqual(result["one_sentence_summary"], "研究总体支持该结论。")
        self.assertEqual(result["key_points"], ["该结果总体稳健。"])
        retry_request = complete.call_args_list[1].args[0]
        retry_payload = json.loads(retry_request.data.decode("utf-8"))
        retry_prompt = "\n".join(message["content"] for message in retry_payload["messages"])
        self.assertIn("普通英文", retry_prompt)
        self.assertIn("保留", retry_prompt)

    def test_summarize_retries_twice_when_first_language_correction_fails(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        responses = [
            self._deepseek_http_response("研究 largely 支持该结论。", ["该结果 largely 稳健。"]),
            self._deepseek_http_response("研究 largely 支持该结论。", ["该结果 largely 稳健。"]),
            self._deepseek_http_response("研究总体支持该结论。", ["该结果总体稳健。"]),
        ]

        with patch("researcher.summarize.summarizer.open_service", side_effect=responses) as complete:
            result = summarizer._call_deepseek("已核验摘要")

        self.assertEqual(complete.call_count, 3)
        self.assertEqual(result["one_sentence_summary"], "研究总体支持该结论。")
        self.assertEqual(result["key_points"], ["该结果总体稳健。"])

    def test_summarize_rejects_english_prose_after_two_retries(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        response = self._deepseek_http_response("研究 largely 支持该结论。", ["该结果 largely 稳健。"])

        with patch(
            "researcher.summarize.summarizer.open_service",
            side_effect=[response, response, response, response, response, response],
        ) as complete:
            with self.assertRaisesRegex(RuntimeError, "after two regular, one final, one evidence-grounded, and one translation-only language retry; detected words: largely"):
                summarizer._call_deepseek("已核验摘要")

        self.assertEqual(complete.call_count, 6)

    def test_summarize_uses_dedicated_translation_fallback_after_language_retries(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        untranslated = self._deepseek_http_response("研究 largely 支持该结论。", ["该结果 largely 稳健。"])
        translated = self._deepseek_http_response("研究总体支持该结论。", ["该结果总体稳健。"])

        with patch(
            "researcher.summarize.summarizer.open_service",
            side_effect=[untranslated, untranslated, untranslated, untranslated, untranslated, translated],
        ) as complete:
            result = summarizer._call_deepseek("已核验摘要")

        self.assertEqual(complete.call_count, 6)
        self.assertEqual(result["one_sentence_summary"], "研究总体支持该结论。")
        self.assertEqual(result["key_points"], ["该结果总体稳健。"])
        fallback_request = complete.call_args_list[-1].args[0]
        fallback_payload = json.loads(fallback_request.data.decode("utf-8"))
        fallback_prompt = "\n".join(message["content"] for message in fallback_payload["messages"])
        self.assertIn("仅进行语言转换", fallback_prompt)
        self.assertNotIn("原始摘要（唯一事实依据）", fallback_prompt)

    def test_summarize_uses_final_language_only_retry_after_regular_retries(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        untranslated = self._deepseek_http_response("研究 largely 支持该结论。", ["该结果 largely 稳健。"])
        translated = self._deepseek_http_response("研究总体支持该结论。", ["该结果总体稳健。"])

        with patch(
            "researcher.summarize.summarizer.open_service",
            side_effect=[untranslated, untranslated, untranslated, translated],
        ) as complete:
            result = summarizer._call_deepseek("已核验摘要")

        self.assertEqual(complete.call_count, 4)
        self.assertEqual(result["one_sentence_summary"], "研究总体支持该结论。")
        self.assertEqual(result["key_points"], ["该结果总体稳健。"])
        final_request = complete.call_args_list[-1].args[0]
        final_payload = json.loads(final_request.data.decode("utf-8"))
        final_prompt = "\n".join(message["content"] for message in final_payload["messages"])
        self.assertIn("这是最后一次语言修正", final_prompt)
        self.assertIn("不得改变事实", final_prompt)

    def test_summarize_yaml_does_not_emit_source_ids(self):
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {"title": "Test article", "itemType": "journalArticle", "creators": []},
            "identifiers": {"doi": "10.1234/example"},
        }
        bibliography = summarizer._bibliography(item)

        result = summarizer._yaml(item, bibliography, {"key": "ATTACH01"})

        self.assertNotIn("sourceIds", result)
        self.assertEqual(
            list(result)[:7],
            ["title", "pageType", "id", "createdAt", "updatedAt", "zotero_item_key", "zotero_type"],
        )
        self.assertEqual(result["zotero_item_key"], "ABCDEFGH")
        self.assertEqual(result["zotero_attachment_key"], "ATTACH01")

    def test_summarize_yaml_preserves_unique_verified_article_subtype(self):
        summarizer = Summarizer(self.cfg)
        sources_dir = Path(self.temp_dir.name) / "sources"
        sources_dir.mkdir()
        (sources_dir / "verified-review.md").write_text(
            "---\ntitle: Verified review\npageType: source\nid: source.verified-review\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: review\n---\n",
            encoding="utf-8",
        )
        item = {
            "key": "ABCDEFGH",
            "data": {"title": "Test article", "itemType": "journalArticle", "creators": []},
            "identifiers": {"doi": "10.1234/example"},
        }
        result = summarizer._yaml(item, summarizer._bibliography(item), None)

        self.assertEqual(result["zotero_type"], "review")

    def test_summarize_yaml_preserves_bound_source_identity_and_metadata(self):
        summarizer = Summarizer(self.cfg)
        sources_dir = Path(self.temp_dir.name) / "sources"
        sources_dir.mkdir()
        (sources_dir / "bound.md").write_text(
            "---\ntitle: Existing title\npageType: source\nid: source.stable-id\n"
            "createdAt: '2024-01-02T03:04:05+08:00'\nupdatedAt: '2025-01-02T03:04:05+08:00'\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: review\nraw_path: raw/papers/original.pdf\n"
            "zotero_doi: 10.1234/existing\nzotero_citekey: verified-key\n"
            "aliases: [Old alias]\nsourceIds: [deprecated]\n"
            "customField: keep-me\n---\n",
            encoding="utf-8",
        )
        item = {
            "key": "ABCDEFGH",
            "data": {"title": "Updated Zotero title", "itemType": "journalArticle", "creators": []},
            "identifiers": {"doi": "10.1234/example"},
        }

        result = summarizer._yaml(item, summarizer._bibliography(item), None)

        self.assertEqual(result["id"], "source.stable-id")
        self.assertEqual(result["createdAt"], "2024-01-02T03:04:05+08:00")
        self.assertEqual(result["raw_path"], "raw/papers/original.pdf")
        self.assertEqual(result["zotero_doi"], "10.1234/existing")
        self.assertEqual(result["zotero_citekey"], "verified-key")
        self.assertEqual(result["customField"], "keep-me")
        self.assertEqual(result["aliases"], ["Old alias", "Updated Zotero title"])
        self.assertNotIn("sourceIds", result)

    def test_summarize_yaml_does_not_preserve_conflicting_subtypes(self):
        summarizer = Summarizer(self.cfg)
        sources_dir = Path(self.temp_dir.name) / "sources"
        sources_dir.mkdir()
        for name, source_type in (("one.md", "review"), ("two.md", "meta-analysis")):
            (sources_dir / name).write_text(
                f"---\ntitle: {name}\npageType: source\nid: source.{name[:-3]}\n"
                f"zotero_item_key: ABCDEFGH\nzotero_type: {source_type}\n---\n",
                encoding="utf-8",
            )
        item = {
            "key": "ABCDEFGH",
            "data": {"title": "Test article", "itemType": "journalArticle", "creators": []},
            "identifiers": {"doi": "10.1234/example"},
        }

        result = summarizer._yaml(item, summarizer._bibliography(item), None)

        self.assertEqual(result["zotero_type"], "paper")

    def test_summarize_uses_bound_source_pdf_abstract_when_zotero_abstract_missing(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "test.pdf").write_bytes(b"test fixture")
        (sources_dir / "test.md").write_text(
            "---\ntitle: Test article\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: paper\n"
            "raw_path: raw/papers/test.pdf\n---\n",
            encoding="utf-8",
        )
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Test article",
                "itemType": "journalArticle",
                "abstractNote": "",
                "creators": [],
            },
            "identifiers": {"doi": "10.1234/example"},
        }
        extracted = {
            "success": True,
            "page_count": 1,
            "page_texts": [
                "Test article\nAbstract\nEvidence-backed mem- ory. /C2112005 Elsevier Inc. "
                "All rights reserved.\nKeywords: memory"
            ],
            "image_ocr": [],
        }
        generated = {"one_sentence_summary": "测试总结。", "key_points": ["关键点"]}
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value={"key": "ATTACH01"}), \
                patch.object(pdf, "extract_pdf", return_value=extracted), \
                patch.object(summarizer, "_call_deepseek", return_value=generated):
            result = summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertEqual(result["abstract"], "Evidence-backed memory.")
        self.assertEqual(result["abstract_evidence_path"], "raw/papers/test.pdf")
        self.assertEqual(result["yaml"]["raw_path"], "raw/papers/test.pdf")
        self.assertEqual(
            list(result["yaml"])[:8],
            ["title", "pageType", "id", "createdAt", "updatedAt", "zotero_item_key", "zotero_type", "raw_path"],
        )

    def test_summarize_supports_manuscript_with_bound_source_pdf(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "tutorial.pdf").write_bytes(b"test fixture")
        (sources_dir / "tutorial.md").write_text(
            "---\ntitle: EM tutorial\npageType: source\nid: source.em-tutorial\n"
            "createdAt: '2024-01-01T00:00:00+08:00'\nupdatedAt: '2025-01-01T00:00:00+08:00'\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: report\n"
            "raw_path: raw/papers/tutorial.pdf\n---\n",
            encoding="utf-8",
        )
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "EM tutorial",
                "itemType": "manuscript",
                "abstractNote": "",
                "creators": [],
                "date": "2004-07-18",
            },
            "identifiers": {},
        }
        extracted = {
            "success": True,
            "page_count": 1,
            "page_texts": [
                "EM tutorial\nAbstract\nThe expectation maximization algorithm estimates latent variables. "
                "The method alternates expectation and maximization steps.\nKeywords: EM"
            ],
            "image_ocr": [],
        }
        generated = {"one_sentence_summary": "EM 通过交替步骤估计潜变量模型。", "key_points": ["交替执行期望与最大化步骤。"]}
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value={"key": "ATTACH01"}), \
                patch.object(pdf, "extract_pdf", return_value=extracted), \
                patch.object(summarizer, "_call_deepseek", return_value=generated):
            result = summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertEqual(result["abstract_evidence_path"], "raw/papers/tutorial.pdf")
        self.assertEqual(result["yaml"]["zotero_type"], "report")
        self.assertEqual(result["bibliography"]["zotero_item_type"], "manuscript")
        self.assertEqual(result["yaml"]["raw_path"], "raw/papers/tutorial.pdf")

    def test_summarize_uses_bounded_abstract_from_bound_source_txt(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        abstract = (
            "眼跳和注视是阅读过程中的两种基本眼动现象。阅读研究中的眼动指标主要分为时间维度和空间维度两类，"
            "分别描述眼睛何时移动以及移动到何处。使用指标时还需注意分类、原始数据删除标准和指标选择。"
        )
        (raw_dir / "test.txt").write_text(
            f"Test article\n摘要\n{abstract}\n关键词：阅读；眼动\n1 引言\n正文内容。",
            encoding="utf-8",
        )
        (sources_dir / "test.md").write_text(
            "---\ntitle: Test article\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nraw_path: raw/papers/test.txt\n---\n",
            encoding="utf-8",
        )
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Test article",
                "itemType": "journalArticle",
                "abstractNote": "",
                "creators": [],
            },
            "identifiers": {"doi": "10.1234/example"},
        }
        generated = {"one_sentence_summary": "文章归纳两类阅读眼动指标。", "key_points": ["指标分为时间与空间维度。"]}
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value={"key": "ATTACH01"}), \
                patch.object(Summarizer, "_call_deepseek", return_value=generated):
            result = Summarizer(self.cfg).summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertEqual(result["abstract_source"], "source_text_abstract")
        self.assertEqual(result["abstract"], abstract)
        self.assertEqual(result["abstract_evidence_path"], "raw/papers/test.txt")

    def test_bound_source_txt_without_abstract_boundary_is_rejected(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "test.txt").write_text(
            "Test article\n" + "普通正文段落。" * 30,
            encoding="utf-8",
        )
        (sources_dir / "test.md").write_text(
            "---\ntitle: Test article\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nraw_path: raw/papers/test.txt\n---\n",
            encoding="utf-8",
        )
        manager = WikiSourceManager(self.cfg)
        result = Summarizer(self.cfg)._bound_source_abstract(manager, "ABCDEFGH")

        self.assertEqual(result["error_code"], "source-text-abstract-not-found")
        self.assertIsNone(result["abstract"])

    def test_bound_pdf_falls_back_to_source_fulltext_txt_before_ocr(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw"
        sources_dir.mkdir()
        raw_dir.mkdir()
        (raw_dir / "test.pdf").write_bytes(b"pdf fixture")
        fulltext = (
            "Abstract\n"
            "This review explains how people externalize autobiographical memories using photographs, diaries, and social media. "
            "It argues that digital tools change the situations in which attention and memory processes operate, rather than changing "
            "the basic processes themselves. Recording can divide attention, while reviewing and sharing can reactivate, strengthen, "
            "or update memories. The authors conclude that most personal records serve preservation and social functions, not simply "
            "cognitive offloading.\nKeywords: autobiographical memory\n"
        )
        (raw_dir / "test-zotero-fulltext.txt").write_text(fulltext, encoding="utf-8")
        (sources_dir / "test.md").write_text(
            "---\ntitle: Test article\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nraw_path: raw/test.pdf\n---\n",
            encoding="utf-8",
        )
        manager = WikiSourceManager(self.cfg)
        empty_pdf_text = {"success": True, "page_texts": [""], "layout_page_texts": []}

        with patch.object(pdf, "extract_pdf", return_value=empty_pdf_text) as extract_pdf:
            result = Summarizer(self.cfg)._bound_source_abstract(manager, "ABCDEFGH")

        self.assertEqual(result["source_type"], "text")
        self.assertEqual(result["path"], "raw/test-zotero-fulltext.txt")
        self.assertIn("digital tools change the situations", result["abstract"])
        extract_pdf.assert_called_once()

    def test_bound_pdf_finds_legacy_fulltext_txt_under_raw_papers(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "test.pdf").write_bytes(b"pdf fixture")
        fulltext = (
            "Abstract\n"
            "This review explains how people externalize autobiographical memories using photographs, diaries, and social media. "
            "It argues that digital tools change the situations in which attention and memory processes operate, rather than changing "
            "the basic processes themselves. Recording can divide attention, while reviewing and sharing can reactivate, strengthen, "
            "or update memories. The authors conclude that most personal records serve preservation and social functions, not simply "
            "cognitive offloading.\nKeywords: autobiographical memory\n"
        )
        (raw_dir / "test-zotero-fulltext.txt").write_text(fulltext, encoding="utf-8")
        (sources_dir / "test.md").write_text(
            "---\ntitle: Test article\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nraw_path: raw/papers/test.pdf\n---\n",
            encoding="utf-8",
        )
        manager = WikiSourceManager(self.cfg)
        empty_pdf_text = {"success": True, "page_texts": [""], "layout_page_texts": []}

        with patch.object(pdf, "extract_pdf", return_value=empty_pdf_text):
            result = Summarizer(self.cfg)._bound_source_abstract(manager, "ABCDEFGH")

        self.assertEqual(result["source_type"], "text")
        self.assertEqual(result["path"], "raw/papers/test-zotero-fulltext.txt")
        self.assertIn("digital tools change the situations", result["abstract"])

    def test_unopenable_pdf_only_tries_companion_text(self):
        root = Path(self.temp_dir.name)
        (root / "sources").mkdir()
        (root / "raw").mkdir()
        path = root / "raw" / "test.pdf"
        path.write_bytes(b"invalid pdf")
        (root / "sources" / "test.md").write_text(
            "---\ntitle: Test article\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nraw_path: raw/test.pdf\n---\n",
            encoding="utf-8",
        )
        manager = WikiSourceManager(self.cfg)
        failure = {"success": False, "error": "PDF 读取失败"}
        with patch.object(pdf, "extract_pdf", return_value=failure) as extract:
            result = Summarizer(self.cfg)._bound_source_abstract(manager, "ABCDEFGH")
        extract.assert_called_once_with(str(path), max_pages=12)
        self.assertEqual(result["error_code"], "source-pdf-extraction-failed")
        self.assertEqual(result["error"], failure["error"])
        self.assertIsNone(result["abstract"])

        abstract = (
            "研究比较了不同阅读任务中受试者对词语的回忆表现。"
            "结果显示，受试者在延迟测验中的回忆成绩与阅读时间相关。"
        )
        (root / "raw" / "test-zotero-fulltext.txt").write_text(
            f"摘要\n{abstract}\n关键词：阅读", encoding="utf-8"
        )
        with patch.object(pdf, "extract_pdf", return_value=failure) as extract:
            result = Summarizer(self.cfg)._bound_source_abstract(manager, "ABCDEFGH")
        extract.assert_called_once_with(str(path), max_pages=12)
        self.assertEqual(result["abstract"], abstract)
        self.assertEqual(result["source_type"], "text")
        self.assertEqual(result["path"], "raw/test-zotero-fulltext.txt")

    def test_bound_pdf_legacy_fulltext_txt_extracts_unlabelled_abstract_with_author_markers(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "test.pdf").write_bytes(b"pdf fixture")
        abstract = (
            "People externalize their autobiographical memories by creating representations that exist outside of their minds. "
            "Externalizations often serve personal and social functions, consistent with theorized functions of autobiographical memory. "
            "With new digital technologies, people are documenting more memories than ever and are sharing them with larger audiences. "
            "However, these technologies do not change the core cognitive processes involved in autobiographical memory, but instead "
            "present novel situations that affect how these processes are deployed. Smartphones allow events to be recorded as they "
            "unfold, thus directing attention and sometimes impairing memory. Social media increase the frequency of reviewing and "
            "sharing records which reactivate memories, potentially strengthening or updating them. Overall, externalization in the "
            "digital age changes what people attend to and remember about their own experiences."
        )
        fulltext = (
            "Review\nExternalizing autobiographical memories in the\ndigital age\n"
            "Emmaline Drew Eliseev1 and Elizabeth J. Marsh1,*\n"
            f"{abstract}\nCognition and the externalization of memories\n"
            "Humans have long externalized their personal memories."
        )
        (raw_dir / "test-zotero-fulltext.txt").write_text(fulltext, encoding="utf-8")
        (sources_dir / "test.md").write_text(
            "---\ntitle: Externalizing autobiographical memories in the digital age\n"
            "pageType: source\nid: source.test\nzotero_item_key: ABCDEFGH\n"
            "raw_path: raw/papers/test.pdf\n---\n",
            encoding="utf-8",
        )
        manager = WikiSourceManager(self.cfg)
        empty_pdf_text = {"success": True, "page_texts": [""], "layout_page_texts": []}

        with patch.object(pdf, "extract_pdf", return_value=empty_pdf_text) as extract_pdf:
            result = Summarizer(self.cfg)._bound_source_abstract(manager, "ABCDEFGH")

        self.assertEqual(result["source_type"], "text")
        self.assertEqual(result["path"], "raw/papers/test-zotero-fulltext.txt")
        self.assertEqual(result["abstract"], abstract)
        extract_pdf.assert_called_once()

    def test_summarize_replaces_ellipsized_zotero_abstract_with_bound_pdf_abstract(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "test.pdf").write_bytes(b"test fixture")
        (sources_dir / "test.md").write_text(
            "---\ntitle: Test article\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nraw_path: raw/papers/test.pdf\n---\n",
            encoding="utf-8",
        )
        manager = WikiSourceManager(self.cfg)
        zotero_abstract = "该研究检验自传体记忆的提取过程……"
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Test article",
                "itemType": "journalArticle",
                "abstractNote": zotero_abstract,
                "creators": [],
            },
        }
        extracted = {
            "success": True,
            "page_texts": ["Abstract\nThe complete abstract contains two sentences. It reports the main finding.\nKeywords: memory"],
            "image_ocr": [],
        }
        generated = {"one_sentence_summary": "完整摘要总结。", "key_points": ["完整摘要关键发现。"]}
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value={"key": "ATTACH01"}), \
                patch.object(pdf, "extract_pdf", return_value=extracted), \
                patch.object(summarizer := Summarizer(self.cfg), "_call_deepseek", return_value=generated) as call_deepseek:
            result = summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertEqual(result["abstract"], "The complete abstract contains two sentences. It reports the main finding.")
        self.assertEqual(result["zotero_abstract"], zotero_abstract)
        self.assertTrue(result["zotero_abstract_truncated"])
        call_deepseek.assert_called_once_with(result["abstract"])

    def test_summarize_prefers_materially_richer_bound_abstract_to_brief_zotero_abstract(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "test.pdf").write_bytes(b"test fixture")
        (sources_dir / "test.md").write_text(
            "---\ntitle: Test article\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: paper\n"
            "raw_path: raw/papers/test.pdf\n---\n",
            encoding="utf-8",
        )
        zotero_abstract = "Owing to search, people remember where information can be found."
        source_abstract = (
            "Four experiments examined how expected future access affects memory for information. "
            "When participants expected statements to remain available, they recalled less of the statements themselves. "
            "When they expected information to be erased, memory for its contents was better. "
            "A separate experiment found better recall for storage locations than statement details, although the tasks used unequal retrieval cues."
        )
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Test article",
                "itemType": "journalArticle",
                "abstractNote": zotero_abstract,
                "creators": [],
            },
            "identifiers": {"doi": "10.1234/example"},
        }
        extracted = {
            "success": True,
            "page_count": 1,
            "page_texts": [f"Test article\nAbstract\n{source_abstract}\nKeywords: memory"],
            "image_ocr": [],
        }
        generated = {"one_sentence_summary": "完整摘要总结。", "key_points": ["完整摘要关键发现。"]}
        summarizer = Summarizer(self.cfg)
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value={"key": "ATTACH01"}), \
                patch.object(pdf, "extract_pdf", return_value=extracted) as extract_pdf, \
                patch.object(summarizer, "_call_deepseek", return_value=generated) as call_deepseek:
            result = summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertEqual(result["abstract"], source_abstract)
        self.assertFalse(result["zotero_abstract_truncated"])
        self.assertTrue(result["zotero_abstract_incomplete_vs_source"])
        self.assertEqual(result["abstract_evidence_path"], "raw/papers/test.pdf")
        extract_pdf.assert_called_once()
        call_deepseek.assert_called_once_with(source_abstract)

    def test_summarize_extracts_structured_abstract_split_across_pdf_pages(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "test.pdf").write_bytes(b"test fixture")
        (sources_dir / "test.md").write_text(
            "---\ntitle: Test article\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: paper\n"
            "raw_path: raw/papers/test.pdf\n---\n",
            encoding="utf-8",
        )
        zotero_abstract = (
            "Objective: This study examined whether participants show a change in memory."
        )
        first_page = (
            "Test article\n\nAbstract\n"
            "Objective: This study examined whether participants show a change in memory.\n"
            "Method: Participants completed a controlled memory task while trained research assistants recorded recall accuracy, response latency, and confidence ratings in a laboratory, and the same counterbalanced procedure was used for every condition so that instructions and scoring remained consistent across all participants.\n\n"
        )
        second_page = (
            "Results: The experimental group recalled more target details than the control group.\n"
            "Conclusions: The findings indicate that the manipulation changed memory performance.\n"
            "Keywords: memory\n\n1. Introduction\n"
            "The introduction discusses the broader research context."
        )
        source_abstract = (
            "Objective: This study examined whether participants show a change in memory. "
            "Method: Participants completed a controlled memory task while trained research assistants recorded recall accuracy, response latency, and confidence ratings in a laboratory, and the same counterbalanced procedure was used for every condition so that instructions and scoring remained consistent across all participants. "
            "Results: The experimental group recalled more target details than the control group. "
            "Conclusions: The findings indicate that the manipulation changed memory performance."
        )
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Test article",
                "itemType": "journalArticle",
                "abstractNote": zotero_abstract,
                "creators": [],
            },
            "identifiers": {"doi": "10.1234/example"},
        }
        extracted = {
            "success": True,
            "page_count": 2,
            "page_texts": [first_page, second_page],
            "pdfplumber_page_texts": [first_page, second_page],
            "column_page_abstracts": [None, None],
            "layout_page_texts": [],
            "image_ocr": [],
        }
        generated = {"one_sentence_summary": "跨页摘要的完整结论。", "key_points": ["完整摘要结果。"]}
        summarizer = Summarizer(self.cfg)
        with (
            patch.object(WikiSourceManager, "zotero_item", return_value=item),
            patch.object(WikiSourceManager, "pdf", return_value={"key": "ATTACH01"}),
            patch.object(pdf, "extract_pdf", return_value=extracted),
            patch.object(summarizer, "_call_deepseek", return_value=generated) as call_deepseek,
        ):
            result = summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertEqual(result["abstract"], source_abstract)
        self.assertTrue(result["zotero_abstract_incomplete_vs_source"])
        self.assertEqual(result["abstract_evidence_path"], "raw/papers/test.pdf")
        call_deepseek.assert_called_once_with(source_abstract)

    def test_summarize_keeps_brief_zotero_abstract_without_richer_source_candidate(self):
        zotero_abstract = "Brief but valid abstract with one sentence."
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Test article",
                "itemType": "journalArticle",
                "abstractNote": zotero_abstract,
                "creators": [],
            },
            "identifiers": {"doi": "10.1234/example"},
        }
        generated = {"one_sentence_summary": "有效短摘要。", "key_points": ["依据短摘要整理。"]}
        summarizer = Summarizer(self.cfg)
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value=None), \
                patch.object(summarizer, "_call_deepseek", return_value=generated):
            result = summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertEqual(result["abstract_source"], "zotero_abstract")
        self.assertEqual(result["abstract"], zotero_abstract)
        self.assertFalse(result["zotero_abstract_incomplete_vs_source"])

    def test_extracts_unlabelled_abstract_after_previous_article_front_matter(self):
        title = "Google Effects on Memory: Cognitive Consequences of Having Information at Our Fingertips"
        abstract = (
            "The advent of the Internet has made access to information easy. The results of four studies suggest that difficult questions prime people to think about computers. "
            "When people expect future access to information, their recall of the information itself is lower. "
            "They show enhanced recall of where to access it. The Internet can function as an external or transactive memory system."
        )
        text = (
            "Previous article acknowledgments\nMaterials and Methods\n"
            "11 April 2011; accepted 21 June 2011\n"
            "Google Effects on Memory:\nCognitive Consequences of Having\nInformation at Our Fingertips\n"
            "Betsy Sparrow, 1* Jenny Liu, 2 Daniel M. Wegner 3\n"
            f"{abstract}\nI\nn a development that introduces the article body.\n"
            "The introduction continues with background on Internet access."
        )

        extracted = unlabelled_text_front_page_abstract(text, title)

        self.assertEqual(extracted, abstract)

    def test_summarize_does_not_use_ellipsized_zotero_abstract_without_complete_fallback(self):
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {"title": "Test", "itemType": "journalArticle", "abstractNote": "截断内容……"},
        }
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value=None), \
                patch.object(summarizer, "_call_deepseek") as call_deepseek:
            result = summarizer.summarize("ABCDEFGH")

        self.assertFalse(result["success"])
        self.assertTrue(result["zotero_abstract_truncated"])
        self.assertEqual(result["abstract"], None)
        self.assertIn("zotero-abstract-truncated", [error.get("code") for error in result["errors"] if isinstance(error, dict)])
        call_deepseek.assert_not_called()

    def test_summarize_rejects_unclosed_and_dangling_hyphen_abstracts(self):
        summarizer = Summarizer(self.cfg)
        incomplete_abstracts = [
            "We examined coffee intake and dementia risk (A",
            "Participants were divided into college-a",
        ]
        for abstract in incomplete_abstracts:
            with self.subTest(abstract=abstract):
                item = {
                    "key": "ABCDEFGH",
                    "data": {"title": "Test", "itemType": "journalArticle", "abstractNote": abstract},
                }
                with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                        patch.object(WikiSourceManager, "pdf", return_value=None), \
                        patch.object(summarizer, "_call_deepseek") as call_deepseek:
                    result = summarizer.summarize("ABCDEFGH")

                self.assertFalse(result["success"])
                self.assertTrue(result["zotero_abstract_truncated"])
                self.assertIsNone(result["abstract"])
                self.assertIn(
                    "zotero-abstract-truncated",
                    [error.get("code") for error in result["errors"] if isinstance(error, dict)],
                )
                call_deepseek.assert_not_called()

    def test_summarize_rejects_chinese_abstract_ending_in_unfinished_phrase(self):
        summarizer = Summarizer(self.cfg)
        abstract = "会议的宗旨是建立心理学专业共同"
        item = {
            "key": "ABCDEFGH",
            "data": {"title": "会议纪要", "itemType": "journalArticle", "abstractNote": abstract},
        }
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value=None), \
                patch.object(summarizer, "_call_deepseek") as call_deepseek:
            result = summarizer.summarize("ABCDEFGH")

        self.assertFalse(result["success"])
        self.assertTrue(result["zotero_abstract_truncated"])
        self.assertIsNone(result["abstract"])
        self.assertIn(
            "zotero-abstract-truncated",
            [error.get("code") for error in result["errors"] if isinstance(error, dict)],
        )
        call_deepseek.assert_not_called()

    def test_balanced_parentheses_and_complete_hyphenated_ending_are_not_truncated(self):
        self.assertFalse(abstract_appears_truncated(
            "Coffee (n = 500) and tea were compared in the cohort."
        ))
        self.assertFalse(abstract_appears_truncated(
            "A follow-up study found an association with long-term outcomes."
        ))

    def test_link_only_zotero_abstract_is_non_substantive(self):
        self.assertTrue(is_non_substantive_abstract(
            "http://linkinghub.elsevier.com/retrieve/pii/S0278262610001673"
        ))
        self.assertTrue(is_non_substantive_abstract(
            "[Publisher page](https://example.org/article)"
        ))
        self.assertTrue(is_non_substantive_abstract(
            '<a href="https://example.org/article">Read article</a>'
        ))
        self.assertFalse(is_non_substantive_abstract(
            "The study is available at https://example.org/article and tests recall."
        ))

    def test_summarize_uses_bound_abstract_for_link_only_zotero_abstract(self):
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Time perception and physiological arousal",
                "itemType": "journalArticle",
                "abstractNote": "http://linkinghub.elsevier.com/retrieve/pii/S0278262610001673",
                "creators": [],
            },
            "identifiers": {"doi": "10.1016/j.bandc.2010.11.012"},
        }
        source_abstract = (
            "This study tests how emotion regulation affects time perception and physiological arousal. "
            "Nineteen participants estimated neutral and negative sounds while skin conductance was recorded."
        )
        generated = {"one_sentence_summary": "研究发现情绪注意改变时距判断。", "key_points": ["实验记录皮肤电反应。"]}
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value={"key": "ATTACH01"}), \
                patch.object(summarizer, "_bound_source_abstract", return_value={
                    "abstract": source_abstract,
                    "path": "raw/papers/test.pdf",
                    "source_type": "pdf",
                }), \
                patch.object(summarizer, "_call_deepseek", return_value=generated) as call_deepseek:
            result = summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertTrue(result["zotero_abstract_non_substantive"])
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertEqual(result["abstract"], source_abstract)
        call_deepseek.assert_called_once_with(source_abstract)

    def test_summarize_uses_bound_abstract_instead_of_zotero_section_listing(self):
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Effect Sizes Based on Means",
                "itemType": "bookSection",
                "abstractNote": "This chapter contains sections titled: Introduction Raw mean difference Summary points",
                "creators": [],
            },
            "identifiers": {"doi": "10.1002/example.ch4"},
        }
        source_abstract = "This chapter explains effect size estimates for common study designs. It also describes when each metric is appropriate."
        generated = {"one_sentence_summary": "本章介绍效应量估计及适用条件。", "key_points": ["按研究设计选择估计公式。"]}
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value={"key": "ATTACH01"}), \
                patch.object(summarizer, "_bound_source_abstract", return_value={
                    "abstract": source_abstract,
                    "path": "raw/papers/test.pdf",
                    "source_type": "pdf",
                }), \
                patch.object(summarizer, "_call_deepseek", return_value=generated) as call_deepseek:
            result = summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertEqual(result["abstract"], source_abstract)
        self.assertTrue(result["zotero_abstract_non_substantive"])
        call_deepseek.assert_called_once_with(source_abstract)

    def test_short_chapter_title_fragment_is_non_substantive_and_allows_bound_pdf_fallback(self):
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Ego Identity: An Overview",
                "itemType": "bookSection",
                "abstractNote": "Ego Identity: An Overview - 1",
                "creators": [],
            },
            "identifiers": {},
        }
        source_abstract = (
            "This chapter reviews Erikson's theory of ego identity and Marcia's identity status model. "
            "It examines measurement, family relationships, development, and evidence from identity research."
        )
        generated = {"one_sentence_summary": "本章综述自我认同理论及身份地位研究。", "key_points": ["梳理理论与测量证据。"]}
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value={"key": "ATTACH01"}), \
                patch.object(summarizer, "_bound_source_abstract", return_value={
                    "abstract": source_abstract,
                    "path": "raw/books/chapter.pdf",
                    "source_type": "pdf",
                }) as bound_abstract, \
                patch.object(summarizer, "_call_deepseek", return_value=generated) as call_deepseek:
            result = summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["zotero_abstract_non_substantive"])
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertEqual(result["abstract"], source_abstract)
        self.assertTrue(bound_abstract.call_args.kwargs["allow_unlabelled"])
        call_deepseek.assert_called_once_with(source_abstract)

    def test_short_chapter_title_fragment_never_generates_without_pdf_abstract(self):
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Ego Identity: An Overview",
                "itemType": "bookSection",
                "abstractNote": "Ego Identity: An Overview - 1",
                "creators": [],
            },
            "identifiers": {},
        }
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value=None), \
                patch.object(summarizer, "_bound_source_abstract", return_value={
                    "abstract": None,
                    "path": "raw/books/chapter.pdf",
                    "error": "未发现独立摘要段",
                    "error_code": "source-pdf-abstract-not-found",
                }) as bound_abstract, \
                patch.object(summarizer, "_call_deepseek") as call_deepseek:
            result = summarizer.summarize("ABCDEFGH")

        self.assertFalse(result["success"])
        self.assertTrue(result["zotero_abstract_non_substantive"])
        self.assertIsNone(result["abstract"])
        self.assertTrue(bound_abstract.call_args.kwargs["allow_unlabelled"])
        self.assertIn(
            "source-pdf-abstract-not-found",
            [error.get("code") for error in result["errors"] if isinstance(error, dict)],
        )
        call_deepseek.assert_not_called()

    def test_summarize_rejects_zotero_section_listing_without_abstract_fallback(self):
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Effect Sizes Based on Means",
                "itemType": "bookSection",
                "abstractNote": "This chapter contains sections titled: Introduction Raw mean difference Summary points",
                "creators": [],
            },
            "identifiers": {},
        }
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value={"key": "ATTACH01"}), \
                patch.object(summarizer, "_bound_source_abstract", return_value={
                    "abstract": None,
                    "path": "raw/papers/test.pdf",
                    "error": "未发现摘要段",
                    "error_code": "source-pdf-abstract-not-found",
                }), \
                patch.object(summarizer, "_call_deepseek") as call_deepseek:
            result = summarizer.summarize("ABCDEFGH")

        self.assertFalse(result["success"])
        self.assertIsNone(result["abstract"])
        self.assertTrue(result["zotero_abstract_non_substantive"])
        self.assertIn(
            "zotero-abstract-non-substantive",
            [error.get("code") for error in result["errors"] if isinstance(error, dict)],
        )
        call_deepseek.assert_not_called()

    def test_summarize_rejects_publisher_only_book_description_without_fallback(self):
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "G88KQEWR",
            "data": {
                "title": "The Oxford Handbook of the Self",
                "itemType": "book",
                "abstractNote": '"The Oxford Handbook of the Self" published on by Oxford University Press.',
                "creators": [],
            },
            "identifiers": {},
        }
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value=None), \
                patch.object(summarizer, "_call_deepseek") as call_deepseek:
            result = summarizer.summarize("G88KQEWR")

        self.assertFalse(result["success"])
        self.assertTrue(result["zotero_abstract_non_substantive"])
        self.assertIsNone(result["abstract"])
        self.assertIn(
            "zotero-abstract-non-substantive",
            [error.get("code") for error in result["errors"] if isinstance(error, dict)],
        )
        call_deepseek.assert_not_called()

    def test_summarize_treats_null_sentinel_as_missing_and_uses_bound_pdf_abstract(self):
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {"title": "Test", "itemType": "journalArticle", "abstractNote": "null"},
            "identifiers": {},
        }
        source_abstract = "该研究比较拍摄照片与不拍照对记忆表现的影响。"
        generated = {"one_sentence_summary": "拍摄照片降低了测试中的记忆表现。", "key_points": ["该结果来自实验任务。"]}
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value={"key": "ATTACH01"}), \
                patch.object(summarizer, "_bound_source_abstract", return_value={
                    "abstract": source_abstract,
                    "path": "raw/papers/test.pdf",
                    "source_type": "pdf",
                }), \
                patch.object(summarizer, "_call_deepseek", return_value=generated) as call_deepseek:
            result = summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertEqual(result["zotero_abstract"], None)
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertEqual(result["abstract"], source_abstract)
        call_deepseek.assert_called_once_with(source_abstract)

    def test_summarize_rejects_null_sentinel_without_verified_fallback(self):
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {"title": "Test", "itemType": "journalArticle", "abstractNote": "null"},
            "identifiers": {},
        }
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value=None), \
                patch.object(summarizer, "_call_deepseek") as call_deepseek:
            result = summarizer.summarize("ABCDEFGH")

        self.assertFalse(result["success"])
        self.assertIsNone(result["abstract"])
        self.assertIsNone(result["abstract_source"])
        self.assertIn("zotero-abstract-missing-sentinel", [
            error.get("code") for error in result["errors"] if isinstance(error, dict)
        ])
        call_deepseek.assert_not_called()

    def test_summarize_does_not_treat_chapter_opening_as_abstract_for_toc_stub(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "chapter.txt").write_text(
            "Effect Sizes Based on Means\n"
            "Introduction\n"
            "When studies report means and standard deviations, the preferred effect size is usually the raw mean difference, "
            "the standardized mean difference, or the response ratio. These effect sizes are discussed in this chapter.\n"
            "Raw (unstandardized) mean difference D\n",
            encoding="utf-8",
        )
        (sources_dir / "chapter.md").write_text(
            "---\ntitle: Effect Sizes Based on Means\npageType: source\nid: source.chapter\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: book-chapter\nraw_path: raw/papers/chapter.txt\n---\n",
            encoding="utf-8",
        )
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Effect Sizes Based on Means",
                "itemType": "bookSection",
                "abstractNote": "This chapter contains sections titled: Introduction Raw mean difference Summary points",
                "creators": [],
            },
            "identifiers": {},
        }
        summarizer = Summarizer(self.cfg)
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value=None), \
                patch.object(summarizer, "_call_deepseek") as call_deepseek:
            result = summarizer.summarize("ABCDEFGH")

        self.assertFalse(result["success"])
        self.assertIsNone(result["abstract"])
        self.assertEqual(result["abstract_source"], None)
        self.assertEqual(result["errors"][-1]["code"], "source-text-abstract-not-found")
        call_deepseek.assert_not_called()

    def test_bound_pdf_abstract_prefers_candidate_with_recovered_word_boundaries(self):
        from types import SimpleNamespace

        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "test.pdf").write_bytes(b"test fixture")
        source_file = sources_dir / "test.md"
        source_file.write_text(
            "---\ntitle: Test article\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nraw_path: raw/papers/test.pdf\n---\n",
            encoding="utf-8",
        )
        extracted = {
            "success": True,
            "page_texts": ["Abstract\nTheage-relatedpositivityeffectmightbedrivenbyage differences.\nKeywords: memory"],
            "pdfplumber_page_texts": ["Abstract\nThe age-related positivity effect might be driven by age differences.\nKeywords: memory"],
            "layout_page_texts": [],
        }
        manager = SimpleNamespace(
            list=lambda: [{"zotero_item_key": "ABCDEFGH", "file": "test.md"}],
            sources_dir=sources_dir,
            wiki_root=Path(self.temp_dir.name),
        )
        with patch.object(pdf, "extract_pdf", return_value=extracted):
            result = Summarizer(self.cfg)._bound_source_abstract(manager, "ABCDEFGH")

        self.assertEqual(
            result["abstract"],
            "The age-related positivity effect might be driven by age differences.",
        )

    def test_bound_pdf_rejects_abstract_when_all_text_candidates_have_split_word_runs(self):
        from types import SimpleNamespace

        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "test.pdf").write_bytes(b"test fixture")
        source_file = sources_dir / "test.md"
        source_file.write_text(
            "---\ntitle: Test article\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nraw_path: raw/papers/test.pdf\n---\n",
            encoding="utf-8",
        )
        broken = (
            "Abstract\nThe m o r e f l e x i b l e visual memory representation contains semantic information.\n"
            "Keywords: memory"
        )
        extracted = {
            "success": True,
            "page_texts": [broken],
            "pdfplumber_page_texts": [broken],
            "layout_page_texts": [],
            "column_page_abstracts": [],
            "image_ocr": [],
        }
        manager = SimpleNamespace(
            list=lambda: [{"zotero_item_key": "ABCDEFGH", "file": "test.md"}],
            sources_dir=sources_dir,
            wiki_root=Path(self.temp_dir.name),
        )
        summarizer = Summarizer(self.cfg)
        with patch.object(pdf, "extract_pdf", return_value=extracted), \
                patch.object(summarizer, "_companion_source_text_abstract", return_value=None):
            result = summarizer._bound_source_abstract(manager, "ABCDEFGH")

        self.assertIsNone(result["abstract"])
        self.assertEqual(result["error_code"], "source-pdf-text-spacing-corrupted")

    def test_extract_pdf_uses_tighter_pdfplumber_word_spacing_tolerance(self):
        from types import ModuleType, SimpleNamespace

        pdf_path = Path(self.temp_dir.name) / "spacing.pdf"
        pdf_path.write_bytes(b"test fixture")
        tolerances = []

        class PdfPage:
            def extract_text(self, x_tolerance=None, layout=False):
                if layout:
                    return ""
                tolerances.append(x_tolerance)
                if x_tolerance <= 1.5:
                    return "Abstract\nAccording to Karl Popper\nKeywords: theory"
                return "Abstract\nAccordingto Karl Popper\nKeywords: theory"

        class PdfDocument:
            pages = [PdfPage()]

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

        pypdf = ModuleType("pypdf")
        reader = MagicMock()
        reader.__enter__.return_value.pages = [
            SimpleNamespace(extract_text=lambda: "Abstract\nAccordingto Karl Popper")
        ]
        pypdf.PdfReader = lambda _path: reader
        pdfplumber = ModuleType("pdfplumber")
        pdfplumber.open = lambda _path: PdfDocument()

        with patch.dict(sys.modules, {"pypdf": pypdf, "pdfplumber": pdfplumber}):
            result = pdf.extract_pdf(str(pdf_path), max_pages=1)

        self.assertTrue(result["success"])
        self.assertEqual(tolerances, [1.5])
        self.assertIn("According to Karl Popper", result["pdfplumber_page_texts"][0])

    def test_bound_pdf_abstract_searches_past_thesis_front_matter(self):
        from types import SimpleNamespace

        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "thesis.pdf").write_bytes(b"test fixture")
        (sources_dir / "thesis.md").write_text(
            "---\ntitle: 测试学位论文\npageType: source\nid: source.test-thesis\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: thesis\n"
            "raw_path: raw/papers/thesis.pdf\n---\n",
            encoding="utf-8",
        )
        abstract = (
            "摘 要\n本研究通过两项研究考察不同年龄群体在不同决策领域中的跨期选择。"
            "结果显示决策领域与年龄共同影响折扣率和眼动信息加工模式。"
            "研究讨论了目标相关性对老年人决策加工的可能影响。\n"
            "【关键字】：跨期选择；年龄差异；眼动技术"
        )
        extracted = {
            "success": True,
            "page_texts": ["论文封面与授权页"] * 5 + [abstract, "硕士学位论文正文不属于摘要。"],
            "layout_page_texts": [],
        }
        manager = SimpleNamespace(
            list=lambda: [{"zotero_item_key": "ABCDEFGH", "file": "thesis.md"}],
            sources_dir=sources_dir,
            wiki_root=Path(self.temp_dir.name),
        )
        with patch.object(pdf, "extract_pdf", return_value=extracted) as extract_pdf:
            result = Summarizer(self.cfg)._bound_source_abstract(manager, "ABCDEFGH")

        self.assertEqual(result["abstract"].split("【关键字】")[0].strip(), abstract.split("摘 要\n", 1)[1].split("【关键字】", 1)[0].strip())
        self.assertNotIn("硕士学位论文正文", result["abstract"])
        self.assertEqual(extract_pdf.call_args.kwargs["max_pages"], 12)
        self.assertFalse(extract_pdf.call_args.kwargs.get("ocr", False))

    def test_abstract_section_stops_at_chinese_key_word_heading(self):
        text = """摘 要
本文考察年龄差异和目标相关性对跨期选择的影响。结果显示不同决策领域中的折扣率模式存在年龄差异。
【关键字】：跨期选择；年龄差异
第1章 绪论
绪论正文不属于摘要。
"""

        result = abstract_section(text)

        self.assertEqual(
            result,
            "本文考察年龄差异和目标相关性对跨期选择的影响。结果显示不同决策领域中的折扣率模式存在年龄差异。",
        )

    def test_abstract_section_repairs_known_pdf_cid_possessives_and_copyright_footer(self):
        samples = [
            "Abstract\nThis review represents one(cid:1)s own actions versus others(cid:1) actions.\n"
            "(cid:1) 2003 Elsevier Inc. All rights reserved.",
            "Abstract\nThis review represents one /C213s own actions versus others /C213actions.\n"
            "/C2112003 Elsevier Inc. All rights reserved.",
            "Abstract\nThis review represents one\x01s own actions versus others\x01 actions.\n"
            "\x01 2003 Elsevier Inc. All rights reserved.",
        ]

        for sample in samples:
            with self.subTest(sample=sample):
                self.assertEqual(
                    abstract_section(sample),
                    "This review represents one's own actions versus others' actions.",
                )

    def test_summarize_uses_chinese_ocr_when_bound_pdf_has_no_extractable_abstract(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "scan.pdf").write_bytes(b"test fixture")
        (sources_dir / "scan.md").write_text(
            "---\ntitle: 测试论文\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: paper\n"
            "raw_path: raw/papers/scan.pdf\n---\n",
            encoding="utf-8",
        )
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "测试论文",
                "itemType": "journalArticle",
                "abstractNote": "",
                "creators": [],
            },
            "identifiers": {"doi": "10.1234/example"},
        }
        plain_extraction = {
            "success": True,
            "page_count": 3,
            "page_texts": ["", "", ""],
            "layout_page_texts": ["", "", ""],
            "image_ocr": [],
        }
        ocr_extraction = {
            "success": True,
            "page_count": 3,
            "page_texts": ["", "", ""],
            "image_ocr": [
                {
                    "page": 1,
                    "text": "摘要\n本文基于实验检验时间知觉中的注意调节过程，并报告相关脑电结果。\n"
                    "结果表明，注意分配影响时间判断。\n关键词\n时间知觉；注意",
                }
            ],
        }
        generated = {"one_sentence_summary": "测试总结。", "key_points": ["关键点"]}
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value={"key": "ATTACH01"}), \
                patch.object(
                    pdf,
                    "extract_pdf",
                    side_effect=[plain_extraction, ocr_extraction],
                ) as extract_pdf, \
                patch.object(summarizer, "_call_deepseek", return_value=generated):
            result = summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertEqual(result["abstract"], "本文基于实验检验时间知觉中的注意调节过程，并报告相关脑电结果。 结果表明，注意分配影响时间判断。")
        self.assertEqual(result["abstract_evidence_path"], "raw/papers/scan.pdf")
        self.assertEqual(extract_pdf.call_count, 2)
        self.assertEqual(extract_pdf.call_args_list[1].kwargs, {"ocr": True, "max_pages": 12})

    def test_pdf_ocr_reports_missing_tesseract_with_actionable_message(self):
        from pypdf import PdfWriter

        pdf_path = Path(self.temp_dir.name) / "scanned.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        with pdf_path.open("wb") as stream:
            writer.write(stream)

        with patch("researcher.reading.pdf.which", return_value=None):
            result = pdf.extract_pdf(str(pdf_path), ocr=True, max_pages=1)

        self.assertTrue(result["success"])
        self.assertIn("未找到 Tesseract OCR 可执行文件", result["image_ocr_error"])
        self.assertIn("--abstract", result["image_ocr_error"])

    def test_pdf_ocr_uses_available_languages_and_honors_page_limit(self):
        from types import SimpleNamespace

        from pypdf import PdfWriter

        pdf_path = Path(self.temp_dir.name) / "image-only.pdf"
        writer = PdfWriter()
        for _ in range(4):
            writer.add_blank_page(width=72, height=72)
        with pdf_path.open("wb") as stream:
            writer.write(stream)

        closed = []

        class FakeImage:
            def close(self):
                closed.append("image")

            def save(self, path):
                Path(path).write_bytes(b"image")

        class FakeBitmap:
            def close(self):
                closed.append("bitmap")

            def to_pil(self):
                return FakeImage()

        class FakePage:
            def close(self):
                closed.append("page")

            def render(self, scale):
                return FakeBitmap()

        class FakePdfiumDocument(list):
            def close(self):
                closed.append("document")

            def __init__(self, _path):
                super().__init__([FakePage() for _ in range(4)])

        responses = [
            SimpleNamespace(
                returncode=0,
                stdout="List of available languages in tessdata directory:\neng\nchi_sim\n",
                stderr="",
            ),
            SimpleNamespace(returncode=0, stdout="摘要页一", stderr=""),
            SimpleNamespace(returncode=0, stdout="摘要页二", stderr=""),
        ]
        with patch("researcher.reading.pdf.which", return_value="tesseract"), patch.dict(
            sys.modules,
            {"pypdfium2": SimpleNamespace(PdfDocument=FakePdfiumDocument)},
        ), patch("researcher.reading.pdf.run_process", side_effect=responses) as run:
            result = pdf.extract_pdf(str(pdf_path), ocr=True, max_pages=2)

        self.assertEqual(result["page_count"], 2)
        self.assertEqual([page["page"] for page in result["image_ocr"]], [1, 2])
        self.assertEqual(closed, ["image", "bitmap", "page"] * 2 + ["document"])
        self.assertEqual(run.call_count, 3)
        for call in run.call_args_list[1:]:
            self.assertEqual(call.args[0][-2:], ["-l", "chi_sim+eng"])
            self.assertFalse(Path(call.args[0][1]).parent.exists())

    def test_bound_pdf_abstract_reports_ocr_runtime_failure(self):
        from types import SimpleNamespace

        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "scan.pdf").write_bytes(b"test fixture")
        (sources_dir / "scan.md").write_text(
            "---\ntitle: 测试论文\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: paper\n"
            "raw_path: raw/papers/scan.pdf\n---\n",
            encoding="utf-8",
        )
        manager = SimpleNamespace(
            list=lambda: [{"zotero_item_key": "ABCDEFGH", "file": "scan.md"}],
            sources_dir=sources_dir,
            wiki_root=Path(self.temp_dir.name),
        )
        plain_extraction = {
            "success": True,
            "page_texts": [""],
            "layout_page_texts": [""],
        }
        ocr_failure = {
            "success": True,
            "image_ocr": [],
            "image_ocr_error": "Tesseract 未安装 chi_sim 或 eng 语言数据",
        }
        with patch.object(
            pdf,
            "extract_pdf",
            side_effect=[plain_extraction, ocr_failure],
        ):
            result = Summarizer(self.cfg)._bound_source_abstract(manager, "ABCDEFGH")

        self.assertIsNone(result["abstract"])
        self.assertEqual(result["error"], ocr_failure["image_ocr_error"])
        self.assertEqual(result["error_code"], "source-pdf-ocr-failed")

    def test_bound_searchable_pdf_without_abstract_does_not_attempt_ocr(self):
        from types import SimpleNamespace

        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "searchable.pdf").write_bytes(b"test fixture")
        (sources_dir / "searchable.md").write_text(
            "---\ntitle: 测试论文\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: paper\n"
            "raw_path: raw/papers/searchable.pdf\n---\n",
            encoding="utf-8",
        )
        manager = SimpleNamespace(
            list=lambda: [{"zotero_item_key": "ABCDEFGH", "file": "searchable.md"}],
            sources_dir=sources_dir,
            wiki_root=Path(self.temp_dir.name),
        )
        body_text = "This searchable PDF contains ordinary body text, but no abstract. " * 8
        text_extraction = {
            "success": True,
            "page_texts": [body_text],
            "pdfplumber_page_texts": [body_text],
            "layout_page_texts": [body_text],
        }
        with patch.object(pdf, "extract_pdf", return_value=text_extraction) as extract_pdf:
            result = Summarizer(self.cfg)._bound_source_abstract(manager, "ABCDEFGH")

        extract_pdf.assert_called_once_with(
            str(raw_dir / "searchable.pdf"), max_pages=pdf.PDF_ABSTRACT_SCAN_PAGES
        )
        self.assertIsNone(result["abstract"])
        self.assertEqual(result["error_code"], "source-pdf-abstract-not-found")

    def test_summarize_uses_unlabelled_layout_abstract_from_bound_source_pdf(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "test.pdf").write_bytes(b"test fixture")
        (sources_dir / "test.md").write_text(
            "---\ntitle: 测试文章\npageType: source\nid: source.test\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: paper\n"
            "raw_path: raw/papers/test.pdf\naliases:\n  - Test article\n---\n",
            encoding="utf-8",
        )
        layout_text = "\n".join(
            [
                "Journal of Memory",
                "Test article",
                "A. Author",
                "Example University",
                "       The degree to which self-reference affects encoding of personal information was investigated in two experiments.",
                "       Participants rated personality adjectives using structural, phonemic, semantic, and self-reference tasks.",
                "       They then completed an unexpected recall test. Self-referenced words were recalled better than words",
                "       encoded under the other tasks. These findings show that self-reference supports rich encoding and may",
                "       reflect use of a self-schema.",
                "   Introduction of the topic begins here in the left column.    The related literature begins in the right column.",
            ]
        )
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Test article",
                "itemType": "journalArticle",
                "abstractNote": "",
                "creators": [],
            },
            "identifiers": {"doi": "10.1234/example"},
        }
        generated = {"one_sentence_summary": "测试总结。", "key_points": ["关键点"]}
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value={"key": "ATTACH01"}), \
                patch.object(
                    pdf,
                    "extract_pdf",
                    return_value={
                        "success": True,
                        "page_count": 1,
                        "page_texts": [layout_text],
                        "layout_page_texts": [layout_text],
                        "image_ocr": [],
                    },
                ), \
                patch.object(summarizer, "_call_deepseek", return_value=generated):
            result = summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertIn("unexpected recall test", result["abstract"])
        self.assertNotIn("Introduction of the topic", result["abstract"])

    def test_abstract_section_extracts_chinese_fullwidth_heading(self):
        text = """［摘要］
中介效应分析与调节效应分析在经验研究中被广泛使用，但存在误用。本文讨论分析偏误及因果识别应用。
［关键词］
因果推断；中介效应；调节效应
一、引言
引言正文不属于摘要。
"""

        result = abstract_section(text)

        self.assertEqual(
            result,
            "中介效应分析与调节效应分析在经验研究中被广泛使用，但存在误用。本文讨论分析偏误及因果识别应用。",
        )

    def test_abstract_section_extracts_inline_spaced_chinese_heading(self):
        text = """社交网站使用与妒忌：向上社会比较的中介作用及自尊的调节作用
丁倩 张永欣 周宗奎
摘   要    采用方便抽样法对 630 名大学生进行问卷调查，探讨社交网站使用对妒忌的影响。结果表明，向上社会比较发挥部分中介作用，且低自尊学生的间接关联更强。
关键词    社交网站使用    向上社会比较    自尊    妒忌
1 引言
引言正文不属于摘要。
"""

        result = abstract_section(text)

        self.assertEqual(
            result,
            "采用方便抽样法对 630 名大学生进行问卷调查，探讨社交网站使用对妒忌的影响。结果表明，向上社会比较发挥部分中介作用，且低自尊学生的间接关联更强。",
        )

    def test_abstract_section_extracts_chinese_heading_followed_by_one_space(self):
        text = """跨期选择的性质探索
梁竹苑 刘欢
摘 要 跨期选择指人们对发生在不同时间点的价值做出的权衡与决策。大量研究证明，人们普遍对未来价值进行时间折扣，并据此与当前价值权衡。本研究构想拟通过实验室研究和全国调查探索相关机制。
关键词 跨期选择 时间折扣 决策效价
1 问题提出
正文不属于摘要。
"""

        result = abstract_section(text)

        self.assertEqual(
            result,
            "跨期选择指人们对发生在不同时间点的价值做出的权衡与决策。大量研究证明，人们普遍对未来价值进行时间折扣，并据此与当前价值权衡。本研究构想拟通过实验室研究和全国调查探索相关机制。",
        )

    def test_abstract_section_stops_at_inline_chinese_keywords(self):
        text = (
            "摘 要 跨期选择指人们对不同时间点的价值进行权衡。"
            "本项目拟结合实验室研究和全国调查检验相关机制。"
            " 关键词 跨期选择；时间折扣；决策效价\n"
            "1 问题提出\n正文不属于摘要。"
        )

        result = abstract_section(text)

        self.assertEqual(
            result,
            "跨期选择指人们对不同时间点的价值进行权衡。本项目拟结合实验室研究和全国调查检验相关机制。",
        )

    def test_abstract_section_stops_at_inline_bracketed_chinese_keywords(self):
        text = (
            "【摘要】 目的：探讨社会排斥和关系攻击的关系。"
            "方法：对657名高中生进行问卷调查。"
            "结果：社会排斥与关系攻击显著相关。"
            "结论：自尊起部分中介作用，内隐人格观起调节作用。"
            "【关键词】社会排斥；关系攻击；自尊；内隐人格观\n"
            "中图分类号：R395.2\n"
            "【Abstract】 English abstract must not be appended."
        )

        result = abstract_section(text)

        self.assertEqual(
            result,
            "目的：探讨社会排斥和关系攻击的关系。方法：对657名高中生进行问卷调查。"
            "结果：社会排斥与关系攻击显著相关。结论：自尊起部分中介作用，内隐人格观起调节作用。",
        )

    def test_abstract_section_stops_at_pipe_separated_keywords(self):
        abstract = (
            "This study examined how self-reference changes recognition experience. "
            "Self-referential encoding increased remember responses without improving overall recognition. "
            "The authors also tested whether this pattern persisted after delays and under incidental as well as intentional learning conditions. "
            "The study compared these judgments with low-self-reference tasks and examined the results after different retention intervals."
        )
        text = "Abstract\n" + abstract + "\nself-knowledge | fMRI | personality judgement | traits | social networks\nIntroduction\nBody text."

        self.assertEqual(abstract_section(text), abstract)

    def test_abstract_section_removes_thesis_running_header_and_roman_page_number(self):
        text = """摘要
本研究考察跨期选择领域差异，结果表明年龄与决策领域共同影响折扣率。
硕士学位论文
II
老年人对高目标相关领域表现出不同的信息加工模式。
【关键字】：跨期选择；年龄差异
英文摘要不应进入结果。
"""

        result = abstract_section(text)

        self.assertEqual(
            result,
            "本研究考察跨期选择领域差异，结果表明年龄与决策领域共同影响折扣率。 老年人对高目标相关领域表现出不同的信息加工模式。",
        )
        self.assertNotIn("硕士学位论文", result)
        self.assertNotIn("英文摘要", result)

    def test_abstract_section_stops_at_key_points_before_multilevel_intro(self):
        abstract = (
            "This review surveys memory offloading research and considers decisions "
            "to offload and consequences for performance."
        )
        text = (
            "Offloading memory: A review\nAbstract\n"
            + abstract
            + "\nKey points\nPeople use external supports.\n"
            "4.24.1 Introduction\nThe chapter continues here."
        )

        result = abstract_section(text)

        self.assertEqual(result, abstract)

    def test_abstract_section_stops_at_multilevel_numbered_introduction(self):
        abstract = "This review surveys memory offloading research and its consequences for remembering."
        text = "Abstract\n" + abstract + "\n4.24.1 Introduction\nThe chapter continues here."

        result = abstract_section(text)

        self.assertEqual(result, abstract)

    def test_abstract_section_stops_at_annual_reviews_advance_footer(self):
        abstract = (
            "I present the case for viewing human memory as a set of dynamic processes rather than as "
            "structural entities or memory stores. This perspective stems largely from the construct "
            "of levels of processing and discusses memory research, cognitive aging, divided attention, "
            "consolidation, bilingualism, and neural bases."
        )
        text = (
            "Abstract\n" + abstract + "\n1.1\n"
            "Review in Advance first posted on \nJuly 5, 2019. (Changes may still occur before final publication.)\n"
            "Annu. Rev. Psychol. 2020.71. Downloaded from www.annualreviews.org\n"
            "Contents\nINTRODUCTION ........................................ 1.2\n"
            "The main text begins here."
        )

        result = abstract_section(text)

        self.assertEqual(result, abstract)
        self.assertNotIn("1.1", result)
        self.assertNotIn("Review in Advance", result)
        self.assertNotIn("Contents", result)

    def test_abstract_section_extracts_annual_reviews_inline_heading_and_removes_metadata(self):
        abstract = (
            "I present the case for viewing human memory as a set of dynamic processes rather than as "
            "structural entities or memory stores. This perspective stems largely from the construct "
            "of levels of processing, reflecting on cognitive aging and neural bases."
        )
        text = (
            "https://doi.org/10.1146/annurev-psych-010419-051027 Abstract\n"
            "Copyright © 2020 by Annual Reviews. "
            "I present the case for viewing human memory as a set of dynamic processes\n"
            "All rights reserved\n"
            "rather than as structural entities or memory stores. This perspective stems largely from the construct "
            "of levels of processing,reflecting on cognitive aging and neural bases.\n"
            "1.1\nReview in Advance first posted on \nJuly 5, 2019.\nContents\n"
        )

        result = abstract_section(text)

        self.assertEqual(result, abstract)
        self.assertNotIn("Copyright", result)
        self.assertNotIn("All rights reserved", result)
        self.assertNotIn("Contents", result)

    def test_abstract_section_extracts_structured_abstract_without_abstract_heading(self):
        text = """Introduction: Digital collections can accumulate faster than people can review or delete them. This study examines whether this behavior relates to everyday cognitive failures and tests fatigue as an explanatory pathway.
Method: A survey of university students measured digital hoarding, fatigue, mindfulness, and cognitive failures. The proposed mediation and moderation models were tested with regression analyses and bootstrap confidence intervals.
Results: Digital hoarding was positively associated with cognitive failures. Fatigue accounted for part of this association, while mindfulness moderated the direct association and the relation between digital hoarding and fatigue.
Discussion: The findings describe cross-sectional associations and do not establish causal direction. The sample consisted only of university students and all measures were self-reported.
KEYWORDS
digital hoarding; fatigue; mindfulness
1 Introduction
The main text begins here and is not part of the abstract.
"""

        result = abstract_section(text)

        self.assertIsNotNone(result)
        self.assertIn("Introduction: Digital collections", result)
        self.assertIn("Results: Digital hoarding was positively associated", result)
        self.assertIn("Discussion: The findings describe cross-sectional", result)
        self.assertNotIn("The main text begins here", result)

    def test_unlabelled_text_abstract_stops_at_first_body_heading(self):
        abstract = (
            "Research on decision making under uncertainty has been strongly influenced by the documentation of "
            "numerous expected utility anomalies that violate the expected utility axioms. The relative lack of "
            "progress on intertemporal choice is partly due to the absence of discounted utility anomalies. We "
            "enumerate these anomalies and propose a model that accounts for them and discuss implications for "
            "savings behavior, discount-rate estimation, and choice framing effects."
        )
        text = (
            "ANOMALIES IN INTERTEMPORAL CHOICE: EVIDENCE\nAND AN INTERPRETATION*\n"
            "GEORGE LOEWENSTEIN AND DRAZEN PRELEC\n"
            + abstract
            + "\nI. INTRODUCTION\nSince its introduction by Samuelson in 1937, the discounted utility model has dominated analysis."
        )

        result = unlabelled_text_front_page_abstract(
            text,
            "Anomalies in intertemporal choice: Evidence and an interpretation",
        )

        self.assertEqual(result, abstract)

    def test_unlabelled_text_abstract_accepts_unlisted_section_heading_after_long_paragraph(self):
        abstract = (
            "People externalize their autobiographical memories by creating representations that exist outside of their minds. "
            "Externalizations often serve personal and social functions, consistent with theorized functions of autobiographical memory. "
            "With new digital technologies, people are documenting more memories than ever and are sharing them with larger audiences. "
            "However, these technologies do not change the core cognitive processes involved in autobiographical memory, but instead "
            "present novel situations that affect how these processes are deployed. Smartphones allow events to be recorded as they "
            "unfold, thus directing attention and sometimes impairing memory. Social media increase the frequency of reviewing and "
            "sharing records which reactivate memories, potentially strengthening or updating them. Overall, externalization in the "
            "digital age changes what people attend to and remember about their own experiences."
        )
        text = (
            "Review\nExternalizing autobiographical memories in the\ndigital age\n"
            "Emmaline Drew Eliseev1 and Elizabeth J. Marsh1,*\n"
            f"{abstract}\nCognition and the externalization of memories\n"
            "Humans have long externalized their personal memories by creating representations outside of their minds."
        )

        result = unlabelled_text_front_page_abstract(
            text,
            "Externalizing autobiographical memories in the digital age",
        )

        self.assertEqual(result, abstract)

    def test_unlabelled_text_abstract_skips_author_line_with_superscript_markers(self):
        abstract = (
            "People externalize their autobiographical memories by creating representations that exist outside of their minds. "
            "Externalizations often serve personal and social functions, consistent with theorized functions of autobiographical memory. "
            "With new digital technologies, people are documenting more memories than ever and are sharing them with larger audiences. "
            "However, these technologies do not change the core cognitive processes involved in autobiographical memory, but instead "
            "present novel situations that affect how these processes are deployed. Smartphones allow events to be recorded as they "
            "unfold, thus directing attention and sometimes impairing memory. Social media increase the frequency of reviewing and "
            "sharing records which reactivate memories, potentially strengthening or updating them. Overall, externalization in the "
            "digital age changes what people attend to and remember about their own experiences."
        )
        text = (
            "Review\nExternalizing autobiographical memories in the\ndigital age\n"
            "Emmaline Drew Eliseev1 and Elizabeth J. Marsh1,*\n"
            f"{abstract}\nCognition and the externalization of memories\n"
            "Humans have long externalized their personal memories."
        )

        result = unlabelled_text_front_page_abstract(
            text,
            "Externalizing autobiographical memories in the digital age",
        )

        self.assertEqual(result, abstract)

    def test_unlabelled_text_abstract_stops_at_pipe_keywords_before_long_introduction(self):
        title = "The neural representation of self is recapitulated in the brains of friends: A round-robin fMRI study"
        abstract = (
            "Humans continually form and update impressions of each other's identities. "
            "This study examined a close-knit network of friends using a round-robin trait evaluation task. "
            "The results show that multivoxel activity patterns during self-referential thought are correlated "
            "with friends' patterns when they think about the same person. "
            "The similarity was also associated with behavioral agreement measured in a separate session. "
            "These findings suggest that person perception may be reflected in shared neural representations."
        )
        text = (
            "The Neural Representation of Self is Recapitulated in the Brains of Friends:\n"
            "A Round-Robin fMRI Study\nRobert S. Chavez1 and Dylan D. Wagner2\n"
            "Department of Psychology, University of Oregon; Department of Psychology, The Ohio State University\n"
            + abstract
            + "\nself-knowledge | fMRI | personality judgement | traits | social networks\n"
            + "This long introduction discusses prior research and theoretical background. " * 80
            + "\nMethods\nThe article methods begin here."
        )

        result = unlabelled_text_front_page_abstract(text, title)

        self.assertEqual(result, abstract)

    def test_unlabelled_text_abstract_rejects_short_preamble_before_heading(self):
        text = (
            "Test article\nA. Author\nA brief note.\nI. INTRODUCTION\n"
            "This is the article body and should not be returned as an abstract."
        )

        result = unlabelled_text_front_page_abstract(text, "Test article")

        self.assertIsNone(result)

    def test_unlabelled_layout_abstract_requires_a_clear_body_boundary(self):
        layout_text = "\n".join(
            [
                "Test article",
                "A. Author",
                "       The study examined self-reference and memory.",
                "       Results showed a difference between conditions.",
            ]
        )

        result = layout.unlabelled_front_page_abstract(layout_text, "Test article")

        self.assertIsNone(result)

    def test_unlabelled_layout_abstract_supports_chinese_text(self):
        layout_text = "\n".join(
            [
                "记忆研究期刊",
                "自我参照与个人信息编码",
                "张三",
                "某大学心理学系",
                "         本研究考察自我参照加工是否能够改善个人信息的编码与记忆表现，并通过两项实验比较结构、语义以及自我参照判断任务的效果，同时记录参与者随后完成的意外自由回忆成绩。",
                "         结果显示，自我参照条件下的词语回忆优于其他判断条件；研究结果支持自我参照为个人信息提供丰富编码的观点。",
                "    引言正文开始介绍既有理论和此前研究，以及本研究对相关现象的研究背景与问题。    右侧栏进一步介绍实验背景、研究目的和任务流程，并说明主要假设及结果分析方案。",
            ]
        )

        result = layout.unlabelled_front_page_abstract(layout_text, "自我参照与个人信息编码")

        self.assertIsNotNone(result)
        self.assertIn("两项实验", result)
        self.assertNotIn("引言正文", result)

    def test_unlabelled_theoretical_abstract_stops_before_split_drop_cap(self):
        layout_text = """Journal running header
The episodic buffer: a

new component of
working memory?
Alan Baddeley
In 1974, Baddeley and Hitch proposed a three-component model of working memory. Over the years, this framework has helped explain findings from normal adults, neuropsychological research, development, and neuroimaging. However, several phenomena are not readily captured by the original model. This paper outlines those phenomena and proposes a fourth component, the episodic buffer. It is a limited-capacity system that temporarily stores information in a multimodal code. The buffer can bind information from subsidiary systems and long-term memory into a unitary episodic representation. Conscious awareness is assumed to be the principal mode of retrieval. The revised model emphasizes integration of information rather than isolation of subsystems, providing a better basis for understanding complex executive control in working memory.
T
heoretical structures within cognitive science come in different forms and introduce the main text.
"""

        result = layout.unlabelled_front_page_abstract(
            layout_text,
            "The episodic buffer: a new component of working memory",
        )

        self.assertIsNotNone(result)
        self.assertIn("proposes a fourth component, the episodic buffer", result)
        self.assertTrue(result.endswith("complex executive control in working memory."))
        self.assertNotIn("Theoretical structures within cognitive science", result)

    def test_summarize_does_not_choose_between_duplicate_bound_source_pdfs(self):
        sources_dir = Path(self.temp_dir.name) / "sources"
        raw_dir = Path(self.temp_dir.name) / "raw" / "papers"
        sources_dir.mkdir()
        raw_dir.mkdir(parents=True)
        (raw_dir / "test.pdf").write_bytes(b"test fixture")
        for name in ("one.md", "two.md"):
            (sources_dir / name).write_text(
                "---\ntitle: Duplicate\npageType: source\nid: source.duplicate\n"
                "zotero_item_key: ABCDEFGH\nzotero_type: paper\n"
                "raw_path: raw/papers/test.pdf\n---\n",
                encoding="utf-8",
            )
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {"title": "Test article", "itemType": "journalArticle", "abstractNote": ""},
            "identifiers": {},
        }
        with patch.object(WikiSourceManager, "zotero_item", return_value=item), \
                patch.object(WikiSourceManager, "pdf", return_value=None), \
                patch.object(pdf, "extract_pdf") as extract_pdf:
            result = summarizer.summarize("ABCDEFGH")

        self.assertFalse(result["success"])
        self.assertIsNone(result["abstract_source"])
        extract_pdf.assert_not_called()

    def test_manage_add_source_does_not_emit_source_ids(self):
        manager = WikiSourceManager(self.cfg)

        result = manager.source(
            source_id="source.test",
            page_title="Test article",
            paper_title="Test article",
            item_key="ABCDEFGH",
            citekey=None,
            attachment=None,
            item_type="paper",
            doi="10.1234/example",
            raw_path=None,
            creators=["Author"],
            year="2024",
            publication="Journal",
            volume="1",
            issue="2",
            pages="3-4",
            abstract="Abstract",
            url=None,
        )

        self.assertNotIn("sourceIds:", result)
        self.assertIn("zotero_item_key: ABCDEFGH", result)

    def test_zotero_note_import_does_not_emit_source_ids(self):
        manager = WikiSourceManager(self.cfg)
        note = {"key": "NOTEKEY1", "data": {"note": "Imported note"}}
        parent = {
            "key": "ABCDEFGH",
            "data": {"title": "Parent article", "itemType": "journalArticle", "DOI": "10.1234/example"},
        }

        result = manager.zotero_note_synthesis(note, parent, "Imported synthesis")

        self.assertNotIn("sourceIds:", result)
        self.assertIn("zotero_refs:", result)
        self.assertIn("key: ABCDEFGH", result)

    def test_interoperability_updates_do_not_propose_source_ids(self):
        manager = InteroperabilityManager(WikiSourceManager(self.cfg))
        item = {
            "key": "ABCDEFGH",
            "title": "Test article",
            "citekey": None,
            "data": {"itemType": "journalArticle", "title": "Test article"},
            "identifiers": {"doi": "10.1234/example"},
        }

        result = manager._zotero_fields(item)

        self.assertNotIn("sourceIds", result)
        self.assertEqual(result["zotero_doi"], "10.1234/example")

    def test_refresh_keeps_verified_subtype_for_broad_zotero_item_type(self):
        manager = InteroperabilityManager(WikiSourceManager(self.cfg))
        item = {
            "key": "ABCDEFGH",
            "title": "R methods notes",
            "citekey": None,
            "data": {"itemType": "report"},
            "identifiers": {"doi": ""},
        }
        source = {"metadata": {"zotero_type": "lecture-notes"}}

        result = manager._zotero_fields(item, source)

        self.assertEqual(result["zotero_type"], "lecture-notes")
        item["data"]["itemType"] = "journalArticle"
        source["metadata"]["zotero_type"] = "review"
        self.assertEqual(manager._zotero_fields(item, source)["zotero_type"], "review")
        item["data"]["itemType"] = "manuscript"
        source["metadata"]["zotero_type"] = "thesis"
        self.assertEqual(manager._zotero_fields(item, source)["zotero_type"], "thesis")
        item["data"]["itemType"] = "report"
        source["metadata"]["zotero_type"] = "dataset"
        self.assertEqual(manager._zotero_fields(item, source)["zotero_type"], "dataset")

    def test_book_section_and_report_are_not_classified_as_papers(self):
        wiki = WikiSourceManager(self.cfg)
        manager = InteroperabilityManager(wiki)
        self.assertEqual(wiki.kind("bookSection"), "book-chapter")
        self.assertEqual(wiki.kind("report"), "report")
        self.assertEqual(wiki.kind("thesis"), "thesis")
        item = {
            "key": "ABCDEFGH",
            "title": "Book chapter",
            "citekey": None,
            "data": {"itemType": "bookSection"},
            "identifiers": {"doi": ""},
        }
        self.assertEqual(manager._zotero_fields(item)["zotero_type"], "book-chapter")

    def test_unknown_zotero_types_are_not_classified_as_papers(self):
        wiki = WikiSourceManager(self.cfg)
        manager = InteroperabilityManager(wiki)
        item = {
            "key": "ABCDEFGH",
            "title": "ACT-R software",
            "citekey": None,
            "data": {"itemType": "blogPost", "title": "ACT-R software"},
            "identifiers": {"doi": ""},
        }

        self.assertIsNone(wiki.kind("blogPost"))
        self.assertNotIn("zotero_type", manager._zotero_fields(item))
        self.assertIsNone(Summarizer._source_type("blogPost"))

    def test_summarize_keeps_creator_roles_separate(self):
        summarizer = Summarizer(self.cfg)
        item = {
            "key": "ABCDEFGH",
            "data": {
                "itemType": "book",
                "title": "Translated book",
                "creators": [
                    {"creatorType": "author", "name": "Original Author"},
                    {"creatorType": "translator", "name": "Translator"},
                    {"creatorType": "editor", "name": "Editor"},
                ],
            },
        }

        result = summarizer._bibliography(item)

        self.assertEqual(result["authors"], ["Original Author"])
        self.assertEqual(result["other_contributors"], [
            {"role": "translator", "name": "Translator"},
            {"role": "editor", "name": "Editor"},
        ])

    def test_summarize_preserves_isbn_separators_in_bibliography(self):
        item = {
            "key": "ABCDEFGH",
            "data": {
                "itemType": "book",
                "title": "Practical Meta-Analysis",
                "ISBN": "9780761921677; 9780761921684",
            },
            "identifiers": {"isbn": "97807619216779780761921684"},
        }

        bibliography = Summarizer(self.cfg)._bibliography(item)

        self.assertEqual(bibliography["isbn"], "9780761921677; 9780761921684")

    def test_summarize_removes_entire_signed_url_query_from_bibliography(self):
        item = {
            "key": "ABCDEFGH",
            "data": {
                "itemType": "journalArticle",
                "title": "Example",
                "url": "https://example.org/paper.pdf?X-Amz-Credential=secret&X-Amz-Signature=private&X-Amz-Expires=60",
            },
        }

        bibliography = Summarizer(self.cfg)._bibliography(item)

        self.assertEqual(bibliography["url"], "https://example.org/paper.pdf")

    def test_summarize_removes_auth_query_credentials_but_keeps_public_parameters(self):
        url = "https://example.org/item?id=123&access_token=private&view=full"

        result = Summarizer._safe_bibliography_url(url)

        self.assertEqual(result, "https://example.org/item?id=123&view=full")

    def test_summarize_removes_url_userinfo_and_preserves_regular_url(self):
        result = Summarizer._safe_bibliography_url("https://alice:private@example.org/item?view=full#abstract")

        self.assertEqual(result, "https://example.org/item?view=full#abstract")

    def test_summarize_splits_comma_separated_authors_stored_in_one_zotero_creator(self):
        item = {
            "key": "ABCDEFGH",
            "data": {
                "itemType": "bookSection",
                "title": "Theory of Mind and Moral Cognition",
                "creators": [{
                    "creatorType": "author",
                    "firstName": "Kristin Hansen Lagattuta, Hannah J.",
                    "lastName": "Kramer",
                }],
            },
        }

        bibliography = Summarizer(self.cfg)._bibliography(item)

        self.assertEqual(bibliography["authors"], ["Lagattuta, Kristin Hansen", "Kramer, Hannah J."])

    def test_summarize_does_not_split_an_individual_comma_separated_given_name(self):
        item = {
            "key": "ABCDEFGH",
            "data": {
                "itemType": "bookSection",
                "title": "A Book Chapter",
                "creators": [{
                    "creatorType": "author",
                    "firstName": "Jean, Luc",
                    "lastName": "Picard",
                }],
            },
        }

        bibliography = Summarizer(self.cfg)._bibliography(item)

        self.assertEqual(bibliography["authors"], ["Picard, Jean, Luc"])

    def test_summarize_classifies_book_section_and_report(self):
        self.assertEqual(Summarizer._source_type("bookSection"), "book-chapter")
        self.assertEqual(Summarizer._source_type("report"), "report")
        self.assertEqual(Summarizer._source_type("thesis"), "thesis")

    def test_summarize_preserves_verified_thesis_subtype_for_manuscript(self):
        summarizer = Summarizer(self.cfg)
        summarizer._existing_source_metadata = lambda _key: {"zotero_type": "thesis"}
        self.assertEqual(summarizer._existing_source_type("ABCDEFGH", "manuscript"), "thesis")

    def test_summarize_infers_explicit_journal_article_subtypes(self):
        self.assertEqual(
            Summarizer._source_type(
                "journalArticle",
                "Parental ADHD symptoms and parenting behaviors: A meta-analytic review",
            ),
            "meta-analysis",
        )
        self.assertEqual(
            Summarizer._source_type("journalArticle", "A systematic review of parenting research"),
            "review",
        )
        self.assertEqual(
            Summarizer._source_type("journalArticle", "Parenting outcomes", "We conducted a meta-analysis."),
            "meta-analysis",
        )
        self.assertEqual(Summarizer._source_type("journalArticle", "Parenting outcomes"), "paper")

    def test_manage_json_preserves_yaml_timestamp(self):
        stamp = datetime(2026, 10, 17, 8, 0, tzinfo=timezone(timedelta(hours=8)))
        self.assertEqual(json.loads(json.dumps({"createdAt": stamp}, default=json_default)),
                         {"createdAt": "2026-10-17T08:00:00+08:00"})


if __name__ == "__main__":
    unittest.main()
