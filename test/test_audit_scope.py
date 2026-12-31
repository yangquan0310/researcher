import os
import sys
import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.manage.interoperability import InteroperabilityManager
from researcher.main import build_parser


class AuditScopeTests(unittest.TestCase):
    def setUp(self):
        self.manager = Mock()
        self.item = {
                "key": "ABCDEFGH",
                "title": "Example paper",
                "identifiers": {"doi": "10.1234/example", "arxiv": "", "pmid": "", "isbn": ""},
                "tags": [{"tag": "wiki:source.example"}],
                "data": {"collections": []},
            }
        self.manager.zotero_inventory.return_value = (
            [self.item],
            {"zotero_access": "web", "zotero_total": 1},
        )
        self.manager.zotero_item.return_value = self.item
        self.source = {
            "file": "sources/example.md",
            "id": "source.example",
            "title": "Example paper",
            "zotero_item_key": "ABCDEFGH",
            "identifiers": {"doi": "10.1234/example", "arxiv": "", "pmid": "", "isbn": ""},
            "metadata": {"aliases": []},
        }
        self.audit_manager = InteroperabilityManager(self.manager)

    def test_audit_only_reads_zotero_and_sources(self):
        with patch.object(self.audit_manager, "binding_sources", return_value=[self.source]):
            with patch.object(self.audit_manager, "syntheses", side_effect=AssertionError("syntheses must not be read")):
                with patch.object(self.audit_manager, "_metadata_conflicts", side_effect=AssertionError("content must not be compared")):
                    result = self.audit_manager.audit(detailed=True)

        self.assertTrue(result["success"])
        self.assertTrue(result["consistent"])
        self.assertEqual(result["stats"]["sources"], 1)
        self.assertEqual(result["stats"]["zotero_items"], 1)
        self.assertNotIn("syntheses", result["stats"])
        self.assertNotIn("citations", result["stats"])
        self.assertEqual(result["items"], [])
        self.assertEqual(result["bindings"], [{
            "file": "sources/example.md", "source_id": "source.example", "zotero_item_key": "ABCDEFGH",
            "binding_required": True,
            "zotero_match_count": 1, "source_binding_count": 1,
            "exists_in_zotero": True, "unique_in_zotero": True,
            "unique_source_binding": True, "status": "matched",
        }])

    def test_audit_reports_missing_source_without_synthesis(self):
        with patch.object(self.audit_manager, "binding_sources", return_value=[]):
            with patch.object(self.audit_manager, "syntheses", side_effect=AssertionError("syntheses must not be read")):
                result = self.audit_manager.audit(detailed=True)

        self.assertFalse(result["consistent"])
        self.assertEqual(result["items"][0]["issue"], "zotero-item-without-source")
        self.assertNotIn("title", result["items"][0])
        self.assertNotIn("identifiers", result["items"][0])

    def test_full_audit_compacts_missing_source_items_and_counts_them(self):
        items = [dict(self.item, key=f"KEY{index:05d}", tags=[]) for index in range(1000)]
        self.manager.zotero_inventory.return_value = (items, {"zotero_access": "web", "zotero_total": len(items)})
        with patch.object(self.audit_manager, "binding_sources", return_value=[]):
            compact = self.audit_manager.audit()
            detailed = self.audit_manager.audit(detailed=True)

        self.assertFalse(compact["consistent"])
        self.assertEqual(compact["items"], [])
        self.assertEqual(compact["stats"]["missing_source_count"], 1000)
        self.assertFalse(detailed["consistent"])
        self.assertEqual(len(detailed["items"]), 1000)

    def test_full_audit_report_keeps_compacted_missing_source_details(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.manager.wiki_root = root
            self.manager.reports_dir = root / "reports"
            self.manager.rel.side_effect = lambda path: Path(path).relative_to(root).as_posix()
            self.manager.zotero_inventory.return_value = ([dict(self.item, key="ITEM0001", tags=[])], {})
            with patch.object(self.audit_manager, "binding_sources", return_value=[]):
                result = self.audit_manager.audit(report="reports/missing-source-report.md")
            content = (root / "reports" / "missing-source-report.md").read_text(encoding="utf-8")

        self.assertEqual(result["items"], [])
        self.assertEqual(result["stats"]["missing_source_count"], 1)
        self.assertIn("ITEM0001", content)

    def test_collection_audit_excludes_sources_outside_collection(self):
        outside = dict(self.source, file="sources/outside.md", zotero_item_key="ZZZZZZZZ")
        with patch.object(self.audit_manager, "binding_sources", return_value=[self.source, outside]):
            result = self.audit_manager.audit(collection_key="COLLECT1")

        self.assertTrue(result["consistent"])
        self.assertEqual(result["stats"]["sources"], 1)
        self.assertEqual(result["stats"]["sources_scanned"], 2)
        self.manager.zotero_inventory.assert_called_once_with(collection_key="COLLECT1")

    def test_item_key_subset_does_not_report_other_zotero_items(self):
        self.manager.zotero_inventory.side_effect = AssertionError("subset audit must not enumerate Zotero")
        with patch.object(self.audit_manager, "binding_sources", return_value=[self.source]):
            result = self.audit_manager.audit(item_keys=["ABCDEFGH"])
        self.assertTrue(result["consistent"])
        self.assertEqual(result["scope"], "subset")
        self.assertEqual(result["stats"]["coverage"], "subset")
        self.assertEqual(result["stats"]["zotero_items"], 1)
        self.assertEqual(result["stats"]["zotero_lookup"], "item-key")
        self.manager.zotero_item.assert_called_once_with("ABCDEFGH", strict=True)

    def test_missing_requested_key_is_not_reported_as_consistent(self):
        self.manager.zotero_inventory.side_effect = AssertionError("subset audit must not enumerate Zotero")
        self.manager.zotero_item.return_value = None
        with patch.object(self.audit_manager, "binding_sources", return_value=[]):
            result = self.audit_manager.audit(item_keys=["ZZZZZZZZ"])
        self.assertFalse(result["consistent"])
        self.assertEqual(result["items"][0]["issue"], "requested-item-key-not-found")

    def test_subset_zotero_failure_is_blocked_not_reported_as_missing(self):
        self.manager.zotero_inventory.side_effect = AssertionError("subset audit must not enumerate Zotero")
        self.manager.zotero_item.side_effect = RuntimeError("network unavailable")
        self.manager.rel.side_effect = lambda path: str(path).replace("\\", "/")
        with (
            patch("researcher.manage.interoperability.select_pages", return_value=["sources/example.md"]),
            patch.object(self.audit_manager, "binding_sources", return_value=[self.source]),
        ):
            result = self.audit_manager.audit(paths=["sources/example.md"])
        self.assertFalse(result["success"])
        self.assertIsNone(result["consistent"])
        self.assertEqual(result["errors"][0]["code"], "blocked")

    def test_source_subset_detects_duplicate_outside_selection(self):
        self.manager.zotero_inventory.side_effect = AssertionError("subset audit must not enumerate Zotero")
        self.manager.rel.side_effect = lambda path: str(path).replace("\\", "/")
        duplicate = dict(self.source, file="sources/copy.md")
        with (
            patch("researcher.manage.interoperability.select_pages", return_value=["sources/example.md"]),
            patch.object(self.audit_manager, "binding_sources", return_value=[self.source, duplicate]),
        ):
            result = self.audit_manager.audit(paths=["sources/example.md"])
        self.assertFalse(result["consistent"])
        self.assertEqual(result["conflicts"][0]["issue"], "duplicate-zotero-item-key")
        self.assertEqual(result["bindings"][0]["source_binding_count"], 2)
        self.assertEqual(result["bindings"][0]["status"], "duplicate-source-binding")
        self.manager.zotero_item.assert_called_once_with("ABCDEFGH", strict=True)

    def test_missing_zotero_key_has_explicit_binding_result(self):
        self.manager.zotero_item.return_value = None
        self.manager.zotero_inventory.side_effect = AssertionError("subset audit must not enumerate Zotero")
        missing = dict(self.source, zotero_item_key="ZZZZZZZZ")
        with patch.object(self.audit_manager, "binding_sources", return_value=[missing]):
            result = self.audit_manager.audit(item_keys=["ZZZZZZZZ"])
        self.assertFalse(result["bindings"][0]["exists_in_zotero"])
        self.assertFalse(result["bindings"][0]["unique_in_zotero"])
        self.assertEqual(result["bindings"][0]["zotero_match_count"], 0)
        self.assertEqual(result["bindings"][0]["status"], "not-found")

    def test_duplicate_key_in_zotero_inventory_is_not_unique(self):
        item = self.manager.zotero_inventory.return_value[0][0]
        self.manager.zotero_inventory.return_value = ([item, dict(item)], {})
        with patch.object(self.audit_manager, "binding_sources", return_value=[self.source]):
            result = self.audit_manager.audit(detailed=True)
        self.assertFalse(result["consistent"])
        self.assertEqual(result["bindings"][0]["zotero_match_count"], 2)
        self.assertFalse(result["bindings"][0]["unique_in_zotero"])
        self.assertEqual(result["bindings"][0]["status"], "duplicate-zotero-item")

    def test_title_and_doi_drift_do_not_affect_binding_audit(self):
        source = dict(self.source, title="Different", identifiers={"doi": "10.9999/other"})
        with patch.object(self.audit_manager, "binding_sources", return_value=[source]):
            result = self.audit_manager.audit()
        self.assertTrue(result["consistent"])
        self.assertFalse(result["conflicts"])

    def test_duplicate_doi_does_not_affect_binding_audit(self):
        other = dict(self.source, file="sources/other.md", id="source.other", zotero_item_key="ZZZZZZZZ")
        item = dict(self.manager.zotero_inventory.return_value[0][0], key="ZZZZZZZZ", tags=[{"tag": "wiki:source.other"}])
        self.manager.zotero_inventory.return_value = ([self.manager.zotero_inventory.return_value[0][0], item], {})
        with patch.object(self.audit_manager, "binding_sources", return_value=[self.source, other]):
            result = self.audit_manager.audit()
        self.assertTrue(result["consistent"])
        self.assertEqual(result["conflicts"], [])

    def test_wrong_reverse_tag_is_conflict(self):
        item = dict(self.manager.zotero_inventory.return_value[0][0], tags=[{"tag": "wiki:source.other"}])
        self.manager.zotero_inventory.return_value = ([item], {})
        with patch.object(self.audit_manager, "binding_sources", return_value=[self.source]):
            result = self.audit_manager.audit()
        self.assertFalse(result["consistent"])
        self.assertEqual(result["conflicts"][0]["issue"], "wiki-source-tag-mismatch")

    def test_missing_optional_reverse_tag_is_advisory(self):
        item = dict(self.manager.zotero_inventory.return_value[0][0], tags=[])
        self.manager.zotero_inventory.return_value = ([item], {})
        with patch.object(self.audit_manager, "binding_sources", return_value=[self.source]):
            result = self.audit_manager.audit()
        self.assertTrue(result["consistent"])
        self.assertEqual(result["items"], [])
        self.assertEqual(result["bindings"], [])
        self.assertEqual(result["stats"]["missing_wiki_source_tags"], 1)

    def test_full_audit_details_are_opt_in_but_subset_is_explicit(self):
        sources = [dict(self.source, file=f"sources/{index}.md", id=f"source.item-{index}", zotero_item_key=f"KEY{index:05d}") for index in range(20)]
        items = [dict(self.item, key=source["zotero_item_key"], tags=[]) for source in sources]
        self.manager.zotero_inventory.return_value = (items, {"zotero_access": "web", "zotero_total": len(items)})
        with patch.object(self.audit_manager, "binding_sources", return_value=sources):
            compact = self.audit_manager.audit()
            detailed = self.audit_manager.audit(detailed=True)

        self.assertTrue(compact["consistent"])
        self.assertEqual(compact["stats"]["missing_wiki_source_tags"], 20)
        self.assertEqual(compact["bindings"], [])
        self.assertEqual(compact["items"], [])
        self.assertEqual(len(detailed["bindings"]), 20)
        self.assertEqual(sum(row["issue"] == "missing-wiki-tag" for row in detailed["items"]), 20)

    def test_tag_uses_detailed_audit_advisories(self):
        item = dict(self.manager.zotero_inventory.return_value[0][0], tags=[])
        self.manager.zotero_inventory.return_value = ([item], {})
        with patch.object(self.audit_manager, "binding_sources", return_value=[self.source]):
            with patch.object(self.audit_manager, "sources", return_value=[self.source]):
                result = self.audit_manager.tag()
        self.assertTrue(result["success"])
        self.assertEqual(result["items"], [{"success": True, "key": "ABCDEFGH", "tag": "wiki:source.example"}])

    def test_audit_details_flag_is_available(self):
        args = build_parser().parse_args(["manage", "audit", "--details"])
        self.assertTrue(args.details)

    def test_orphan_reverse_tag_is_conflict(self):
        with patch.object(self.audit_manager, "binding_sources", return_value=[]):
            result = self.audit_manager.audit()
        self.assertFalse(result["consistent"])
        self.assertEqual(result["conflicts"][0]["issue"], "orphan-wiki-source-tag")

    def test_duplicate_source_id_is_binding_conflict(self):
        second = dict(self.source, file="sources/second.md", zotero_item_key="ZZZZZZZZ")
        with patch.object(self.audit_manager, "binding_sources", return_value=[self.source, second]):
            result = self.audit_manager.audit()
        self.assertIn("duplicate-source-id", {row["issue"] for row in result["conflicts"]})

    def test_report_contains_per_source_key_result(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.manager.wiki_root = root
            self.manager.reports_dir = root / "reports"
            self.manager.rel.side_effect = lambda path: Path(path).relative_to(root).as_posix()
            with patch.object(self.audit_manager, "binding_sources", return_value=[self.source]):
                result = self.audit_manager.audit(report="reports/binding-report.md")
            content = (root / "reports" / "binding-report.md").read_text(encoding="utf-8")
            self.assertTrue(result["success"])
            self.assertIn("## Source item key 核对", content)
            self.assertIn("| sources/example.md | ABCDEFGH | 1 | 1 | matched |", content)


if __name__ == "__main__":
    unittest.main()
