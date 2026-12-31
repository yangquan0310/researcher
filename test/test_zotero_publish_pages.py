from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(ROOT / "src")))

from researcher.extensions.zotero.items import ZoteroItems


class ZoteroPublishPageMappingTests(unittest.TestCase):
    def parse(self, record: str):
        with tempfile.TemporaryDirectory() as directory:
            exchange = Path(directory) / "record.bib"
            exchange.write_text(record, encoding="utf-8")
            tool = ZoteroItems(Path(directory), MagicMock())
            external = tool._parse_exchange(None, str(exchange))
            source = {"identifiers": external["identifiers"], "title": external["title"]}
            return external, tool._zotero_payload(source, external)

    def test_book_page_count_maps_to_num_pages(self):
        external, payload = self.parse(
            "@book{mead1992, title={心灵、自我与社会}, pages={343}, isbn={7-5327-1348-2}}"
        )

        self.assertEqual(external["numPages"], "343")
        self.assertEqual(payload["numPages"], "343")
        self.assertNotIn("pages", payload)

    def test_journal_page_range_remains_pages(self):
        external, payload = self.parse(
            "@article{example, title={Example}, pages={10--22}, doi={10.1000/example}}"
        )

        self.assertEqual(payload["pages"], "10--22")
        self.assertNotIn("numPages", payload)


if __name__ == "__main__":
    unittest.main()
