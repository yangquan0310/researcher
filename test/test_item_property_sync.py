import os
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from scripts.manage.manager import WikiSourceManager
from scripts.utils import frontmatter


class ItemPropertySyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manager = WikiSourceManager({"wiki_root": str(self.root)})
        self.source = self.root / "sources" / "example.md"
        self.source.parent.mkdir(parents=True)
        self.source.write_text(
            "---\ntitle: Old title\npageType: source\nid: source.example\n"
            "createdAt: 2026-10-18T10:00:00+08:00\nupdatedAt: 2026-10-18T10:00:00+08:00\n"
            "zotero_item_key: ABCDEFGH\nzotero_type: review\nzotero_publication_title: Old Journal\nraw_path: raw/papers/example.pdf\n"
            "zotero_doi: 10.1234/old\n---\n\n## 一句话总结\n\n保持正文不变。\n",
            encoding="utf-8",
        )
        self.item = {
            "key": "ABCDEFGH", "version": 3,
            "data": {"key": "ABCDEFGH", "itemType": "journalArticle", "title": "New title", "publicationTitle": "Journal of Examples", "DOI": "10.1234/new", "PMID": "", "ISSN": "", "url": "", "volume": "", "issue": "", "pages": "", "version": 3, "tags": []},
        }
        self.manager.zotero_web_get = Mock(return_value=self.item)
        self.manager.zotero_web_get_root = Mock(return_value=[])
        self.manager.zotero_web_put = Mock(return_value={})
        self.manager.zotero_web_patch = Mock(return_value={})

    def test_zotero_web_patch_uses_version_guard_and_patch_method(self):
        manager = WikiSourceManager({
            "wiki_root": str(self.root),
            "zotero": {"library_id": "123", "api_key": "test-key"},
        })
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b""
        with patch("scripts.manage.manager.urllib.request.urlopen", return_value=response) as urlopen:
            result = manager.zotero_web_patch("/items/ABCDEFGH", {"volume": ""}, version=3)

        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), "PATCH")
        self.assertEqual(request.get_header("If-unmodified-since-version"), "3")
        self.assertEqual(request.data, b'{"volume": ""}')
        self.assertEqual(result, {})

    def test_zotero_root_schema_request_uses_api_root(self):
        manager = WikiSourceManager({
            "wiki_root": str(self.root),
            "zotero": {"library_id": "123", "api_key": "test-key", "web_api_url": "https://api.zotero.org"},
        })
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'[{"field":"proceedingsTitle"}]'
        with patch("scripts.manage.manager.urllib.request.urlopen", return_value=response) as urlopen:
            fields = manager.zotero_web_get_root("/itemTypeFields?itemType=conferencePaper")

        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.zotero.org/itemTypeFields?itemType=conferencePaper")
        self.assertEqual(fields, [{"field": "proceedingsTitle"}])

    def test_pull_previews_mapped_fields_without_editing(self):
        original = self.source.read_text(encoding="utf-8")
        result = self.manager.pull(source_file="sources/example.md")
        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["items"][0]["changes"]["title"]["after"], "New title")
        self.assertEqual(result["items"][0]["changes"]["zotero_publication_title"]["after"], "Journal of Examples")
        self.assertEqual(result["items"][0]["changes"]["zotero_doi"]["after"], "10.1234/new")
        self.assertNotIn("zotero_type", result["items"][0]["changes"])
        self.assertEqual(self.source.read_text(encoding="utf-8"), original)

    def test_pull_maps_book_section_container_title_from_book_title(self):
        self.item["data"].update({"itemType": "bookSection", "bookTitle": "Collected Memory Studies"})

        result = self.manager.pull(source_file="sources/example.md")

        self.assertTrue(result["success"])
        self.assertEqual(
            result["items"][0]["changes"]["zotero_publication_title"]["after"],
            "Collected Memory Studies",
        )

    def test_push_maps_book_section_container_title_to_book_title(self):
        self.item["data"].update({"itemType": "bookSection", "bookTitle": "Old Book Title"})

        result = self.manager.push(source_file="sources/example.md")

        self.assertTrue(result["success"], result)
        changes = result["items"][0]["changes"]
        self.assertEqual(changes["bookTitle"]["after"], "Old Journal")
        self.assertNotIn("publicationTitle", changes)

    def test_push_previews_explicit_verified_abstract_to_zotero(self):
        self.item["data"]["abstractNote"] = "旧的截断摘要……"
        verified_abstract = "这是依据原文核验的完整摘要。"
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", f'zotero_abstract: "{verified_abstract}"\nzotero_doi:'
            ),
            encoding="utf-8",
        )

        result = self.manager.push(source_file="sources/example.md")

        self.assertTrue(result["success"], result)
        self.assertTrue(result["dry_run"])
        change = result["items"][0]["changes"]["abstractNote"]
        self.assertEqual(change["before"], "旧的截断摘要……")
        self.assertEqual(change["after"], verified_abstract)
        self.assertEqual(change["source_field"], "zotero_abstract")

    def test_pull_preserves_verified_thesis_subtype_for_manuscript(self):
        text = self.source.read_text(encoding="utf-8").replace("zotero_type: review", "zotero_type: thesis")
        self.source.write_text(text, encoding="utf-8")
        self.item["data"]["itemType"] = "manuscript"

        result = self.manager.pull(source_file="sources/example.md")

        self.assertTrue(result["success"])
        self.assertNotIn("zotero_type", result["items"][0]["changes"])

    def test_pull_previews_pubmed_id(self):
        self.item["data"]["PMID"] = "9248053"
        result = self.manager.pull(source_file="sources/example.md")
        self.assertTrue(result["success"])
        self.assertEqual(result["items"][0]["changes"]["zotero_pmid"]["after"], "9248053")

    def test_pull_previews_zotero_date_only_when_declared(self):
        self.item["data"]["date"] = "2021"
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_date: ''\nzotero_doi:"
            ),
            encoding="utf-8",
        )

        result = self.manager.pull(source_file="sources/example.md")

        self.assertEqual(result["items"][0]["changes"]["zotero_date"]["after"], "2021")

    def test_pull_previews_declared_thesis_fields(self):
        self.item["data"].update({"itemType": "thesis", "university": "华中师范大学", "thesisType": "博士"})
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_university: ''\nzotero_thesis_type: ''\nzotero_doi:"
            ),
            encoding="utf-8",
        )

        result = self.manager.pull(source_file="sources/example.md")

        self.assertTrue(result["success"])
        changes = result["items"][0]["changes"]
        self.assertEqual(changes["zotero_university"]["after"], "华中师范大学")
        self.assertEqual(changes["zotero_thesis_type"]["after"], "博士")

    def test_pull_only_includes_declared_optional_native_type_fields(self):
        self.item["data"].update({"itemType": "conferencePaper", "proceedingsTitle": "Proceedings", "conferenceName": "Example Conference"})
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_item_type: conferencePaper\nzotero_proceedings_title: ''\nzotero_doi:"),
            encoding="utf-8",
        )

        result = self.manager.pull(source_file="sources/example.md")

        changes = result["items"][0]["changes"]
        self.assertEqual(changes["zotero_proceedings_title"]["after"], "Proceedings")
        self.assertNotIn("zotero_conference_name", changes)

    def test_pull_previews_declared_zotero_creators(self):
        creators = [{"creatorType": "editor", "firstName": "Jerome R.", "lastName": "Busemeyer"}]
        self.item["data"]["creators"] = creators
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_type: review", "zotero_type: book\nzotero_creators: []"
            ),
            encoding="utf-8",
        )

        result = self.manager.pull(source_file="sources/example.md")

        self.assertTrue(result["success"])
        self.assertEqual(result["items"][0]["changes"]["zotero_creators"]["after"], creators)

    def test_pull_writes_creator_list_as_yaml_and_preserves_body(self):
        creators = [{"creatorType": "editor", "firstName": "Jerome R.", "lastName": "Busemeyer"}]
        self.item["data"]["creators"] = creators
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_type: review", "zotero_type: book\nzotero_creators:\n  - creatorType: author\n    name: Old Editor"
            ),
            encoding="utf-8",
        )

        result = self.manager.pull(source_file="sources/example.md", yes=True, dry_run=False)

        self.assertTrue(result["success"], result)
        meta, body = frontmatter(self.source.read_text(encoding="utf-8"))
        self.assertEqual(meta["zotero_creators"], creators)
        self.assertIn("保持正文不变。", body)

    def test_push_previews_declared_creator_roles(self):
        creators = [{"creatorType": "editor", "firstName": "Jerome R.", "lastName": "Busemeyer"}]
        self.item["data"].update({
            "itemType": "book", "creators": [], "title": "Old title",
            "publicationTitle": "Old Journal", "DOI": "10.1234/old",
        })
        self.manager.zotero_web_get_root.return_value = [{"creatorType": "author"}, {"creatorType": "editor"}]
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_type: review", "zotero_type: book\nzotero_creators: " + json.dumps(creators)
            ),
            encoding="utf-8",
        )

        result = self.manager.push(source_file="sources/example.md")

        self.assertTrue(result["success"], result)
        self.assertEqual(result["items"][0]["changes"]["creators"]["after"], creators)
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_writes_creators_with_version_guard_and_readback(self):
        creators = [{"creatorType": "editor", "firstName": "Jerome R.", "lastName": "Busemeyer"}]
        self.item["data"].update({
            "itemType": "book", "creators": [], "title": "Old title",
            "publicationTitle": "Old Journal", "DOI": "10.1234/old",
        })
        self.manager.zotero_web_get_root.return_value = [{"creatorType": "editor"}]
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_type: review", "zotero_type: book\nzotero_creators: " + json.dumps(creators)
            ),
            encoding="utf-8",
        )
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "creators": creators, "version": 4}}
        self.manager.zotero_web_get.side_effect = [self.item, updated]

        result = self.manager.push(source_file="sources/example.md", yes=True, dry_run=False)

        self.assertTrue(result["success"], result)
        args, kwargs = self.manager.zotero_web_patch.call_args
        self.assertEqual(args[1], {"creators": creators})
        self.assertEqual(kwargs["version"], 3)

    def test_push_rejects_creator_type_not_allowed_for_item_type(self):
        self.item["data"].update({"itemType": "book", "creators": []})
        self.manager.zotero_web_get_root.return_value = [{"creatorType": "author"}]
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_type: review", "zotero_type: book\nzotero_creators: [{creatorType: editor, name: Editor, fieldMode: 1}]"
            ),
            encoding="utf-8",
        )

        result = self.manager.push(source_file="sources/example.md")

        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "unsupported-zotero-creator-type")
        self.manager.zotero_web_patch.assert_not_called()

    def test_pull_rejects_non_numeric_pubmed_id(self):
        original = self.source.read_text(encoding="utf-8")
        self.item["data"]["PMID"] = "PMID: 9248053"
        result = self.manager.pull(source_file="sources/example.md")
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-zotero-pmid")
        self.assertEqual(self.source.read_text(encoding="utf-8"), original)

    def test_pull_writes_only_frontmatter_after_confirmation(self):
        result = self.manager.pull(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertTrue(result["success"], result)
        self.assertFalse(result["dry_run"])
        meta, body = frontmatter(self.source.read_text(encoding="utf-8"))
        self.assertEqual(meta["title"], "New title")
        self.assertEqual(meta["zotero_publication_title"], "Journal of Examples")
        self.assertEqual(meta["zotero_doi"], "10.1234/new")
        self.assertEqual(meta["zotero_type"], "review")
        self.assertEqual(meta["raw_path"], "raw/papers/example.pdf")
        self.assertIn("保持正文不变。", body)
        self.manager.zotero_web_put.assert_not_called()

    def test_pull_does_not_clear_source_when_zotero_field_is_empty(self):
        self.item["data"]["DOI"] = ""
        result = self.manager.pull(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "unresolved-empty-zotero-fields")
        meta, _ = frontmatter(self.source.read_text(encoding="utf-8"))
        self.assertEqual(meta["zotero_doi"], "10.1234/old")

    def test_push_previews_item_fields_without_writing(self):
        result = self.manager.push(source_file="sources/example.md")
        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["items"][0]["changes"]["title"]["after"], "Old title")
        self.assertEqual(result["items"][0]["changes"]["publicationTitle"]["after"], "Old Journal")
        self.assertEqual(result["items"][0]["changes"]["DOI"]["after"], "10.1234/old")
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_previews_zotero_date_without_inference(self):
        self.item["data"]["date"] = "2021"
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_date: '2020-05'\nzotero_doi:"
            ),
            encoding="utf-8",
        )

        result = self.manager.push(source_file="sources/example.md")

        self.assertTrue(result["success"])
        self.assertEqual(result["items"][0]["changes"]["date"]["after"], "2020-05")
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_previews_declared_thesis_fields(self):
        self.item["data"].update({"itemType": "thesis", "university": "旧学校", "thesisType": "硕士"})
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_university: 华中师范大学\nzotero_thesis_type: 博士\nzotero_doi:"
            ),
            encoding="utf-8",
        )

        result = self.manager.push(source_file="sources/example.md")

        self.assertTrue(result["success"])
        changes = result["items"][0]["changes"]
        self.assertEqual(changes["university"]["after"], "华中师范大学")
        self.assertEqual(changes["thesisType"]["after"], "博士")
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_writes_zotero_date_with_version_guard_and_readback(self):
        self.item["data"].update({"title": "Old title", "publicationTitle": "Old Journal", "DOI": "10.1234/old", "date": "2021"})
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_date: '2020-05'\nzotero_doi:"
            ),
            encoding="utf-8",
        )
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "date": "2020-05", "version": 4}}
        self.manager.zotero_web_get.side_effect = [self.item, updated]

        result = self.manager.push(source_file="sources/example.md", yes=True, dry_run=False)

        self.assertTrue(result["success"], result)
        self.assertTrue(result["stats"]["written"])
        args, kwargs = self.manager.zotero_web_patch.call_args
        self.assertEqual(args[1], {"date": "2020-05"})
        self.assertEqual(kwargs["version"], 3)

    def test_push_previews_native_type_change_and_migrates_publication_title(self):
        text = self.source.read_text(encoding="utf-8").replace(
            "zotero_doi: 10.1234/old",
            "zotero_doi: 10.1234/old\nzotero_item_type: conferencePaper\n"
            "zotero_proceedings_title: Journal of Examples\n"
            "zotero_conference_name: Example Conference\nzotero_event_place: Enna, Italy\n"
            "zotero_isbn: 979-8-4007-2015-4\nzotero_pages: 430-432",
        )
        self.source.write_text(text, encoding="utf-8")
        self.item["data"].update({"publicationTitle": "Journal of Examples", "pages": "430-432"})
        self.manager.zotero_web_get_root.side_effect = [
            [{"field": field} for field in ("title", "abstractNote", "proceedingsTitle", "conferenceName", "publisher", "place", "date", "eventPlace", "pages", "DOI", "ISBN", "url", "ISSN")],
            [{"field": field} for field in ("title", "abstractNote", "publicationTitle", "volume", "issue", "pages", "DOI", "ISBN", "url", "ISSN")],
        ]

        result = self.manager.push(source_file="sources/example.md")

        self.assertTrue(result["success"])
        changes = result["items"][0]["changes"]
        self.assertEqual(changes["itemType"]["after"], "conferencePaper")
        self.assertEqual(changes["proceedingsTitle"]["after"], "Journal of Examples")
        self.assertEqual(changes["conferenceName"]["after"], "Example Conference")
        self.assertEqual(changes["eventPlace"]["after"], "Enna, Italy")
        self.assertNotIn("publicationTitle", changes)
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_writes_native_type_change_with_version_guard_and_readback(self):
        text = self.source.read_text(encoding="utf-8").replace(
            "zotero_doi: 10.1234/old",
            "zotero_doi: 10.1234/old\nzotero_item_type: conferencePaper\n"
            "zotero_proceedings_title: Journal of Examples\n"
            "zotero_conference_name: Example Conference\nzotero_event_place: Enna, Italy",
        )
        self.source.write_text(text, encoding="utf-8")
        self.item["data"].update({"publicationTitle": "Journal of Examples", "pages": "430-432"})
        target_fields = [{"field": field} for field in ("title", "abstractNote", "proceedingsTitle", "conferenceName", "publisher", "place", "date", "eventPlace", "pages", "DOI", "ISBN", "url", "ISSN")]
        old_fields = [{"field": field} for field in ("title", "abstractNote", "publicationTitle", "volume", "issue", "pages", "DOI", "ISBN", "url", "ISSN")]
        updated_data = {**self.item["data"], "title": "Old title", "DOI": "10.1234/old", "itemType": "conferencePaper", "proceedingsTitle": "Journal of Examples", "conferenceName": "Example Conference", "eventPlace": "Enna, Italy", "version": 4}
        updated = {"key": "ABCDEFGH", "version": 4, "data": updated_data}
        self.manager.zotero_web_get.side_effect = [self.item, updated]
        self.manager.zotero_web_get_root.side_effect = [target_fields, old_fields]

        result = self.manager.push(source_file="sources/example.md", yes=True, dry_run=False)

        self.assertTrue(result["success"], result)
        self.assertTrue(result["stats"]["written"])
        args, kwargs = self.manager.zotero_web_patch.call_args
        self.assertEqual(args[1]["itemType"], "conferencePaper")
        self.assertEqual(args[1]["proceedingsTitle"], "Journal of Examples")
        self.assertEqual(kwargs["version"], 3)

    def test_push_blocks_native_type_change_that_would_drop_unmapped_fields(self):
        text = self.source.read_text(encoding="utf-8").replace(
            "zotero_doi: 10.1234/old",
            "zotero_doi: 10.1234/old\nzotero_item_type: conferencePaper\n"
            "zotero_proceedings_title: Journal of Examples",
        )
        self.source.write_text(text, encoding="utf-8")
        self.item["data"].update({"publicationTitle": "Journal of Examples", "issue": "2"})
        self.manager.zotero_web_get_root.side_effect = [
            [{"field": field} for field in ("title", "proceedingsTitle", "conferenceName", "publisher", "place", "date", "eventPlace", "pages", "DOI", "ISBN", "url", "ISSN")],
            [{"field": field} for field in ("title", "publicationTitle", "issue", "pages", "DOI", "ISBN", "url", "ISSN")],
        ]

        result = self.manager.push(source_file="sources/example.md", yes=True, dry_run=False)

        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "item-type-field-loss")
        self.assertIn("issue", [row["field"] for row in result["conflicts"]])
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_previews_pubmed_id(self):
        text = self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_pmid: 9248053\nzotero_doi:")
        self.source.write_text(text, encoding="utf-8")
        result = self.manager.push(source_file="sources/example.md")
        self.assertTrue(result["success"])
        self.assertEqual(result["items"][0]["changes"]["PMID"]["after"], "9248053")
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_writes_pubmed_id_with_version_guard_and_readback(self):
        text = self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_pmid: 9248053\nzotero_doi:")
        self.source.write_text(text, encoding="utf-8")
        self.item["data"].update({"title": "Old title", "publicationTitle": "Old Journal", "DOI": "10.1234/old"})
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "PMID": "9248053", "version": 4}}
        self.manager.zotero_web_get.side_effect = [self.item, updated]
        result = self.manager.push(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertTrue(result["success"])
        self.assertTrue(result["stats"]["written"])
        args, kwargs = self.manager.zotero_web_patch.call_args
        self.assertEqual(args[1], {"PMID": "9248053"})
        self.assertEqual(kwargs["version"], 3)

    def test_push_rejects_non_numeric_pubmed_id(self):
        text = self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_pmid: 'PMID: 9248053'\nzotero_doi:")
        self.source.write_text(text, encoding="utf-8")
        result = self.manager.push(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-pmid")
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_previews_explicit_field_clear(self):
        self.item["data"]["volume"] = "5"
        result = self.manager.push(source_file="sources/example.md", clear_fields=["zotero_volume"])
        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["items"][0]["clear_fields"], ["zotero_volume"])
        self.assertEqual(result["items"][0]["changes"]["volume"], {"before": "5", "after": None, "source_field": "zotero_volume"})
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_clears_explicit_field_and_verifies_readback(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_publication_title: Old Journal", "zotero_publication_title: Journal of Examples"), encoding="utf-8")
        self.item["data"]["volume"] = "5"
        self.item["data"]["title"] = "Old title"
        self.item["data"]["DOI"] = "10.1234/old"
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "version": 4, "volume": ""}}
        self.manager.zotero_web_get.side_effect = [self.item, updated]
        result = self.manager.push(source_file="sources/example.md", clear_fields=["zotero_volume"], yes=True, dry_run=False)
        self.assertTrue(result["success"])
        self.assertTrue(result["stats"]["written"])
        args, kwargs = self.manager.zotero_web_patch.call_args
        self.assertEqual(args[1], {"volume": ""})
        self.assertEqual(kwargs["version"], 3)

    def test_push_rejects_clearing_nonempty_source_field(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_volume: '5'\nzotero_doi:"), encoding="utf-8")
        result = self.manager.push(source_file="sources/example.md", clear_fields=["zotero_volume"])
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "clear-field-not-empty-in-source")
        self.manager.zotero_web_get.assert_not_called()

    def test_push_rejects_unmapped_clear_field(self):
        result = self.manager.push(source_file="sources/example.md", clear_fields=["zotero_item_key"])
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "unsupported-clear-field")
        self.manager.zotero_web_get.assert_not_called()

    def test_push_uses_version_and_verifies_readback(self):
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "title": "Old title", "publicationTitle": "Old Journal", "DOI": "10.1234/old", "version": 4}}
        self.manager.zotero_web_get.side_effect = [self.item, updated]
        result = self.manager.push(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertTrue(result["success"])
        self.assertTrue(result["stats"]["written"])
        args, kwargs = self.manager.zotero_web_patch.call_args
        self.assertEqual(args[0], "/items/ABCDEFGH")
        self.assertEqual(args[1]["title"], "Old title")
        self.assertEqual(args[1]["publicationTitle"], "Old Journal")
        self.assertEqual(args[1]["DOI"], "10.1234/old")
        self.assertEqual(kwargs["version"], 3)
        self.assertEqual(self.source.read_text(encoding="utf-8").count("保持正文不变。"), 1)

    def test_push_rejects_duplicate_source_binding_before_remote_read(self):
        (self.source.parent / "duplicate.md").write_text(self.source.read_text(encoding="utf-8"), encoding="utf-8")
        result = self.manager.push(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "source-binding-not-unique")
        self.manager.zotero_web_get.assert_not_called()

    def test_push_rejects_unsupported_item_field(self):
        del self.item["data"]["DOI"]
        result = self.manager.push(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "unsupported-zotero-fields")
        self.manager.zotero_web_patch.assert_not_called()

    def test_note_item_cannot_be_used_for_property_sync(self):
        self.item["data"]["itemType"] = "note"
        result = self.manager.pull(item_key="ABCDEFGH")
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-zotero-item")

    def test_child_item_cannot_be_used_for_property_sync(self):
        self.item["data"]["parentItem"] = "PARENT12"
        result = self.manager.push(item_key="ABCDEFGH", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-zotero-item")
        self.manager.zotero_web_patch.assert_not_called()

    def test_pull_rejects_invalid_remote_doi(self):
        self.item["data"]["DOI"] = "not-a-doi"
        result = self.manager.pull(item_key="ABCDEFGH", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-zotero-doi")
        self.assertIn("zotero_doi: 10.1234/old", self.source.read_text(encoding="utf-8"))

    def test_pull_preserves_one_issn_already_in_zotero_multivalue(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_issn: 0965-8211\nzotero_doi:"), encoding="utf-8")
        self.item["data"]["ISSN"] = "0965-8211, 1464-0686"
        result = self.manager.pull(item_key="ABCDEFGH")
        self.assertTrue(result["success"])
        self.assertNotIn("zotero_issn", result["items"][0]["changes"])

    def test_push_preserves_other_zotero_issn(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_issn: 0965-8211\nzotero_doi:"), encoding="utf-8")
        self.item["data"]["ISSN"] = "0965-8211, 1464-0686"
        result = self.manager.push(item_key="ABCDEFGH")
        self.assertTrue(result["success"])
        self.assertNotIn("ISSN", result["items"][0]["changes"])
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_blocks_loss_of_multivalue_issn(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_issn: 9999-9999\nzotero_doi:"), encoding="utf-8")
        self.item["data"]["ISSN"] = "0965-8211, 1464-0686"
        result = self.manager.push(item_key="ABCDEFGH", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "multivalue-issn-loss")
        self.manager.zotero_web_patch.assert_not_called()

    def test_push_replaces_verified_multivalue_issn_only_with_explicit_flag(self):
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_issn: 0965-8211; 1464-0687\nzotero_doi:"
            ),
            encoding="utf-8",
        )
        self.item["data"]["ISSN"] = "0965-8211; 1464-0686"

        preview = self.manager.push(item_key="ABCDEFGH", replace_issn=True)

        self.assertTrue(preview["success"])
        self.assertEqual(
            preview["items"][0]["changes"]["ISSN"]["after"], "0965-8211; 1464-0687"
        )
        self.manager.zotero_web_patch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
