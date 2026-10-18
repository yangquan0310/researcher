import tempfile
import unittest
import json
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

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
        self.assertEqual(extract_pdf.call_args_list[1].kwargs, {"ocr": True, "max_pages": 3})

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
        with patch.dict(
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
            result = Summarizer(self.cfg)._bound_source_pdf_abstract(manager, "ABCDEFGH")

        self.assertIsNone(result["abstract"])
        self.assertEqual(result["error"], ocr_failure["image_ocr_error"])

    def test_summarize_uses_unlabelled_layout_abstract_from_bound_source_pdf(self):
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

    def test_manage_json_preserves_yaml_timestamp(self):
        stamp = datetime(2026, 10, 17, 8, 0, tzinfo=timezone(timedelta(hours=8)))
        self.assertEqual(json.loads(json.dumps({"createdAt": stamp}, default=json_default)),
                         {"createdAt": "2026-10-17T08:00:00+08:00"})


if __name__ == "__main__":
    unittest.main()
