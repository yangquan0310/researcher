import io
import json
import os
import sys
import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.extensions.zotero.bindings import Bindings
from researcher.extensions.zotero.items import ZoteroItems
from researcher.main import build_parser, execute


class AuditScopeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.items = Mock(spec=ZoteroItems)
        self.items.root = Path(temp.name)
        self.item = {
                "key": "ABCDEFGH",
                "title": "Example paper",
                "identifiers": {"doi": "10.1234/example", "arxiv": "", "pmid": "", "isbn": ""},
                "tags": [{"tag": "wiki:source.example"}],
                "data": {"collections": []},
            }
        self.items.zotero_inventory.return_value = (
            [self.item],
            {"zotero_access": "web", "zotero_total": 1},
        )
        self.items.zotero_item.return_value = self.item
        self.source = {
            "file": "sources/example.md",
            "id": "source.example",
            "title": "Example paper",
            "zotero_item_key": "ABCDEFGH",
            "identifiers": {"doi": "10.1234/example", "arxiv": "", "pmid": "", "isbn": ""},
            "metadata": {"aliases": []},
        }
        self.bindings = Bindings(self.items)

    def test_audit_only_reads_zotero_and_sources(self):
        with patch.object(self.bindings, "binding_sources", return_value=[self.source]):
            with patch.object(self.bindings, "syntheses", side_effect=AssertionError("syntheses must not be read")):
                with patch.object(self.bindings, "_metadata_conflicts", side_effect=AssertionError("content must not be compared")):
                    result = self.bindings.audit(detailed=True)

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
        with patch.object(self.bindings, "binding_sources", return_value=[]):
            with patch.object(self.bindings, "syntheses", side_effect=AssertionError("syntheses must not be read")):
                result = self.bindings.audit(detailed=True)

        self.assertFalse(result["consistent"])
        self.assertEqual(result["items"][0]["issue"], "zotero-item-without-source")
        self.assertNotIn("title", result["items"][0])
        self.assertNotIn("identifiers", result["items"][0])

    def test_full_audit_compacts_missing_source_items_and_counts_them(self):
        items = [dict(self.item, key=f"KEY{index:05d}", tags=[]) for index in range(1000)]
        self.items.zotero_inventory.return_value = (items, {"zotero_access": "web", "zotero_total": len(items)})
        with patch.object(self.bindings, "binding_sources", return_value=[]):
            compact = self.bindings.audit()
            detailed = self.bindings.audit(detailed=True)

        self.assertFalse(compact["consistent"])
        self.assertEqual(compact["items"], [])
        self.assertEqual(compact["stats"]["missing_source_count"], 1000)
        self.assertFalse(detailed["consistent"])
        self.assertEqual(len(detailed["items"]), 1000)

    def test_full_audit_report_keeps_compacted_missing_source_details(self):
        root = self.items.root
        self.items.zotero_inventory.return_value = ([dict(self.item, key="ITEM0001", tags=[])], {})
        with patch.object(self.bindings, "binding_sources", return_value=[]):
            result = self.bindings.audit(report="reports/missing-source-report.md")
        content = (root / "reports" / "missing-source-report.md").read_text(encoding="utf-8")

        self.assertEqual(result["items"], [])
        self.assertEqual(result["stats"]["missing_source_count"], 1)
        self.assertIn("ITEM0001", content)

    def test_collection_audit_excludes_sources_outside_collection(self):
        outside = dict(self.source, file="sources/outside.md", zotero_item_key="ZZZZZZZZ")
        with patch.object(self.bindings, "binding_sources", return_value=[self.source, outside]):
            result = self.bindings.audit(collection_key="COLLECT1")

        self.assertTrue(result["consistent"])
        self.assertEqual(result["stats"]["sources"], 1)
        self.assertEqual(result["stats"]["sources_scanned"], 2)
        self.items.zotero_inventory.assert_called_once_with(collection_key="COLLECT1")

    def test_item_key_subset_does_not_report_other_zotero_items(self):
        self.items.zotero_inventory.side_effect = AssertionError("subset audit must not enumerate Zotero")
        with patch.object(self.bindings, "binding_sources", return_value=[self.source]):
            result = self.bindings.audit(item_keys=["ABCDEFGH"])
        self.assertTrue(result["consistent"])
        self.assertEqual(result["scope"], "subset")
        self.assertEqual(result["stats"]["coverage"], "subset")
        self.assertEqual(result["stats"]["zotero_items"], 1)
        self.assertEqual(result["stats"]["zotero_lookup"], "item-key")
        self.items.zotero_item.assert_called_once_with("ABCDEFGH", strict=True)

    def test_missing_requested_key_is_not_reported_as_consistent(self):
        self.items.zotero_inventory.side_effect = AssertionError("subset audit must not enumerate Zotero")
        self.items.zotero_item.return_value = None
        with patch.object(self.bindings, "binding_sources", return_value=[]):
            result = self.bindings.audit(item_keys=["ZZZZZZZZ"])
        self.assertFalse(result["consistent"])
        self.assertEqual(result["items"][0]["issue"], "requested-item-key-not-found")

    def test_subset_zotero_failure_is_blocked_not_reported_as_missing(self):
        self.items.zotero_inventory.side_effect = AssertionError("subset audit must not enumerate Zotero")
        self.items.zotero_item.side_effect = RuntimeError("network unavailable")
        with (
            patch("researcher.extensions.zotero.bindings.select_pages", return_value=[self.items.root / "sources/example.md"]),
            patch.object(self.bindings, "binding_sources", return_value=[self.source]),
        ):
            result = self.bindings.audit(paths=["sources/example.md"])
        self.assertFalse(result["success"])
        self.assertIsNone(result["consistent"])
        self.assertEqual(result["errors"][0]["code"], "blocked")

    def test_source_subset_detects_duplicate_outside_selection(self):
        self.items.zotero_inventory.side_effect = AssertionError("subset audit must not enumerate Zotero")
        duplicate = dict(self.source, file="sources/copy.md")
        with (
            patch("researcher.extensions.zotero.bindings.select_pages", return_value=[self.items.root / "sources/example.md"]),
            patch.object(self.bindings, "binding_sources", return_value=[self.source, duplicate]),
        ):
            result = self.bindings.audit(paths=["sources/example.md"])
        self.assertFalse(result["consistent"])
        self.assertEqual(result["conflicts"][0]["issue"], "duplicate-zotero-item-key")
        self.assertEqual(result["bindings"][0]["source_binding_count"], 2)
        self.assertEqual(result["bindings"][0]["status"], "duplicate-source-binding")
        self.items.zotero_item.assert_called_once_with("ABCDEFGH", strict=True)

    def test_missing_zotero_key_has_explicit_binding_result(self):
        self.items.zotero_item.return_value = None
        self.items.zotero_inventory.side_effect = AssertionError("subset audit must not enumerate Zotero")
        missing = dict(self.source, zotero_item_key="ZZZZZZZZ")
        with patch.object(self.bindings, "binding_sources", return_value=[missing]):
            result = self.bindings.audit(item_keys=["ZZZZZZZZ"])
        self.assertFalse(result["bindings"][0]["exists_in_zotero"])
        self.assertFalse(result["bindings"][0]["unique_in_zotero"])
        self.assertEqual(result["bindings"][0]["zotero_match_count"], 0)
        self.assertEqual(result["bindings"][0]["status"], "not-found")

    def test_duplicate_key_in_zotero_inventory_is_not_unique(self):
        item = self.items.zotero_inventory.return_value[0][0]
        self.items.zotero_inventory.return_value = ([item, dict(item)], {})
        with patch.object(self.bindings, "binding_sources", return_value=[self.source]):
            result = self.bindings.audit(detailed=True)
        self.assertFalse(result["consistent"])
        self.assertEqual(result["bindings"][0]["zotero_match_count"], 2)
        self.assertFalse(result["bindings"][0]["unique_in_zotero"])
        self.assertEqual(result["bindings"][0]["status"], "duplicate-zotero-item")

    def test_title_and_doi_drift_do_not_affect_binding_audit(self):
        source = dict(self.source, title="Different", identifiers={"doi": "10.9999/other"})
        with patch.object(self.bindings, "binding_sources", return_value=[source]):
            result = self.bindings.audit()
        self.assertTrue(result["consistent"])
        self.assertFalse(result["conflicts"])

    def test_duplicate_doi_does_not_affect_binding_audit(self):
        other = dict(self.source, file="sources/other.md", id="source.other", zotero_item_key="ZZZZZZZZ")
        item = dict(self.items.zotero_inventory.return_value[0][0], key="ZZZZZZZZ", tags=[{"tag": "wiki:source.other"}])
        self.items.zotero_inventory.return_value = ([self.items.zotero_inventory.return_value[0][0], item], {})
        with patch.object(self.bindings, "binding_sources", return_value=[self.source, other]):
            result = self.bindings.audit()
        self.assertTrue(result["consistent"])
        self.assertEqual(result["conflicts"], [])

    def test_wrong_reverse_tag_is_conflict(self):
        item = dict(self.items.zotero_inventory.return_value[0][0], tags=[{"tag": "wiki:source.other"}])
        self.items.zotero_inventory.return_value = ([item], {})
        with patch.object(self.bindings, "binding_sources", return_value=[self.source]):
            result = self.bindings.audit()
        self.assertFalse(result["consistent"])
        self.assertEqual(result["conflicts"][0]["issue"], "wiki-source-tag-mismatch")

    def test_missing_optional_reverse_tag_is_advisory(self):
        item = dict(self.items.zotero_inventory.return_value[0][0], tags=[])
        self.items.zotero_inventory.return_value = ([item], {})
        with patch.object(self.bindings, "binding_sources", return_value=[self.source]):
            result = self.bindings.audit()
        self.assertTrue(result["consistent"])
        self.assertEqual(result["items"], [])
        self.assertEqual(result["bindings"], [])
        self.assertEqual(result["stats"]["missing_wiki_source_tags"], 1)

    def test_full_audit_details_are_opt_in_but_subset_is_explicit(self):
        sources = [dict(self.source, file=f"sources/{index}.md", id=f"source.item-{index}", zotero_item_key=f"KEY{index:05d}") for index in range(20)]
        items = [dict(self.item, key=source["zotero_item_key"], tags=[]) for source in sources]
        self.items.zotero_inventory.return_value = (items, {"zotero_access": "web", "zotero_total": len(items)})
        with patch.object(self.bindings, "binding_sources", return_value=sources):
            compact = self.bindings.audit()
            detailed = self.bindings.audit(detailed=True)

        self.assertTrue(compact["consistent"])
        self.assertEqual(compact["stats"]["missing_wiki_source_tags"], 20)
        self.assertEqual(compact["bindings"], [])
        self.assertEqual(compact["items"], [])
        self.assertEqual(len(detailed["bindings"]), 20)
        self.assertEqual(sum(row["issue"] == "missing-wiki-tag" for row in detailed["items"]), 20)

    def test_tag_uses_detailed_audit_advisories(self):
        item = dict(self.items.zotero_inventory.return_value[0][0], tags=[])
        self.items.zotero_inventory.return_value = ([item], {})
        with patch.object(self.bindings, "binding_sources", return_value=[self.source]):
            with patch.object(self.bindings, "source_file", return_value=self.source) as read_page:
                result = self.bindings.tag()
                read_page.assert_called_once_with("sources/example.md")
        self.assertTrue(result["success"])
        self.assertEqual(result["items"], [{"success": True, "key": "ABCDEFGH", "tag": "wiki:source.example"}])

    def test_audit_details_flag_is_available(self):
        args = build_parser().parse_args(["manage", "audit", "--details"])
        self.assertTrue(args.details)

    def test_orphan_reverse_tag_is_conflict(self):
        with patch.object(self.bindings, "binding_sources", return_value=[]):
            result = self.bindings.audit()
        self.assertFalse(result["consistent"])
        self.assertEqual(result["conflicts"][0]["issue"], "orphan-wiki-source-tag")

    def test_duplicate_source_id_is_binding_conflict(self):
        second = dict(self.source, file="sources/second.md", zotero_item_key="ZZZZZZZZ")
        with patch.object(self.bindings, "binding_sources", return_value=[self.source, second]):
            result = self.bindings.audit()
        self.assertIn("duplicate-source-id", {row["issue"] for row in result["conflicts"]})

    def test_report_contains_per_source_key_result(self):
        root = self.items.root
        with patch.object(self.bindings, "binding_sources", return_value=[self.source]):
            result = self.bindings.audit(report="reports/binding-report.md")
        content = (root / "reports" / "binding-report.md").read_text(encoding="utf-8")
        self.assertTrue(result["success"])
        self.assertIn("## Source item key 核对", content)
        self.assertIn("| sources/example.md | ABCDEFGH | 1 | 1 | matched |", content)


@pytest.mark.parametrize("outer, inner, version", [
    ({}, {}, None),
    ({"version": 0}, {}, None),
    ({"version": False}, {}, None),
    ({"version": True}, {"version": 1}, None),
    ({}, {"version": -1}, None),
    ({"version": "7"}, {}, None),
    ({"version": 7}, {"version": 8}, None),
    ({"version": None}, {"version": 7}, None),
    ({"version": 7}, {"version": False}, None),
    ({"version": 7}, {}, 7),
    ({}, {"version": 8}, 8),
    ({"version": 9}, {"version": 9}, 9),
])
def test_tag_requires_verified_version_before_put(tmp_path, outer, inner, version):
    page = tmp_path / "sources" / "study.md"
    page.parent.mkdir()
    page.write_bytes(b"---\npageType: source\nid: source.study\ntitle: Study\nzotero_item_key: ABCD1234\n---\n")
    original = page.read_bytes()
    tags = [{"tag": "existing", "type": 1}]
    data = {"itemType": "book", "title": "Study", "tags": tags} | inner
    item = {"key": "ABCD1234", "data": data} | outer
    cfg = {"wiki_root": str(tmp_path), "zotero": {"library_id": "123", "api_key": "item-key-fixture"}}
    responses = [io.BytesIO(json.dumps(item).encode()), io.BytesIO(b"{}")]
    with (
        patch.object(ZoteroItems, "zotero_inventory", return_value=([item | {"tags": tags}], {})),
        patch("researcher.extensions.zotero.client.open_service", side_effect=responses) as request,
    ):
        preview_code, preview = execute(["manage", "tag"], cfg=cfg)
        assert preview_code == 0 and preview["dry_run"] and len(preview["items"]) == 1
        request.assert_not_called()
        code, result = execute(["manage", "tag", "--yes"], cfg=cfg)
    assert page.read_bytes() == original
    requests = [call.args[0] for call in request.call_args_list]
    if version is None:
        assert [req.method for req in requests] == ["GET"]
        assert code == 1 and not result["success"]
    else:
        assert code == 0 and result["success"]
        assert [req.method for req in requests] == ["GET", "PUT"]
        assert requests[1].get_header("If-unmodified-since-version") == str(version)
        assert json.loads(requests[1].data) == data | {"tags": [*tags, {"tag": "wiki:source.study"}]}


@pytest.fixture
def scoped_wiki(tmp_path):
    pages = tmp_path / "sources" / "nested"
    pages.mkdir(parents=True)
    first, second = pages / "a.md", pages / "b.md"
    first.write_bytes(
        b"---\npageType: source\nid: source.a\ntitle: Before\nzotero_item_key: AAAA1234\n---\n\n  First\n"
    )
    second.write_bytes(
        b"---\npageType: source\nid: source.b\ntitle: Before\nzotero_item_key: BBBB2345\n"
        b"--- # end YAML\n\n  Second\n\n---\n\nKeep this\n"
    )
    report = tmp_path / "reports" / "scope.json"
    report.parent.mkdir()

    def run(action, option, keys, *, yes=True):
        report.write_text(json.dumps({"items": [{"key": key} for key in keys]}), encoding="utf-8")
        value = "reports/scope.json" if option == "--from-report" else keys[0]
        args = ["manage", action, option, value]
        return execute([*args, "--yes"] if yes else args, cfg={"wiki_root": str(tmp_path)})

    records = [{
        "key": key, "title": "After", "data": {"itemType": "journalArticle"},
        "identifiers": {}, "tags": [],
    } for key in ("AAAA1234", "BBBB2345")]
    with (
        patch.object(ZoteroItems, "zotero_inventory", return_value=(records, {})) as inventory,
        patch.object(ZoteroItems, "zotero_item", return_value=records[0]) as lookup,
        patch.object(ZoteroItems, "zotero_add_tag") as tag,
    ):
        yield first, second, run, inventory, lookup, tag


_SCOPED_COMMANDS = [("refresh", "--item-key"), ("refresh", "--from-report"), ("tag", "--from-report")]


@pytest.mark.parametrize("action,option", _SCOPED_COMMANDS)
@pytest.mark.parametrize("yes", [False, True], ids=["preview", "write"])
def test_scoped_command_ignores_unselected_ambiguous_yaml(scoped_wiki, action, option, yes):
    first, second, run, _, lookup, tag = scoped_wiki
    before = first.read_bytes(), second.read_bytes()
    code, result = run(action, option, ["AAAA1234"], yes=yes)
    assert code == 0 and result["success"] and result["dry_run"] is not yes, result
    assert second.read_bytes() == before[1]
    if action == "tag":
        assert result["items"] == [{"success": True, "key": "AAAA1234", "tag": "wiki:source.a"}]
        lookup.assert_not_called()
        if yes:
            tag.assert_called_once_with("AAAA1234", "wiki:source.a")
        else:
            tag.assert_not_called()
    else:
        lookup.assert_called_once_with("AAAA1234")
        tag.assert_not_called()
        assert [item["file"] for item in result["items"]] == ["sources/nested/a.md"]
    if yes and action == "refresh":
        assert b"After" in first.read_bytes() and first.read_bytes().endswith(b"---\n\n  First\n")
    else:
        assert first.read_bytes() == before[0]


@pytest.mark.parametrize("action,option", _SCOPED_COMMANDS)
def test_scoped_command_validates_all_selected_pages_before_writing(scoped_wiki, action, option):
    first, second, run, _, lookup, tag = scoped_wiki
    before = first.read_bytes(), second.read_bytes()
    keys = ["BBBB2345"] if option == "--item-key" else ["AAAA1234", "BBBB2345"]
    code, result = run(action, option, keys)
    assert code == 1 and result["errors"][0]["code"] == "invalid-source-yaml", result
    assert (first.read_bytes(), second.read_bytes()) == before
    lookup.assert_not_called()
    tag.assert_not_called()


def test_scoped_audit_counts_duplicate_on_ambiguous_page_outside_selection(scoped_wiki):
    first, second, run, inventory, lookup, tag = scoped_wiki
    second.write_bytes(second.read_bytes().replace(b"BBBB2345", b"AAAA1234"))
    before = first.read_bytes(), second.read_bytes()
    code, result = run("audit", "--path", ["sources/nested/a.md"], yes=False)
    assert code == 0 and result["success"] and not result["consistent"], result
    assert result["conflicts"][0]["issue"] == "duplicate-zotero-item-key"
    assert result["bindings"][0]["source_binding_count"] == 2
    assert result["bindings"][0]["status"] == "duplicate-source-binding"
    assert (first.read_bytes(), second.read_bytes()) == before
    lookup.assert_called_once_with("AAAA1234", strict=True)
    inventory.assert_not_called()
    tag.assert_not_called()


@pytest.mark.parametrize("action", ["refresh", "tag"])
def test_empty_report_does_not_expand_to_the_whole_library(scoped_wiki, action):
    first, second, run, inventory, lookup, tag = scoped_wiki
    second.write_bytes(second.read_bytes().replace(b"--- # end YAML", b"---"))
    before = first.read_bytes(), second.read_bytes()
    code, result = run(action, "--from-report", [])
    assert not result["items"], result
    assert code == (1 if action == "refresh" else 0)
    assert (first.read_bytes(), second.read_bytes()) == before
    lookup.assert_not_called()
    inventory.assert_not_called()
    tag.assert_not_called()


@pytest.mark.parametrize("action,option", [*_SCOPED_COMMANDS, ("refresh", "--source-file")])
def test_empty_selector_does_not_scan_or_write_all_sources(scoped_wiki, tmp_path, action, option):
    first, second, _, inventory, lookup, tag = scoped_wiki
    second.write_bytes(second.read_bytes().replace(b"--- # end YAML", b"---"))
    before = first.read_bytes(), second.read_bytes()
    with patch.object(Bindings, "binding_sources", autospec=True, side_effect=Bindings.binding_sources) as scan:
        code, result = execute(["manage", action, option, "", "--yes"], cfg={"wiki_root": str(tmp_path)})
    assert not result["items"], result
    assert code == (1 if action == "refresh" else 0)
    assert (first.read_bytes(), second.read_bytes()) == before
    scan.assert_not_called()
    inventory.assert_not_called()
    lookup.assert_not_called()
    tag.assert_not_called()


@pytest.mark.parametrize("action,option", _SCOPED_COMMANDS)
def test_scoped_command_rechecks_key_after_selection(scoped_wiki, action, option):
    first, second, run, _, lookup, tag = scoped_wiki
    second.write_bytes(second.read_bytes().replace(b"--- # end YAML", b"---"))
    rebound = first.read_bytes().replace(b"AAAA1234", b"CCCC3456")
    scan = Bindings.binding_sources

    def change_binding(bindings):
        rows = scan(bindings)
        first.write_bytes(rebound)
        return rows

    with patch.object(Bindings, "binding_sources", change_binding):
        code, result = run(action, option, ["AAAA1234"])
    assert code == 1 and result["errors"][0]["code"] == "item-key-mismatch", result
    assert first.read_bytes() == rebound
    lookup.assert_not_called()
    tag.assert_not_called()


if __name__ == "__main__":
    unittest.main()
