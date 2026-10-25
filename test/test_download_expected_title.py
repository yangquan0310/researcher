import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from scripts.main import build_parser
from scripts.manage.attachments import AttachmentManager


class DownloadExpectedTitleTests(unittest.TestCase):
    def test_cli_accepts_title_and_referer_once(self):
        args = build_parser().parse_args([
            "manage", "download", "--remote-url", "https://example.test/paper.pdf",
            "--target-path", "raw/papers/paper.pdf", "--referer", "https://example.test/article",
            "--expected-title", "Verified paper title",
        ])
        self.assertEqual(args.expected_title, "Verified paper title")
        self.assertEqual(args.referer, "https://example.test/article")

    def test_invalid_expected_title_is_rejected(self):
        result = AttachmentManager._invalid_pdf_title(b"%PDF-1.7", "   ")
        self.assertEqual(result["code"], "invalid-expected-title")


if __name__ == "__main__":
    unittest.main()
