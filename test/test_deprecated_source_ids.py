import tempfile
import unittest
import json
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from scripts.main import json_default
from scripts.manage.manager import WikiSourceManager
from scripts.manage.interoperability import InteroperabilityManager
from scripts.summarize.summarizer import Summarizer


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

    def test_summarize_retries_once_to_correct_english_prose(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key"}})
        responses = [
            self._deepseek_http_response("研究 largely 支持该结论。", ["该结果 largely 稳健。"]),
            self._deepseek_http_response("研究总体支持该结论。", ["该结果总体稳健。"]),
        ]

        with patch("scripts.summarize.summarizer.urllib.request.urlopen", side_effect=responses) as complete:
            result = summarizer._call_deepseek("已核验摘要")

        self.assertEqual(complete.call_count, 2)
        self.assertEqual(result["one_sentence_summary"], "研究总体支持该结论。")
        self.assertEqual(result["key_points"], ["该结果总体稳健。"])
        retry_request = complete.call_args_list[1].args[0]
        retry_payload = json.loads(retry_request.data.decode("utf-8"))
        retry_prompt = "\n".join(message["content"] for message in retry_payload["messages"])
        self.assertIn("普通英文", retry_prompt)
        self.assertIn("保留", retry_prompt)

    def test_summarize_rejects_english_prose_after_two_retries(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key"}})
        response = self._deepseek_http_response("研究 largely 支持该结论。", ["该结果 largely 稳健。"])

        with patch("scripts.summarize.summarizer.urllib.request.urlopen", side_effect=[response, response, response]) as complete:
            with self.assertRaisesRegex(RuntimeError, "after two language-only retries"):
                summarizer._call_deepseek("已核验摘要")

        self.assertEqual(complete.call_count, 3)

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
                patch.object(Summarizer, "_extract_pdf", return_value=extracted), \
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
                patch.object(Summarizer, "_extract_pdf", return_value=extracted), \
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
                patch.object(Summarizer, "_extract_pdf", return_value=extracted), \
                patch.object(summarizer := Summarizer(self.cfg), "_call_deepseek", return_value=generated) as call_deepseek:
            result = summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertEqual(result["abstract"], "The complete abstract contains two sentences. It reports the main finding.")
        self.assertEqual(result["zotero_abstract"], zotero_abstract)
        self.assertTrue(result["zotero_abstract_truncated"])
        call_deepseek.assert_called_once_with(result["abstract"])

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
        with patch.object(Summarizer, "_extract_pdf", return_value=extracted):
            result = Summarizer(self.cfg)._bound_source_abstract(manager, "ABCDEFGH")

        self.assertEqual(
            result["abstract"],
            "The age-related positivity effect might be driven by age differences.",
        )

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
        pypdf.PdfReader = lambda _path: SimpleNamespace(
            pages=[SimpleNamespace(extract_text=lambda: "Abstract\nAccordingto Karl Popper")]
        )
        pdfplumber = ModuleType("pdfplumber")
        pdfplumber.open = lambda _path: PdfDocument()

        with patch.dict(sys.modules, {"pypdf": pypdf, "pdfplumber": pdfplumber}):
            result = Summarizer(self.cfg)._extract_pdf(str(pdf_path), max_pages=1)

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
        with patch.object(Summarizer, "_extract_pdf", return_value=extracted) as extract_pdf:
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

        result = Summarizer._abstract_section(text)

        self.assertEqual(
            result,
            "本文考察年龄差异和目标相关性对跨期选择的影响。结果显示不同决策领域中的折扣率模式存在年龄差异。",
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
                    Summarizer,
                    "_extract_pdf",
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

        with patch("shutil.which", return_value=None):
            result = Summarizer(self.cfg)._extract_pdf(str(pdf_path), ocr=True, max_pages=1)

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

        class FakeImage:
            def save(self, path):
                Path(path).write_bytes(b"image")

        class FakeBitmap:
            def to_pil(self):
                return FakeImage()

        class FakePage:
            def render(self, scale):
                return FakeBitmap()

        class FakePdfiumDocument(list):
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
        with patch("shutil.which", return_value="tesseract"), patch.dict(
            sys.modules,
            {"pypdfium2": SimpleNamespace(PdfDocument=FakePdfiumDocument)},
        ), patch("subprocess.run", side_effect=responses) as run:
            result = Summarizer(self.cfg)._extract_pdf(str(pdf_path), ocr=True, max_pages=2)

        self.assertEqual(result["page_count"], 2)
        self.assertEqual([page["page"] for page in result["image_ocr"]], [1, 2])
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
            Summarizer,
            "_extract_pdf",
            side_effect=[plain_extraction, ocr_failure],
        ):
            result = Summarizer(self.cfg)._bound_source_abstract(manager, "ABCDEFGH")

        self.assertIsNone(result["abstract"])
        self.assertEqual(result["error"], ocr_failure["image_ocr_error"])
        self.assertEqual(result["error_code"], "source-pdf-ocr-failed")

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
                    Summarizer,
                    "_extract_pdf",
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

        result = Summarizer._abstract_section(text)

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

        result = Summarizer._abstract_section(text)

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

        result = Summarizer._abstract_section(text)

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

        result = Summarizer._abstract_section(text)

        self.assertEqual(
            result,
            "跨期选择指人们对不同时间点的价值进行权衡。本项目拟结合实验室研究和全国调查检验相关机制。",
        )

    def test_abstract_section_stops_at_pipe_separated_keywords(self):
        abstract = (
            "This study examined how self-reference changes recognition experience. "
            "Self-referential encoding increased remember responses without improving overall recognition. "
            "The authors also tested whether this pattern persisted after delays and under incidental as well as intentional learning conditions. "
            "The study compared these judgments with low-self-reference tasks and examined the results after different retention intervals."
        )
        text = "Abstract\n" + abstract + "\nself-knowledge | fMRI | personality judgement | traits | social networks\nIntroduction\nBody text."

        self.assertEqual(Summarizer._abstract_section(text), abstract)

    def test_abstract_section_removes_thesis_running_header_and_roman_page_number(self):
        text = """摘要
本研究考察跨期选择领域差异，结果表明年龄与决策领域共同影响折扣率。
硕士学位论文
II
老年人对高目标相关领域表现出不同的信息加工模式。
【关键字】：跨期选择；年龄差异
英文摘要不应进入结果。
"""

        result = Summarizer._abstract_section(text)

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

        result = Summarizer._abstract_section(text)

        self.assertEqual(result, abstract)

    def test_abstract_section_stops_at_multilevel_numbered_introduction(self):
        abstract = "This review surveys memory offloading research and its consequences for remembering."
        text = "Abstract\n" + abstract + "\n4.24.1 Introduction\nThe chapter continues here."

        result = Summarizer._abstract_section(text)

        self.assertEqual(result, abstract)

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

        result = Summarizer._abstract_section(text)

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

        result = Summarizer._unlabelled_text_front_page_abstract(
            text,
            "Anomalies in intertemporal choice: Evidence and an interpretation",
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

        result = Summarizer._unlabelled_text_front_page_abstract(text, title)

        self.assertEqual(result, abstract)

    def test_unlabelled_text_abstract_rejects_short_preamble_before_heading(self):
        text = (
            "Test article\nA. Author\nA brief note.\nI. INTRODUCTION\n"
            "This is the article body and should not be returned as an abstract."
        )

        result = Summarizer._unlabelled_text_front_page_abstract(text, "Test article")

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

        result = Summarizer._unlabelled_front_page_abstract(layout_text, "Test article")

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

        result = Summarizer._unlabelled_front_page_abstract(layout_text, "自我参照与个人信息编码")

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

        result = Summarizer._unlabelled_front_page_abstract(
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
                patch.object(Summarizer, "_extract_pdf") as extract_pdf:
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
