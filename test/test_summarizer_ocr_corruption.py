import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from scripts.summarize.summarizer import Summarizer
from scripts.summarize.summarizer import WikiSourceManager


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
        self.assertTrue(Summarizer._abstract_appears_ocr_corrupted(CORRUPTED_ABSTRACT))

    def test_does_not_flag_common_alphanumeric_terms(self):
        clean = (
            "The model3based analysis examined COVID19-related outcomes, p53 expression, and B2B behavior. "
            "Participants completed a valid measure, and the results were replicated in an independent sample."
        )
        self.assertFalse(Summarizer._abstract_appears_ocr_corrupted(clean))

    def test_flags_pdf_text_layer_number_insertions(self):
        extracted = (
            "The self2identity and char2acteristics of stu2dents were examined in this study. "
            "Results indicate meaningful differences across the measured personality dimensions."
        )
        self.assertTrue(Summarizer._abstract_appears_ocr_corrupted(extracted))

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

    def test_uses_clean_bound_abstract_fallback(self):
        result, model = self._run(SOURCE_ABSTRACT)

        self.assertTrue(result["success"])
        self.assertTrue(result["zotero_abstract_ocr_corrupted"])
        self.assertEqual(result["abstract_source"], "source_pdf_abstract")
        self.assertEqual(result["abstract"], SOURCE_ABSTRACT)
        model.assert_called_once_with(SOURCE_ABSTRACT)


if __name__ == "__main__":
    unittest.main()
