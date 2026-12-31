import tempfile
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from researcher.manage.interoperability import InteroperabilityManager
from researcher.manage.manager import WikiSourceManager
from researcher.wiki.frontmatter import frontmatter


class PublishFrontmatterOrderTests(unittest.TestCase):
    def test_source_binding_fields_follow_required_order_and_preserve_body(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_path = root / "sources" / "paper.md"
            source_path.parent.mkdir(parents=True)
            body = "\n## 一句话总结\n\n原有正文保持不变。\n"
            source_path.write_text(
                "---\n"
                "title: Paper\n"
                "pageType: source\n"
                "id: source.paper\n"
                "createdAt: '2026-10-20T10:00:00+08:00'\n"
                "updatedAt: '2026-10-20T10:00:00+08:00'\n"
                "zotero_type: paper\n"
                "zotero_doi: 10.1234/example\n"
                "---\n"
                + body,
                encoding="utf-8",
            )
            manager = WikiSourceManager({"wiki_root": str(root)})

            InteroperabilityManager(manager)._update_source(
                source_path,
                {"zotero_item_key": "ABCDEFGH", "zotero_type": "paper"},
            )

            updated = source_path.read_text(encoding="utf-8")
            metadata, updated_body = frontmatter(updated)
            self.assertEqual(
                list(metadata),
                [
                    "title",
                    "pageType",
                    "id",
                    "createdAt",
                    "updatedAt",
                    "zotero_item_key",
                    "zotero_type",
                    "zotero_doi",
                ],
            )
            self.assertEqual(metadata["zotero_item_key"], "ABCDEFGH")
            self.assertEqual(updated_body, body.lstrip("\n"))


if __name__ == "__main__":
    unittest.main()
