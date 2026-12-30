import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.summarize.summarizer import Summarizer


ABSTRACT = (
    "This study examined whether delayed monetary choices predict real voucher redemption behavior. "
    "Participants completed a structured task and their later outcomes were recorded. "
    "The results showed a reliable association while leaving causal explanations unresolved. "
    "These observations support predictive value but do not establish that discounting causes participants to redeem their earnings more often."
)


class SummarizerXmlAbstractTests(unittest.TestCase):
    def setUp(self):
        self.summarizer = Summarizer({})

    def _parse(self, xml_text):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "article.xml"
            path.write_text(xml_text, encoding="utf-8")
            return self.summarizer._xml_file_abstract(path, "raw/papers/article.xml")

    def test_extracts_bioc_abstract_and_ignores_external_doctype(self):
        xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE collection SYSTEM "BioC.dtd">
<collection><document>
  <passage><infon key="section_type">ABSTRACT</infon><text>{ABSTRACT}</text></passage>
  <passage><infon key="section_type">INTRO</infon><text>This body text must not be appended.</text></passage>
</document></collection>'''

        result = self._parse(xml)

        self.assertEqual(result["abstract"], ABSTRACT)
        self.assertEqual(result["source_type"], "xml")
        self.assertEqual(result["path"], "raw/papers/article.xml")

    def test_extracts_namespaced_jats_abstract(self):
        xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<article xmlns="http://jats.nlm.nih.gov">
  <front><article-meta><abstract><title>Summary</title><p>{ABSTRACT}</p></abstract></article-meta></front>
  <body><sec><title>Introduction</title><p>Body text must not be selected.</p></sec></body>
</article>'''

        result = self._parse(xml)

        self.assertIn(ABSTRACT, result["abstract"])
        self.assertNotIn("Body text", result["abstract"])

    def test_does_not_use_body_text_without_explicit_abstract_node(self):
        result = self._parse(f"<article><body><p>{ABSTRACT}</p></body></article>")

        self.assertIsNone(result["abstract"])
        self.assertEqual(result["error_code"], "source-xml-abstract-not-found")

    def test_rejects_entity_declarations(self):
        xml = f'''<!DOCTYPE article [<!ENTITY sample "{ABSTRACT}">]>
<article><abstract><p>&sample;</p></abstract></article>'''

        result = self._parse(xml)

        self.assertIsNone(result["abstract"])
        self.assertEqual(result["error_code"], "source-xml-unsafe-declaration")

    def test_rejects_oversized_xml_before_parsing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "article.xml"
            path.write_text("<article/>", encoding="utf-8")
            with patch.object(Summarizer, "XML_ABSTRACT_MAX_BYTES", 4):
                result = self.summarizer._xml_file_abstract(path, "raw/papers/article.xml")

        self.assertEqual(result["error_code"], "source-xml-too-large")

    def test_bound_source_raw_path_returns_xml_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources = root / "sources"
            raw = root / "raw" / "papers"
            sources.mkdir()
            raw.mkdir(parents=True)
            (raw / "article.xml").write_text(
                f"<article><abstract><p>{ABSTRACT}</p></abstract></article>", encoding="utf-8"
            )
            (sources / "example.md").write_text(
                "---\n"
                "title: Example article\n"
                "pageType: source\n"
                "id: source.example\n"
                "createdAt: 2026-01-01T00:00:00+08:00\n"
                "updatedAt: 2026-01-01T00:00:00+08:00\n"
                "zotero_item_key: ABCDEFGH\n"
                "raw_path: raw/papers/article.xml\n"
                "---\n",
                encoding="utf-8",
            )
            source = {"file": "example.md", "zotero_item_key": "ABCDEFGH", "title": "Example article"}
            manager = SimpleNamespace(
                wiki_root=root,
                sources_dir=sources,
                list=lambda: [source],
            )

            result = self.summarizer._bound_source_abstract(manager, "ABCDEFGH")

        self.assertEqual(result["abstract"], ABSTRACT)
        self.assertEqual(result["path"], "raw/papers/article.xml")
        self.assertEqual(result["source_type"], "xml")

    def test_summarize_uses_xml_when_zotero_abstract_is_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources = root / "sources"
            raw = root / "raw" / "papers"
            sources.mkdir()
            raw.mkdir(parents=True)
            (raw / "article.xml").write_text(
                f"<article><abstract><p>{ABSTRACT}</p></abstract></article>", encoding="utf-8"
            )
            (sources / "example.md").write_text(
                "---\n"
                "title: Example article\n"
                "pageType: source\n"
                "id: source.example\n"
                "createdAt: 2026-01-01T00:00:00+08:00\n"
                "updatedAt: 2026-01-01T00:00:00+08:00\n"
                "zotero_item_key: ABCDEFGH\n"
                "raw_path: raw/papers/article.xml\n"
                "---\n",
                encoding="utf-8",
            )
            source = {"file": "example.md", "zotero_item_key": "ABCDEFGH", "title": "Example article"}
            item = {
                "key": "ABCDEFGH",
                "data": {
                    "itemType": "journalArticle",
                    "title": "Example article",
                    "creators": [],
                    "date": "2024",
                    "abstractNote": "",
                },
            }
            manager = SimpleNamespace(
                wiki_root=root,
                sources_dir=sources,
                list=lambda: [source],
                zotero_item=lambda key: item,
                pdf=lambda key: None,
            )
            with patch("researcher.summarize.summarizer.WikiSourceManager", return_value=manager):
                with patch.object(
                    self.summarizer,
                    "_call_deepseek",
                    return_value={"one_sentence_summary": "结构化 XML 摘要测试。", "key_points": []},
                ):
                    result = self.summarizer.summarize("ABCDEFGH")

        self.assertTrue(result["success"])
        self.assertEqual(result["abstract_source"], "source_xml_abstract")
        self.assertEqual(result["abstract_evidence_path"], "raw/papers/article.xml")
        self.assertEqual(result["abstract"], ABSTRACT)


if __name__ == "__main__":
    unittest.main()
