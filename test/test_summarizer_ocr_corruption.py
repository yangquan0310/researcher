import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.reading import pdf
from researcher.reading.abstract import select_pdf_abstract_candidate_pair
from researcher.reading.quality import abstract_appears_ocr_corrupted, repair_pdf_glyph_artifacts
from researcher.summarize.summarizer import Summarizer
from researcher.summarize.summarizer import WikiSourceManager


CORRUPTED_ABSTRACT = (
    "The four personality outcomes classified by Mar-cia's idenltity-status paradigm are conceptualized "
    "in terms of three styles of per sonial pr-oblem solvilng atid decision making. "
    "An Information Orientation involves actively searchingfor and evaluating issue-relevant iniformation. "
    "The findin7gs suggest that a style conceptualization of identity may be useful."
)
SOURCE_ABSTRACT = (
    "This study tests an identity-style measure in two independent studies. "
    "The results support its theoretically expected associations with identity status and personality measures."
)


class SummarizerOcrCorruptionTests(unittest.TestCase):
    def setUp(self):
        self.summarizer = Summarizer({})
        self.item = {
            "key": "ABCDEFGH",
            "data": {
                "title": "Identity Style: Conceptualization and Measurement",
                "itemType": "journalArticle",
                "abstractNote": CORRUPTED_ABSTRACT,
                "creators": [{"creatorType": "author", "firstName": "Michael D.", "lastName": "Berzonsky"}],
            },
            "identifiers": {"doi": "10.1177/074355488943002"},
        }

    def _run(self, source_abstract=None, zotero_abstract=None):
        if zotero_abstract is not None:
            self.item["data"]["abstractNote"] = zotero_abstract
        evidence = (
            {"abstract": source_abstract, "path": "raw/papers/example.pdf", "source_type": "pdf"}
            if source_abstract
            else {"abstract": None, "error": "No clean abstract", "error_code": "source-pdf-abstract-not-found"}
        )
        with patch.object(WikiSourceManager, "zotero_item", return_value=self.item), \
                patch.object(WikiSourceManager, "pdf", return_value=None), \
                patch.object(self.summarizer, "_bound_source_abstract", return_value=evidence), \
                patch.object(self.summarizer, "_yaml", return_value={"zotero_item_key": "ABCDEFGH"}), \
                patch.object(self.summarizer, "_call_deepseek", return_value={
                    "one_sentence_summary": "量表与身份状态及人格测量呈理论预期的关联。",
                    "key_points": ["研究检验身份风格量表的效度。"],
                }) as model:
            result = self.summarizer.summarize("ABCDEFGH")
        return result, model

    def test_flags_the_observed_ocr_corruption_pattern(self):
        self.assertTrue(abstract_appears_ocr_corrupted(CORRUPTED_ABSTRACT))

    def test_does_not_flag_common_alphanumeric_terms(self):
        clean = (
            "The model3based analysis examined COVID19-related outcomes, p53 expression, and B2B behavior. "
            "Participants completed a valid measure, and the results were replicated in an independent sample."
        )
        self.assertFalse(abstract_appears_ocr_corrupted(clean))

    def test_flags_pdf_text_layer_number_insertions(self):
        extracted = (
            "The self2identity and char2acteristics of stu2dents were examined in this study. "
            "Results indicate meaningful differences across the measured personality dimensions."
        )
        self.assertTrue(abstract_appears_ocr_corrupted(extracted))

    def test_flags_pdf_font_mapping_marker_before_sample_count(self):
        extracted = (
            "Study 1 recruited N/H1100523 participants and Study 2 recruited N/H1100556 participants. "
            "The researchers measured relevant outcomes and reported the results in a journal article."
        )
        self.assertTrue(abstract_appears_ocr_corrupted(extracted))

    def test_prefers_clean_layout_candidate_over_font_mapping_text_candidate(self):
        corrupted = (
            "Across 2 studies (N/H1100523 andN/H1100556), findings consistently showed "
            "that future time perspective was associated with impatience."
        )
        readable = (
            "Across 2 studies (N!23 and N!56), findings consistently showed "
            "that future time perspective was associated with impatience."
        )

        selected = select_pdf_abstract_candidate_pair(corrupted, readable)

        self.assertEqual(selected, readable)
        self.assertFalse(abstract_appears_ocr_corrupted(selected))

    def test_repairs_pdf_sample_count_separator(self):
        self.assertEqual(
            repair_pdf_glyph_artifacts("Across studies (N!23 and N!56)."),
            "Across studies (N=23 and N=56).",
        )

    def test_retries_ocr_when_pdf_abstract_contains_font_mapping_artifact(self):
        corrupted = (
            "Abstract\nStudy 1 recruited N/H1100523 participants and Study 2 recruited N/H1100556 participants. "
            "The researchers measured relevant outcomes and reported the results in a journal article.\n"
            "Keywords: memory"
        )
        clean = (
            "Abstract\nStudy 1 recruited 23 participants and Study 2 recruited 56 participants. "
            "The researchers measured relevant outcomes and reported the results in a journal article. "
            "The findings describe the observed association and its implications for future work.\n"
            "Keywords: memory"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "sources").mkdir()
            (root / "raw" / "papers").mkdir(parents=True)
            (root / "sources" / "example.md").write_text(
                "---\ntitle: Example study\nraw_path: raw/papers/example.pdf\n---\n", encoding="utf-8"
            )
            pdf_path = root / "raw" / "papers" / "example.pdf"
            pdf_path.write_bytes(b"%PDF-test")
            manager = SimpleNamespace(
                list=lambda: [{"zotero_item_key": "ABCDEFGH", "file": "example.md", "title": "Example study"}],
                sources_dir=root / "sources",
                wiki_root=root,
            )
            extracted = {
                "success": True,
                "page_texts": [corrupted],
                "pdfplumber_page_texts": [corrupted],
                "layout_page_texts": [],
                "column_page_abstracts": [None],
            }
            ocr = {"success": True, "image_ocr": [{"text": clean}]}
            with patch.object(pdf, "extract_pdf", side_effect=[extracted, ocr]) as extract:
                result = self.summarizer._bound_source_abstract(manager, "ABCDEFGH")

        self.assertEqual(extract.call_count, 2)
        self.assertTrue(extract.call_args_list[1].kwargs["ocr"])
        self.assertIn("recruited 23 participants", result["abstract"])
        self.assertNotIn("H1100", result["abstract"])

    def test_preserves_clean_zotero_abstract_when_bound_pdf_is_corrupted(self):
        corrupted_source = (
            "The self2identity and char2acteristics of stu2dents were examined in this study. "
            "Results indicate meaningful differences across the measured personality dimensions."
        )
        result, model = self._run(source_abstract=corrupted_source, zotero_abstract=SOURCE_ABSTRACT)

        self.assertTrue(result["success"])
        self.assertTrue(result["source_abstract_ocr_corrupted"])
        self.assertEqual(result["abstract_source"], "zotero_abstract")
        model.assert_called_once_with(SOURCE_ABSTRACT)

    def test_rejects_corrupted_source_abstract_without_clean_fallback(self):
        corrupted_source = (
            "The self2identity and char2acteristics of stu2dents were examined in this study. "
            "Results indicate meaningful differences across the measured personality dimensions."
        )
        result, model = self._run(source_abstract=corrupted_source)

        self.assertFalse(result["success"])
        self.assertTrue(result["source_abstract_ocr_corrupted"])
        self.assertIsNone(result["abstract"])
        self.assertIn(
            "source-abstract-ocr-corrupted",
            [error.get("code") for error in result["errors"] if isinstance(error, dict)],
        )
        model.assert_not_called()

    def test_rejects_corrupted_zotero_abstract_without_clean_fallback(self):
        result, model = self._run()

        self.assertFalse(result["success"])
        self.assertTrue(result["zotero_abstract_ocr_corrupted"])
        self.assertIsNone(result["abstract"])
        self.assertIn(
            "zotero-abstract-ocr-corrupted",
            [error.get("code") for error in result["errors"] if isinstance(error, dict)],
        )
        model.assert_not_called()

    def test_rejects_font_mapping_sample_counts_without_clean_fallback(self):
        corrupted = (
            "The study recruited N/H1100523 participants and later recruited N/H1100556 participants. "
            "The researchers measured relevant outcomes and reported the results in a journal article."
        )
        result, model = self._run(zotero_abstract=corrupted)

        self.assertFalse(result["success"])
        self.assertTrue(result["zotero_abstract_ocr_corrupted"])
        self.assertIsNone(result["abstract"])
        self.assertIn(
            "zotero-abstract-ocr-corrupted",
            [error.get("code") for error in result["errors"] if isinstance(error, dict)],
        )
        model.assert_not_called()

    def test_uses_clean_bound_abstract_fallback(self):
        result, model = self._run(SOURCE_ABSTRACT)

        self.assertTrue(result["success"])
        self.assertTrue(result["zotero_abstract_ocr_corrupted"])
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertEqual(result["abstract"], SOURCE_ABSTRACT)
        model.assert_called_once_with(SOURCE_ABSTRACT)


if __name__ == "__main__":
    unittest.main()
