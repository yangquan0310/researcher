import sys
import tempfile
import unittest
from types import ModuleType, SimpleNamespace
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from researcher.main import build_parser
from researcher.manage.attachments import AttachmentManager


class DownloadExpectedTitleTests(unittest.TestCase):
    @staticmethod
    def _mock_pdf_extractors(text):
        page = SimpleNamespace(extract_text=lambda *args, **kwargs: text)

        pypdf = ModuleType("pypdf")
        pypdf.PdfReader = lambda *_args, **_kwargs: SimpleNamespace(pages=[page])

        class FakePdf:
            pages = [page]

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        pdfplumber = ModuleType("pdfplumber")
        pdfplumber.open = lambda *_args, **_kwargs: FakePdf()
        return patch.dict(sys.modules, {"pypdf": pypdf, "pdfplumber": pdfplumber})

    def test_cli_accepts_title_and_referer_once(self):
        args = build_parser().parse_args([
            "manage", "download", "--remote-url", "https://example.test/paper.pdf",
            "--target-path", "raw/papers/paper.pdf", "--referer", "https://example.test/article",
            "--expected-title", "Verified paper title",
        ])
        self.assertEqual(args.expected_title, "Verified paper title")
        self.assertEqual(args.referer, "https://example.test/article")

    def test_remote_download_sends_user_agent_and_same_origin_referer(self):
        with tempfile.TemporaryDirectory() as root:
            manager = AttachmentManager({"manage": {"wiki_root": root}})
            response = MagicMock()
            response.__enter__.return_value = response
            response.read.return_value = b"%PDF-1.7 test"
            response.headers = {"Content-Type": "application/pdf"}
            opener = MagicMock()
            opener.open.return_value = response
            with (
                patch("urllib.request.build_opener", return_value=opener),
                patch.object(manager, "_invalid_pdf_download", return_value=None),
                patch.object(manager, "_invalid_pdf_title", return_value=None),
                patch.object(manager, "_invalid_xml_download", return_value=None),
            ):
                result = manager.download(
                    "https://example.test/paper.pdf",
                    "raw/papers/paper.pdf",
                    referer="https://example.test/article",
                )

        self.assertTrue(result["success"], result)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_header("User-agent"), "Mozilla/5.0")
        self.assertEqual(request.get_header("Referer"), "https://example.test/article")

    def test_invalid_expected_title_is_rejected(self):
        result = AttachmentManager._invalid_pdf_title(b"%PDF-1.7", "   ")
        self.assertEqual(result["code"], "invalid-expected-title")

    def test_title_is_accepted_when_pdf_extraction_reorders_title_fragments(self):
        extracted = "SOCIAL FACTORS AND PSYCHOPATHOLOGY: Stress, Support, and Coping Processes Social"
        with self._mock_pdf_extractors(extracted):
            result = AttachmentManager._invalid_pdf_title(
                b"%PDF-1.7", "Social Factors and Psychopathology: Stress, Social Support, and Coping Processes"
            )
        self.assertIsNone(result)

    def test_title_mismatch_is_not_accepted_from_scattered_common_words(self):
        extracted = "Social factors in modern networks; stress and support programs for work processes."
        with self._mock_pdf_extractors(extracted):
            result = AttachmentManager._invalid_pdf_title(
                b"%PDF-1.7", "Social Factors and Psychopathology: Stress, Social Support, and Coping Processes"
            )
        self.assertEqual(result["code"], "pdf-title-mismatch")

    def test_title_mismatch_is_not_accepted_when_content_words_are_out_of_order(self):
        extracted = "Processes and support; coping factors, social stress; psychopathology."
        with self._mock_pdf_extractors(extracted):
            result = AttachmentManager._invalid_pdf_title(
                b"%PDF-1.7", "Social Factors and Psychopathology: Stress, Social Support, and Coping Processes"
            )
        self.assertEqual(result["code"], "pdf-title-mismatch")

    def test_cited_article_title_does_not_validate_a_supplement_pdf(self):
        extracted = (
            "Multilevel Modeling in R, Using the nlme Package. William T. Hoyt and David A. Kenny. "
            "March 21, 2013. Supplement to Kenny and Hoyt (2009), Multiple levels of analysis in psychotherapy research."
        )
        with self._mock_pdf_extractors(extracted):
            result = AttachmentManager._invalid_pdf_title(
                b"%PDF-1.7", "Multiple levels of analysis in psychotherapy research"
            )
        self.assertEqual(result["code"], "pdf-title-mismatch")

    def test_reordered_cited_title_does_not_validate_a_supplement_pdf(self):
        extracted = (
            "Multilevel Modeling in R. Supplement to Kenny and Hoyt (2009): "
            "Multiple levels of analysis article in psychotherapy research."
        )
        with self._mock_pdf_extractors(extracted):
            result = AttachmentManager._invalid_pdf_title(
                b"%PDF-1.7", "Multiple levels of analysis in psychotherapy research"
            )
        self.assertEqual(result["code"], "pdf-title-mismatch")

    def test_document_title_may_itself_begin_with_supplement_to(self):
        extracted = "Supplement to a model of memory and attention"
        with self._mock_pdf_extractors(extracted):
            result = AttachmentManager._invalid_pdf_title(
                b"%PDF-1.7", "Supplement to a model of memory and attention"
            )
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
