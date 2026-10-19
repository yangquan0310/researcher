import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from scripts.summarize.summarizer import Summarizer


class SummarizerPdfAbstractTests(unittest.TestCase):
    ABSTRACT = (
        "This study examines how a self-relevant construct is represented in memory. "
        "The findings show that its effects depend on the currently activated context."
    )

    def test_uses_encoded_elsevier_copyright_as_abstract_boundary(self):
        text = (
            f"Abstract\n{self.ABSTRACT}\n"
            "/C2112004 Elsevier Inc. All rights reserved.\n"
            "The study of the self in social psychology has evolved over time.\n"
        )

        self.assertEqual(Summarizer._abstract_section(text), self.ABSTRACT)

    def test_uses_standard_copyright_line_as_abstract_boundary(self):
        text = (
            f"Abstract\n{self.ABSTRACT}\n"
            "© 2005 Elsevier Inc. All rights reserved.\n"
            "Introduction\nThe article then discusses the theoretical background.\n"
        )

        self.assertEqual(Summarizer._abstract_section(text), self.ABSTRACT)


if __name__ == "__main__":
    unittest.main()
