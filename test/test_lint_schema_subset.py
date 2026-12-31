import tempfile
import unittest
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.wiki.validation import lint


class LintSchemaSubsetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def page(self, relative, yaml_text, body=""):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\n{yaml_text}\n---\n{body}", encoding="utf-8")
        return path

    def test_raw_markdown_requires_common_and_directory_fields(self):
        self.page("raw/notes/example.md", "title: Example\npageType: raw\nid: raw.example\ncreatedAt: 2026-10-18T10:00:00+08:00\nupdatedAt: 2026-10-18T10:00:00+08:00")
        result = lint(self.root)
        self.assertEqual(result["pages_scanned"], 1)
        self.assertEqual({row.get("field") for row in result["issues"] if row["issue"] == "missing-required-field"}, {"rawType", "path"})

    def test_lint_subset_only_reports_selected_page(self):
        valid = "title: Example\npageType: entity\nid: entity.example\ncreatedAt: 2026-10-18T10:00:00+08:00\nupdatedAt: 2026-10-18T10:00:00+08:00\nentityType: person"
        self.page("entities/example.md", valid)
        self.page("reports/bad.md", "title: Bad\npageType: report\nid: report.bad")
        result = lint(self.root, paths=["entities"])
        self.assertTrue(result["consistent"])
        self.assertEqual(result["pages_scanned"], 1)

    def test_field_value_format_is_checked_without_directory_matching(self):
        self.page("entities/example.md", "pageType: concept\ntitle: Example\nid: concept.example\ncreatedAt: 2026-10-18T10:00:00Z\nupdatedAt: 2026-10-18T10:00:00+08:00\nentityType: unknown")
        issues = lint(self.root)["issues"]
        self.assertEqual({row["issue"] for row in issues}, {"invalid-timestamp", "invalid-field-value"})

    def test_optional_fields_and_order_are_not_checked(self):
        self.page("entities/example.md", "aliases: []\nentityType: person\nupdatedAt: 2026-10-18T10:00:00+08:00\nid: entity.example\npageType: entity\ntitle: Example\ncreatedAt: 2026-10-18T10:00:00+08:00\nstatus: active")
        self.assertTrue(lint(self.root)["consistent"])

    def test_invalid_yaml_and_unsafe_subset_path(self):
        self.page("reports/bad.md", "title: [broken\npageType: report")
        self.assertIn("invalid-frontmatter-yaml", {row["issue"] for row in lint(self.root)["issues"]})
        result = lint(self.root, paths=["../outside"])
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-path")

    def test_duplicate_frontmatter_keys_are_reported(self):
        self.page(
            "sources/duplicate.md",
            "title: Paper\npageType: source\nid: source.paper\n"
            "createdAt: 2026-10-18T10:00:00+08:00\n"
            "updatedAt: 2026-10-18T10:00:00+08:00\n"
            "zotero_item_key: ABCD1234\nzotero_type: paper\n"
            "zotero_url: https://example.org/first\n"
            "zotero_url: https://example.org/second",
        )
        result = lint(self.root, paths=["sources/duplicate.md"])
        self.assertFalse(result["consistent"])
        self.assertEqual(
            [row["issue"] for row in result["issues"]],
            ["duplicate-frontmatter-key"],
        )
        self.assertEqual(result["issues"][0]["field"], "zotero_url")

    def test_explicit_nonacademic_source_can_omit_zotero_fields(self):
        self.page("sources/tool.md", "title: Tool\npageType: source\nid: source.tool\ncreatedAt: 2026-10-18T10:00:00+08:00\nupdatedAt: 2026-10-18T10:00:00+08:00", "来源性质：技术工具。\n")
        self.assertTrue(lint(self.root)["consistent"])

    def test_source_zotero_type_accepts_software_and_dataset(self):
        for kind in ("software", "dataset"):
            self.page(
                f"sources/{kind}.md",
                f"title: {kind}\npageType: source\nid: source.{kind}\n"
                "createdAt: 2026-10-18T10:00:00+08:00\n"
                "updatedAt: 2026-10-18T10:00:00+08:00\n"
                f"zotero_item_key: ABCD1234\nzotero_type: {kind}",
            )
        result = lint(self.root)
        self.assertTrue(result["consistent"], result["issues"])

    def test_source_zotero_type_rejects_unknown_value(self):
        self.page(
            "sources/unknown.md",
            "title: Unknown\npageType: source\nid: source.unknown\n"
            "createdAt: 2026-10-18T10:00:00+08:00\n"
            "updatedAt: 2026-10-18T10:00:00+08:00\n"
            "zotero_item_key: ABCD1234\nzotero_type: invented-kind",
        )
        result = lint(self.root)
        self.assertFalse(result["consistent"])
        self.assertEqual(result["issues"][0]["field"], "zotero_type")
        self.assertEqual(result["issues"][0]["value"], "invented-kind")

    def test_partial_zotero_binding_requires_both_fields(self):
        self.page("sources/paper.md", "title: Paper\npageType: source\nid: source.paper\ncreatedAt: 2026-10-18T10:00:00+08:00\nupdatedAt: 2026-10-18T10:00:00+08:00\nzotero_item_key: ABCD1234")
        self.assertEqual([row["field"] for row in lint(self.root)["issues"] if row["issue"] == "missing-required-field"], ["zotero_type"])

    def test_zotero_computer_program_source_accepts_software_category(self):
        self.page(
            "sources/software.md",
            "title: Example software\npageType: source\nid: source.software\ncreatedAt: 2026-10-18T10:00:00+08:00\nupdatedAt: 2026-10-18T10:00:00+08:00\nzotero_item_key: ABCD1234\nzotero_type: software\nzotero_item_type: computerProgram",
            "来源性质：软件。\n",
        )
        result = lint(self.root)
        self.assertTrue(result["consistent"], result["issues"])
        self.assertEqual(result["pages_scanned"], 1)

    def test_zotero_dataset_source_accepts_dataset_category(self):
        self.page(
            "sources/dataset.md",
            "title: Example dataset\npageType: source\nid: source.dataset\ncreatedAt: 2026-10-18T10:00:00+08:00\nupdatedAt: 2026-10-18T10:00:00+08:00\nzotero_item_key: ABCD1234\nzotero_type: dataset",
            "来源性质：数据集。\n",
        )
        result = lint(self.root)
        self.assertTrue(result["consistent"], result["issues"])

    def test_zotero_dataset_native_type_maps_to_dataset(self):
        from researcher.manage.manager import WikiSourceManager

        manager = WikiSourceManager({"wiki_root": str(self.root)})
        self.assertEqual(manager.kind("dataset"), "dataset")

    def test_link_existence_without_target_content_check(self):
        valid = "title: Example\npageType: entity\nid: entity.example\ncreatedAt: 2026-10-18T10:00:00+08:00\nupdatedAt: 2026-10-18T10:00:00+08:00\nentityType: person"
        self.page("entities/example.md", valid, "[[sources/target#some-heading]] and [PDF](raw/papers/target.pdf)\n")
        self.page("sources/target.md", "title: Target\npageType: source\nid: source.target\ncreatedAt: 2026-10-18T10:00:00+08:00\nupdatedAt: 2026-10-18T10:00:00+08:00")
        pdf = self.root / "raw/papers/target.pdf"
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(b"not checked by lint")
        self.assertTrue(lint(self.root, paths=["entities"])["consistent"])

    def test_broken_links_are_reported(self):
        valid = "title: Example\npageType: entity\nid: entity.example\ncreatedAt: 2026-10-18T10:00:00+08:00\nupdatedAt: 2026-10-18T10:00:00+08:00\nentityType: person"
        self.page("entities/example.md", valid, "[[sources/does-not-exist]] and [PDF](raw/papers/missing.pdf)\n")
        self.assertEqual({row["issue"] for row in lint(self.root)["issues"]}, {"broken-wikilink", "broken-markdown-link"})

    def test_malformed_links_are_reported_but_code_examples_are_ignored(self):
        valid = "title: Example\npageType: entity\nid: entity.example\ncreatedAt: 2026-10-18T10:00:00+08:00\nupdatedAt: 2026-10-18T10:00:00+08:00\nentityType: person"
        body = "[[unfinished\n[empty]()\n\\[[escaped]]\n```md\n[[example\n```\n"
        self.page("entities/example.md", valid, body)
        self.assertEqual({row["issue"] for row in lint(self.root)["issues"]}, {"malformed-wikilink", "malformed-markdown-link", "escaped-wikilink"})


if __name__ == "__main__":
    unittest.main()
