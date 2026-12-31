import os
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.extensions.zotero.bindings import Bindings
from researcher.extensions.zotero.client import ZoteroClient
from researcher.extensions.zotero.items import ZoteroItems
from researcher.extensions.zotero.property_sync import ItemPropertySync
from researcher.wiki.frontmatter import frontmatter


class ItemPropertySyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.client = Mock(spec=ZoteroClient)
        self.sync = ItemPropertySync(Bindings(ZoteroItems(self.root, self.client)))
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
        self.client.zotero_web_get.return_value = self.item
        self.client.zotero_web_get_root.return_value = []
        self.client.zotero_web_put.return_value = {}
        self.client.zotero_web_patch.return_value = {}

    def test_nested_duplicate_blocks_both_directions(self):
        duplicate = self.source.parent / "nested" / "copy.md"
        duplicate.parent.mkdir()
        original = self.source.read_bytes()
        duplicate.write_bytes(original)
        for operation in (self.sync.pull, self.sync.push):
            result = operation(source_file="sources/example.md", yes=True, dry_run=False)
            self.assertEqual(result["errors"][0]["code"], "source-binding-not-unique")
        self.client.zotero_web_get.assert_not_called()
        self.client.zotero_web_patch.assert_not_called()
        self.assertEqual(self.source.read_bytes(), original)

    def test_rebinding_during_get_stops_pull_and_push_before_writes(self):
        original = self.source.read_bytes()
        rebound = original.replace(b"ABCDEFGH", b"OTHER234")

        def fetch(endpoint):
            self.assertEqual(endpoint, "/items/ABCDEFGH")
            self.source.write_bytes(rebound)
            return self.item

        self.client.zotero_web_get.side_effect = fetch
        for operation in (self.sync.pull, self.sync.push):
            with self.subTest(operation=operation.__name__):
                self.source.write_bytes(original)
                self.client.reset_mock()
                result = operation(item_key="ABCDEFGH", yes=True, dry_run=False)
                self.assertFalse(result["success"])
                self.assertEqual(result["errors"][0]["code"], "item-key-mismatch")
                self.assertEqual(self.source.read_bytes(), rebound)
                self.client.zotero_web_get.assert_called_once_with("/items/ABCDEFGH")
                self.client.zotero_web_patch.assert_not_called()

    def test_new_nested_duplicate_during_get_stops_pull_and_push(self):
        original = self.source.read_bytes()

        def fetch(endpoint):
            duplicate.write_bytes(original)
            return self.item

        self.client.zotero_web_get.side_effect = fetch
        for operation in (self.sync.pull, self.sync.push):
            with self.subTest(operation=operation.__name__), tempfile.TemporaryDirectory(dir=self.source.parent) as temp:
                duplicate = Path(temp) / "copy.md"
                self.client.reset_mock()
                result = operation(source_file="sources/example.md", yes=True, dry_run=False)
                self.assertFalse(result["success"])
                self.assertEqual(result["errors"][0]["code"], "source-binding-not-unique")
                self.assertEqual(self.source.read_bytes(), original)
                self.client.zotero_web_get.assert_called_once_with("/items/ABCDEFGH")
                self.client.zotero_web_patch.assert_not_called()

    def test_push_readback_requires_same_top_level_item_even_when_fields_match(self):
        payload = {"title": "Old title", "publicationTitle": "Old Journal", "DOI": "10.1234/old"}
        for field, value in (("key", "OTHER234"), ("itemType", "note"), ("parentItem", "OTHER234"), ("deleted", True)):
            with self.subTest(field=field):
                updated = {**self.item, "version": 4, "data": {**self.item["data"], **payload, "version": 4, field: value}}
                self.client.reset_mock()
                self.client.zotero_web_get.side_effect = [self.item, updated]
                result = self.sync.push(item_key="ABCDEFGH", yes=True, dry_run=False)
                self.assertFalse(result["success"])
                self.assertFalse(result["dry_run"])
                self.assertEqual(result["errors"][0]["code"], "zotero-readback-mismatch")
                self.assertIn(field, result["errors"][0]["fields"])
                self.client.zotero_web_patch.assert_called_once_with("/items/ABCDEFGH", payload, version=3)
                self.assertEqual(self.client.zotero_web_get.call_count, 2)

    def test_push_refuses_invalid_or_inconsistent_versions_before_patch(self):
        for outer, inner in (
            (0, 0), ("", ""), (-1, -1), (False, False), (True, True),
            ("0", "0"), ("bad", "bad"), (1.5, 1.5), (0, 3), (3, 0), (3, 4),
        ):
            with self.subTest(outer=outer, inner=inner):
                self.client.reset_mock()
                self.client.zotero_web_get.return_value = {
                    **self.item, "version": outer, "data": {**self.item["data"], "version": inner},
                }
                result = self.sync.push(item_key="ABCDEFGH", yes=True, dry_run=False)
                self.client.zotero_web_patch.assert_not_called()
                self.client.zotero_web_get.assert_called_once_with("/items/ABCDEFGH")
                self.assertFalse(result["success"])
                self.assertEqual(result["errors"][0]["code"], "missing-zotero-version")

    def test_push_refuses_child_type_before_item_or_schema_requests(self):
        original = self.source.read_text(encoding="utf-8")
        self.client.zotero_web_get_root.return_value = [
            {"field": name} for name in ("title", "publicationTitle", "DOI")
        ]
        for item_type in ("attachment", "note", "annotation", "Attachment", "note/invalid"):
            with self.subTest(item_type=item_type):
                self.client.reset_mock()
                self.source.write_text(
                    original.replace("zotero_type:", f"zotero_item_type: {item_type}\nzotero_type:"),
                    encoding="utf-8",
                )
                result = self.sync.push(item_key="ABCDEFGH", yes=True, dry_run=False)
                self.client.zotero_web_patch.assert_not_called()
                self.client.zotero_web_get_root.assert_not_called()
                self.client.zotero_web_get.assert_not_called()
                self.assertFalse(result["success"])
                self.assertEqual(result["errors"][0]["code"], "invalid-zotero-item-type")

    def test_zotero_web_patch_uses_version_guard_and_patch_method(self):
        client = ZoteroClient({"library_id": "123", "api_key": "test-key"})
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b""
        with patch("researcher.extensions.zotero.client.open_service", return_value=response) as urlopen:
            result = client.zotero_web_patch("/items/ABCDEFGH", {"volume": ""}, version=3)

        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), "PATCH")
        self.assertEqual(request.get_header("If-unmodified-since-version"), "3")
        self.assertEqual(request.data, b'{"volume": ""}')
        self.assertEqual(result, {})

    def test_zotero_root_schema_request_uses_api_root(self):
        client = ZoteroClient({"library_id": "123", "api_key": "test-key", "web_api_url": "https://api.zotero.org"})
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'[{"field":"proceedingsTitle"}]'
        with patch("researcher.extensions.zotero.client.open_service", return_value=response) as urlopen:
            fields = client.zotero_web_get_root("/itemTypeFields?itemType=conferencePaper")

        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.zotero.org/itemTypeFields?itemType=conferencePaper")
        self.assertEqual(fields, [{"field": "proceedingsTitle"}])

    def test_pull_previews_mapped_fields_without_editing(self):
        original = self.source.read_text(encoding="utf-8")
        result = self.sync.pull(source_file="sources/example.md")
        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertFalse(result["consistent"])
        self.assertEqual(result["items"][0]["changes"]["title"]["after"], "New title")
        self.assertEqual(result["items"][0]["changes"]["zotero_publication_title"]["after"], "Journal of Examples")
        self.assertEqual(result["items"][0]["changes"]["zotero_doi"]["after"], "10.1234/new")
        self.assertNotIn("zotero_type", result["items"][0]["changes"])
        self.assertEqual(self.source.read_text(encoding="utf-8"), original)

    def test_pull_maps_book_section_container_title_from_book_title(self):
        self.item["data"].update({"itemType": "bookSection", "bookTitle": "Collected Memory Studies"})

        result = self.sync.pull(source_file="sources/example.md")

        self.assertTrue(result["success"])
        self.assertEqual(
            result["items"][0]["changes"]["zotero_publication_title"]["after"],
            "Collected Memory Studies",
        )

    def test_pull_does_not_classify_unsupported_zotero_type_as_paper(self):
        self.item["data"].update({"itemType": "blogPost", "title": "ACT-R software"})

        result = self.sync.pull(source_file="sources/example.md")

        self.assertTrue(result["success"])
        self.assertNotIn("zotero_type", result["items"][0]["changes"])

    def test_pull_preserves_dataset_subtype_for_zotero_report_item(self):
        text = self.source.read_text(encoding="utf-8").replace("zotero_type: review", "zotero_type: dataset")
        self.source.write_text(text, encoding="utf-8")
        self.item["data"].update({"itemType": "report", "title": "Old title"})

        result = self.sync.pull(source_file="sources/example.md")

        self.assertTrue(result["success"])
        self.assertNotIn("zotero_type", result["items"][0]["changes"])

    def test_push_maps_book_section_container_title_to_book_title(self):
        self.item["data"].update({"itemType": "bookSection", "bookTitle": "Old Book Title"})

        result = self.sync.push(source_file="sources/example.md")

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

        result = self.sync.push(source_file="sources/example.md")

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

        result = self.sync.pull(source_file="sources/example.md")

        self.assertTrue(result["success"])
        self.assertNotIn("zotero_type", result["items"][0]["changes"])

    def test_pull_previews_pubmed_id(self):
        self.item["data"]["PMID"] = "9248053"
        result = self.sync.pull(source_file="sources/example.md")
        self.assertTrue(result["success"])
        self.assertEqual(result["items"][0]["changes"]["zotero_pmid"]["after"], "9248053")

    def test_pull_accepts_short_numeric_pubmed_id(self):
        self.item["data"]["PMID"] = "14"

        result = self.sync.pull(source_file="sources/example.md")

        self.assertTrue(result["success"], result)
        self.assertEqual(result["items"][0]["changes"]["zotero_pmid"]["after"], "14")

    def test_push_accepts_short_numeric_pubmed_id(self):
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_pmid: '14'\nzotero_doi:"
            ),
            encoding="utf-8",
        )

        result = self.sync.push(source_file="sources/example.md")

        self.assertTrue(result["success"], result)
        self.assertEqual(result["items"][0]["changes"]["PMID"]["after"], "14")

    def test_pull_previews_zotero_date_only_when_declared(self):
        self.item["data"]["date"] = "2021"
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_date: ''\nzotero_doi:"
            ),
            encoding="utf-8",
        )

        result = self.sync.pull(source_file="sources/example.md")

        self.assertEqual(result["items"][0]["changes"]["zotero_date"]["after"], "2021")

    def test_pull_previews_declared_thesis_fields(self):
        self.item["data"].update({"itemType": "thesis", "university": "华中师范大学", "thesisType": "博士"})
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_university: ''\nzotero_thesis_type: ''\nzotero_doi:"
            ),
            encoding="utf-8",
        )

        result = self.sync.pull(source_file="sources/example.md")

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

        result = self.sync.pull(source_file="sources/example.md")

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

        result = self.sync.pull(source_file="sources/example.md")

        self.assertTrue(result["success"])
        self.assertEqual(result["items"][0]["changes"]["zotero_creators"]["after"], creators)

    def test_pull_treats_single_name_api_shape_as_canonical_source_shape(self):
        creator = {"creatorType": "author", "name": "章鹏程"}
        expected = [{"creatorType": "author", "firstName": "", "lastName": "章鹏程"}]
        self.item["data"]["creators"] = [creator]
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_type: review",
                'zotero_type: review\nzotero_creators:\n  - creatorType: author\n    firstName: ""\n    lastName: 章鹏程',
            ),
            encoding="utf-8",
        )

        result = self.sync.pull(source_file="sources/example.md")

        self.assertTrue(result["success"], result)
        self.assertNotIn("zotero_creators", result["items"][0]["changes"])

    def test_pull_writes_creator_list_as_yaml_and_preserves_body(self):
        creators = [{"creatorType": "editor", "firstName": "Jerome R.", "lastName": "Busemeyer"}]
        self.item["data"]["creators"] = creators
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_type: review", "zotero_type: book\nzotero_creators:\n  - creatorType: author\n    name: Old Editor"
            ),
            encoding="utf-8",
        )

        result = self.sync.pull(source_file="sources/example.md", yes=True, dry_run=False)

        self.assertTrue(result["success"], result)
        meta, body = frontmatter(self.source.read_text(encoding="utf-8"))
        self.assertEqual(meta["zotero_creators"], creators)
        self.assertIn("保持正文不变。", body)

    def test_pull_inserts_new_zotero_fields_before_extension_fields(self):
        text = self.source.read_text(encoding="utf-8")
        text = text.replace("zotero_doi: 10.1234/old\n", "aliases: [example]\n")
        self.source.write_text(text, encoding="utf-8")

        result = self.sync.pull(source_file="sources/example.md", yes=True, dry_run=False)

        self.assertTrue(result["success"], result)
        yaml_text = self.source.read_text(encoding="utf-8").split("---", 2)[1]
        self.assertLess(yaml_text.index("zotero_doi:"), yaml_text.index("aliases:"))
        self.assertLess(yaml_text.index("raw_path:"), yaml_text.index("aliases:"))
        meta, body = frontmatter(self.source.read_text(encoding="utf-8"))
        self.assertEqual(meta["zotero_doi"], "10.1234/new")
        self.assertEqual(meta["aliases"], ["example"])
        self.assertIn("保持正文不变。", body)

    def test_push_previews_declared_creator_roles(self):
        creators = [{"creatorType": "editor", "firstName": "Jerome R.", "lastName": "Busemeyer"}]
        self.item["data"].update({
            "itemType": "book", "creators": [], "title": "Old title",
            "publicationTitle": "Old Journal", "DOI": "10.1234/old",
        })
        self.client.zotero_web_get_root.return_value = [{"creatorType": "author"}, {"creatorType": "editor"}]
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_type: review", "zotero_type: book\nzotero_creators: " + json.dumps(creators)
            ),
            encoding="utf-8",
        )

        result = self.sync.push(source_file="sources/example.md")

        self.assertTrue(result["success"], result)
        self.assertEqual(result["items"][0]["changes"]["creators"]["after"], creators)
        self.client.zotero_web_patch.assert_not_called()

    def test_push_writes_creators_with_version_guard_and_readback(self):
        creators = [{"creatorType": "editor", "firstName": "Jerome R.", "lastName": "Busemeyer"}]
        self.item["data"].update({
            "itemType": "book", "creators": [], "title": "Old title",
            "publicationTitle": "Old Journal", "DOI": "10.1234/old",
        })
        self.client.zotero_web_get_root.return_value = [{"creatorType": "editor"}]
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_type: review", "zotero_type: book\nzotero_creators: " + json.dumps(creators)
            ),
            encoding="utf-8",
        )
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "creators": creators, "version": 4}}
        self.client.zotero_web_get.side_effect = [self.item, updated]

        result = self.sync.push(source_file="sources/example.md", yes=True, dry_run=False)

        self.assertTrue(result["success"], result)
        args, kwargs = self.client.zotero_web_patch.call_args
        self.assertEqual(args[1], {"creators": creators})
        self.assertEqual(kwargs["version"], 3)

    def test_push_strips_field_mode_from_single_field_creator_payload(self):
        source_creators = [{"creatorType": "author", "name": "郭永玉", "fieldMode": 1}]
        api_creators = [{"creatorType": "author", "name": "郭永玉"}]
        self.item["data"].update({
            "itemType": "journalArticle", "creators": [], "title": "Old title",
            "publicationTitle": "Old Journal", "DOI": "10.1234/old",
        })
        self.client.zotero_web_get_root.return_value = [{"creatorType": "author"}]
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_type: review", "zotero_type: review\nzotero_creators: " + json.dumps(source_creators, ensure_ascii=False)
            ),
            encoding="utf-8",
        )
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "creators": api_creators, "version": 4}}
        self.client.zotero_web_get.side_effect = [self.item, updated]

        result = self.sync.push(source_file="sources/example.md", yes=True, dry_run=False)

        self.assertTrue(result["success"], result)
        self.assertEqual(result["items"][0]["changes"]["creators"]["after"], api_creators)
        self.assertEqual(self.client.zotero_web_patch.call_args.args[1], {"creators": api_creators})

    def test_push_treats_single_field_last_name_as_zotero_name(self):
        api_creators = [{"creatorType": "author", "name": "章鹏程"}]
        self.client.zotero_web_get_root.return_value = [{"creatorType": "author"}]
        self.item["data"].update({
            "creators": api_creators,
            "title": "New title",
            "publicationTitle": "Journal of Examples",
            "DOI": "10.1234/new",
        })
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_type: review", "zotero_type: review\nzotero_creators:\n  - creatorType: author\n    firstName: \"\"\n    lastName: 章鹏程"
            ).replace(
                "title: Old title", "title: New title"
            ).replace(
                "zotero_publication_title: Old Journal", "zotero_publication_title: Journal of Examples"
            ).replace(
                "zotero_doi: 10.1234/old", "zotero_doi: 10.1234/new"
            ),
            encoding="utf-8",
        )

        result = self.sync.push(source_file="sources/example.md")

        self.assertTrue(result["success"], result)
        self.assertEqual(result["items"][0]["changes"], {})
        self.assertFalse(result["stats"]["written"])

    def test_push_rejects_creator_type_not_allowed_for_item_type(self):
        self.item["data"].update({"itemType": "book", "creators": []})
        self.client.zotero_web_get_root.return_value = [{"creatorType": "author"}]
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_type: review", "zotero_type: book\nzotero_creators: [{creatorType: editor, name: Editor, fieldMode: 1}]"
            ),
            encoding="utf-8",
        )

        result = self.sync.push(source_file="sources/example.md")

        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "unsupported-zotero-creator-type")
        self.client.zotero_web_patch.assert_not_called()

    def test_pull_rejects_non_numeric_pubmed_id(self):
        original = self.source.read_text(encoding="utf-8")
        self.item["data"]["PMID"] = "PMID: 9248053"
        result = self.sync.pull(source_file="sources/example.md")
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-zotero-pmid")
        self.assertEqual(self.source.read_text(encoding="utf-8"), original)

    def test_pull_writes_only_frontmatter_after_confirmation(self):
        result = self.sync.pull(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertTrue(result["success"], result)
        self.assertFalse(result["dry_run"])
        self.assertTrue(result["consistent"])
        meta, body = frontmatter(self.source.read_text(encoding="utf-8"))
        self.assertEqual(meta["title"], "New title")
        self.assertEqual(meta["zotero_publication_title"], "Journal of Examples")
        self.assertEqual(meta["zotero_doi"], "10.1234/new")
        self.assertEqual(meta["zotero_type"], "review")
        self.assertEqual(meta["raw_path"], "raw/papers/example.pdf")
        self.assertIn("保持正文不变。", body)
        self.client.zotero_web_put.assert_not_called()

    def test_pull_reports_consistent_when_no_fields_need_alignment(self):
        text = self.source.read_text(encoding="utf-8")
        text = text.replace("Old title", "New title")
        text = text.replace("Old Journal", "Journal of Examples")
        text = text.replace("10.1234/old", "10.1234/new")
        self.source.write_text(text, encoding="utf-8")

        result = self.sync.pull(source_file="sources/example.md")

        self.assertTrue(result["success"], result)
        self.assertTrue(result["consistent"])
        self.assertEqual(result["items"][0]["changes"], {})

    def test_pull_writes_non_conflicting_fields_when_zotero_field_is_empty(self):
        original = self.source.read_text(encoding="utf-8")
        self.source.write_text(
            original.replace("title: Old title", "title: New title")
            .replace("zotero_publication_title: Old Journal\n", "")
            .replace("zotero_doi: 10.1234/old", "zotero_doi: 10.1234/new")
            .replace("zotero_doi:", "zotero_issn: 1671-6981\nzotero_doi:"),
            encoding="utf-8",
        )
        self.item["data"].update({
            "publicationTitle": "心理科学",
            "volume": "38",
            "issue": "6",
            "pages": "1445-1451",
            "ISSN": "",
        })

        preview = self.sync.pull(source_file="sources/example.md")
        self.assertTrue(preview["success"], preview)
        self.assertFalse(preview["consistent"])
        self.assertEqual(preview["conflicts"][0]["field"], "zotero_issn")
        self.assertEqual(preview["stats"]["fields_changed"], 4)

        result = self.sync.pull(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertTrue(result["success"], result)
        self.assertFalse(result["dry_run"])
        self.assertFalse(result["consistent"])
        self.assertEqual(result["conflicts"][0]["field"], "zotero_issn")
        self.assertEqual(result["stats"], {"fields_changed": 4, "written": True})
        meta, _ = frontmatter(self.source.read_text(encoding="utf-8"))
        self.assertEqual(meta["zotero_issn"], "1671-6981")
        self.assertEqual(meta["zotero_publication_title"], "心理科学")
        self.assertEqual(meta["zotero_volume"], "38")
        self.assertEqual(meta["zotero_issue"], "6")
        self.assertEqual(meta["zotero_pages"], "1445-1451")
        self.assertEqual(meta["zotero_doi"], "10.1234/new")

    def test_push_previews_item_fields_without_writing(self):
        result = self.sync.push(source_file="sources/example.md")
        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["items"][0]["changes"]["title"]["after"], "Old title")
        self.assertEqual(result["items"][0]["changes"]["publicationTitle"]["after"], "Old Journal")
        self.assertEqual(result["items"][0]["changes"]["DOI"]["after"], "10.1234/old")
        self.client.zotero_web_patch.assert_not_called()

    def test_push_previews_zotero_date_without_inference(self):
        self.item["data"]["date"] = "2021"
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_date: '2020-05'\nzotero_doi:"
            ),
            encoding="utf-8",
        )

        result = self.sync.push(source_file="sources/example.md")

        self.assertTrue(result["success"])
        self.assertEqual(result["items"][0]["changes"]["date"]["after"], "2020-05")
        self.client.zotero_web_patch.assert_not_called()

    def test_push_previews_declared_thesis_fields(self):
        self.item["data"].update({"itemType": "thesis", "university": "旧学校", "thesisType": "硕士"})
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_university: 华中师范大学\nzotero_thesis_type: 博士\nzotero_doi:"
            ),
            encoding="utf-8",
        )

        result = self.sync.push(source_file="sources/example.md")

        self.assertTrue(result["success"])
        changes = result["items"][0]["changes"]
        self.assertEqual(changes["university"]["after"], "华中师范大学")
        self.assertEqual(changes["thesisType"]["after"], "博士")
        self.client.zotero_web_patch.assert_not_called()

    def test_push_writes_zotero_date_with_version_guard_and_readback(self):
        self.item["data"].update({"title": "Old title", "publicationTitle": "Old Journal", "DOI": "10.1234/old", "date": "2021"})
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_date: '2020-05'\nzotero_doi:"
            ),
            encoding="utf-8",
        )
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "date": "2020-05", "version": 4}}
        self.client.zotero_web_get.side_effect = [self.item, updated]

        result = self.sync.push(source_file="sources/example.md", yes=True, dry_run=False)

        self.assertTrue(result["success"], result)
        self.assertTrue(result["stats"]["written"])
        args, kwargs = self.client.zotero_web_patch.call_args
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
        self.client.zotero_web_get_root.side_effect = [
            [{"field": field} for field in ("title", "abstractNote", "proceedingsTitle", "conferenceName", "publisher", "place", "date", "eventPlace", "pages", "DOI", "ISBN", "url", "ISSN")],
            [{"field": field} for field in ("title", "abstractNote", "publicationTitle", "volume", "issue", "pages", "DOI", "ISBN", "url", "ISSN")],
        ]

        result = self.sync.push(source_file="sources/example.md")

        self.assertTrue(result["success"])
        changes = result["items"][0]["changes"]
        self.assertEqual(changes["itemType"]["after"], "conferencePaper")
        self.assertEqual(changes["proceedingsTitle"]["after"], "Journal of Examples")
        self.assertEqual(changes["conferenceName"]["after"], "Example Conference")
        self.assertEqual(changes["eventPlace"]["after"], "Enna, Italy")
        self.assertNotIn("publicationTitle", changes)
        self.client.zotero_web_patch.assert_not_called()

    def test_push_migrates_journal_article_to_book_section_and_preserves_creators(self):
        creators = [
            {"creatorType": "author", "firstName": "Vern L.", "lastName": "Bengtson"},
            {"creatorType": "author", "firstName": "Joseph A.", "lastName": "Kuypers"},
            {"creatorType": "editor", "firstName": "Joep M. A.", "lastName": "Munnichs"},
        ]
        text = self.source.read_text(encoding="utf-8").replace(
            "zotero_type: review", "zotero_type: book-chapter"
        ).replace(
            "zotero_publication_title: Old Journal",
            "zotero_publication_title: Life-Span and Change in a Gerontological Perspective",
        ).replace(
            "zotero_doi: 10.1234/old",
            "zotero_doi: 10.1016/B978-0-12-510260-5.50020-7\n"
            "zotero_item_type: bookSection\nzotero_isbn: 9780125102605\n"
            "zotero_publisher: Academic Press\nzotero_creators: " + json.dumps(creators),
        )
        self.source.write_text(text, encoding="utf-8")
        self.item["data"].update({
            "publicationTitle": "Life-Span and Change in a Gerontological Perspective",
            "DOI": "10.1086/308579",
            "volume": "532",
            "issue": "1",
        })
        self.client.zotero_web_get_root.side_effect = [
            [{"field": field} for field in ("title", "bookTitle", "DOI", "ISBN", "publisher", "pages", "url", "date", "edition")],
            [{"field": field} for field in ("title", "publicationTitle", "volume", "issue", "DOI", "ISBN", "url", "pages")],
            [{"creatorType": role} for role in ("author", "editor")],
        ]

        result = self.sync.push(
            source_file="sources/example.md",
            clear_fields=["zotero_volume", "zotero_issue"],
        )

        self.assertTrue(result["success"], result)
        changes = result["items"][0]["changes"]
        self.assertEqual(changes["itemType"]["after"], "bookSection")
        self.assertEqual(changes["bookTitle"]["after"], "Life-Span and Change in a Gerontological Perspective")
        self.assertEqual(changes["DOI"]["after"], "10.1016/b978-0-12-510260-5.50020-7")
        self.assertEqual(changes["creators"]["after"], creators)
        self.assertNotIn("publicationTitle", changes)
        self.assertEqual(result["items"][0]["clear_fields"], ["zotero_volume", "zotero_issue"])
        self.client.zotero_web_patch.assert_not_called()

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
        self.client.zotero_web_get.side_effect = [self.item, updated]
        self.client.zotero_web_get_root.side_effect = [target_fields, old_fields]

        result = self.sync.push(source_file="sources/example.md", yes=True, dry_run=False)

        self.assertTrue(result["success"], result)
        self.assertTrue(result["stats"]["written"])
        args, kwargs = self.client.zotero_web_patch.call_args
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
        self.client.zotero_web_get_root.side_effect = [
            [{"field": field} for field in ("title", "proceedingsTitle", "conferenceName", "publisher", "place", "date", "eventPlace", "pages", "DOI", "ISBN", "url", "ISSN")],
            [{"field": field} for field in ("title", "publicationTitle", "issue", "pages", "DOI", "ISBN", "url", "ISSN")],
        ]

        result = self.sync.push(source_file="sources/example.md", yes=True, dry_run=False)

        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "item-type-field-loss")
        self.assertIn("issue", [row["field"] for row in result["conflicts"]])
        self.client.zotero_web_patch.assert_not_called()

    def test_push_previews_pubmed_id(self):
        text = self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_pmid: 9248053\nzotero_doi:")
        self.source.write_text(text, encoding="utf-8")
        result = self.sync.push(source_file="sources/example.md")
        self.assertTrue(result["success"])
        self.assertEqual(result["items"][0]["changes"]["PMID"]["after"], "9248053")
        self.client.zotero_web_patch.assert_not_called()

    def test_push_writes_pubmed_id_with_version_guard_and_readback(self):
        text = self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_pmid: 9248053\nzotero_doi:")
        self.source.write_text(text, encoding="utf-8")
        self.item["data"].update({"title": "Old title", "publicationTitle": "Old Journal", "DOI": "10.1234/old"})
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "PMID": "9248053", "version": 4}}
        self.client.zotero_web_get.side_effect = [self.item, updated]
        result = self.sync.push(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertTrue(result["success"])
        self.assertTrue(result["stats"]["written"])
        args, kwargs = self.client.zotero_web_patch.call_args
        self.assertEqual(args[1], {"PMID": "9248053"})
        self.assertEqual(kwargs["version"], 3)

    def test_push_rejects_non_numeric_pubmed_id(self):
        text = self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_pmid: 'PMID: 9248053'\nzotero_doi:")
        self.source.write_text(text, encoding="utf-8")
        result = self.sync.push(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-pmid")
        self.client.zotero_web_patch.assert_not_called()

    def test_push_previews_explicit_field_clear(self):
        self.item["data"]["volume"] = "5"
        result = self.sync.push(source_file="sources/example.md", clear_fields=["zotero_volume"])
        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["items"][0]["clear_fields"], ["zotero_volume"])
        self.assertEqual(result["items"][0]["changes"]["volume"], {"before": "5", "after": None, "source_field": "zotero_volume"})
        self.client.zotero_web_patch.assert_not_called()

    def test_push_clears_explicit_field_and_verifies_readback(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_publication_title: Old Journal", "zotero_publication_title: Journal of Examples"), encoding="utf-8")
        self.item["data"]["volume"] = "5"
        self.item["data"]["title"] = "Old title"
        self.item["data"]["DOI"] = "10.1234/old"
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "version": 4, "volume": ""}}
        self.client.zotero_web_get.side_effect = [self.item, updated]
        result = self.sync.push(source_file="sources/example.md", clear_fields=["zotero_volume"], yes=True, dry_run=False)
        self.assertTrue(result["success"])
        self.assertTrue(result["stats"]["written"])
        args, kwargs = self.client.zotero_web_patch.call_args
        self.assertEqual(args[1], {"volume": ""})
        self.assertEqual(kwargs["version"], 3)

    def test_push_clears_optional_field_not_declared_in_source(self):
        self.item["data"].update({
            "title": "Old title",
            "publicationTitle": "Old Journal",
            "DOI": "10.1234/old",
            "abstractNote": "Misfiled author biography",
        })
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "version": 4, "abstractNote": ""}}
        self.client.zotero_web_get.side_effect = [self.item, updated]

        result = self.sync.push(
            source_file="sources/example.md",
            clear_fields=["zotero_abstract"],
            yes=True,
            dry_run=False,
        )

        self.assertTrue(result["success"], result)
        self.assertTrue(result["stats"]["written"])
        args, kwargs = self.client.zotero_web_patch.call_args
        self.assertEqual(args[1], {"abstractNote": ""})
        self.assertEqual(kwargs["version"], 3)

    def test_push_clears_undeclared_creators_and_verifies_submitted_list(self):
        original = self.source.read_bytes()
        creators = [{"creatorType": "author", "name": "Example"}]
        self.item["data"].update({
            "title": "Old title", "publicationTitle": "Old Journal", "DOI": "10.1234/old", "creators": creators,
        })
        clear = {"item_key": "ABCDEFGH", "clear_fields": ["zotero_creators"]}
        preview = self.sync.push(**clear)
        self.assertTrue(preview["dry_run"])
        self.assertIsNone(preview["items"][0]["changes"]["creators"]["after"])
        self.client.zotero_web_patch.assert_not_called()
        for value, expected in (([], True), (creators, False), (None, False)):
            with self.subTest(value=value):
                self.client.reset_mock()
                updated_data = self.item["data"] | {"version": 4, "creators": value}
                updated = self.item | {"version": 4, "data": updated_data}
                self.client.zotero_web_get.side_effect = [self.item, updated]
                result = self.sync.push(**clear, yes=True, dry_run=False)
                self.client.zotero_web_patch.assert_called_once_with("/items/ABCDEFGH", {"creators": []}, version=3)
                self.assertEqual(self.client.zotero_web_get.call_count, 2)
                self.assertEqual(self.source.read_bytes(), original)
                self.assertEqual(result["success"], expected)
                if expected:
                    self.assertTrue(result["stats"]["written"])
                else:
                    self.assertEqual(result["errors"][0]["code"], "zotero-readback-mismatch")
                    self.assertEqual(result["errors"][0]["fields"], ["creators"])

    def test_push_rejects_clearing_nonempty_source_field(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_volume: '5'\nzotero_doi:"), encoding="utf-8")
        result = self.sync.push(source_file="sources/example.md", clear_fields=["zotero_volume"])
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "clear-field-not-empty-in-source")
        self.client.zotero_web_get.assert_not_called()

    def test_push_rejects_unmapped_clear_field(self):
        result = self.sync.push(source_file="sources/example.md", clear_fields=["zotero_item_key"])
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "unsupported-clear-field")
        self.client.zotero_web_get.assert_not_called()

    def test_push_uses_version_and_verifies_readback(self):
        updated = {**self.item, "version": 4, "data": {**self.item["data"], "title": "Old title", "publicationTitle": "Old Journal", "DOI": "10.1234/old", "version": 4}}
        self.client.zotero_web_get.side_effect = [self.item, updated]
        result = self.sync.push(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertTrue(result["success"])
        self.assertTrue(result["stats"]["written"])
        args, kwargs = self.client.zotero_web_patch.call_args
        self.assertEqual(args[0], "/items/ABCDEFGH")
        self.assertEqual(args[1]["title"], "Old title")
        self.assertEqual(args[1]["publicationTitle"], "Old Journal")
        self.assertEqual(args[1]["DOI"], "10.1234/old")
        self.assertEqual(kwargs["version"], 3)
        self.assertEqual(self.source.read_text(encoding="utf-8").count("保持正文不变。"), 1)

    def test_push_rejects_duplicate_source_binding_before_remote_read(self):
        (self.source.parent / "duplicate.md").write_text(self.source.read_text(encoding="utf-8"), encoding="utf-8")
        result = self.sync.push(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "source-binding-not-unique")
        self.client.zotero_web_get.assert_not_called()

    def test_push_rejects_unsupported_item_field(self):
        del self.item["data"]["DOI"]
        result = self.sync.push(source_file="sources/example.md", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "unsupported-zotero-fields")
        self.client.zotero_web_patch.assert_not_called()

    def test_note_item_cannot_be_used_for_property_sync(self):
        self.item["data"]["itemType"] = "note"
        result = self.sync.pull(item_key="ABCDEFGH")
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-zotero-item")

    def test_child_item_cannot_be_used_for_property_sync(self):
        self.item["data"]["parentItem"] = "PARENT12"
        result = self.sync.push(item_key="ABCDEFGH", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-zotero-item")
        self.client.zotero_web_patch.assert_not_called()

    def test_pull_rejects_invalid_remote_doi(self):
        self.item["data"]["DOI"] = "not-a-doi"
        result = self.sync.pull(item_key="ABCDEFGH", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "invalid-zotero-doi")
        self.assertIn("zotero_doi: 10.1234/old", self.source.read_text(encoding="utf-8"))

    def test_pull_preserves_legacy_doi_suffix_with_angle_brackets(self):
        doi = "10.1002/1098-1063(2000)10:4<352::aid-hipo2>3.0.co;2-d"
        self.item["data"]["DOI"] = doi
        original = self.source.read_text(encoding="utf-8")
        self.source.write_text(original.replace("10.1234/old", doi), encoding="utf-8")

        result = self.sync.pull(source_file="sources/example.md")

        self.assertTrue(result["success"], result)
        self.assertNotIn("zotero_doi", result["items"][0]["changes"])
        self.assertEqual(self.source.read_text(encoding="utf-8").count(doi), 1)

    def test_pull_preserves_one_issn_already_in_zotero_multivalue(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_issn: 0965-8211\nzotero_doi:"), encoding="utf-8")
        self.item["data"]["ISSN"] = "0965-8211, 1464-0686"
        result = self.sync.pull(item_key="ABCDEFGH")
        self.assertTrue(result["success"])
        self.assertNotIn("zotero_issn", result["items"][0]["changes"])

    def test_push_preserves_other_zotero_issn(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_issn: 0965-8211\nzotero_doi:"), encoding="utf-8")
        self.item["data"]["ISSN"] = "0965-8211, 1464-0686"
        result = self.sync.push(item_key="ABCDEFGH")
        self.assertTrue(result["success"])
        self.assertNotIn("ISSN", result["items"][0]["changes"])
        self.client.zotero_web_patch.assert_not_called()

    def test_push_blocks_loss_of_multivalue_issn(self):
        self.source.write_text(self.source.read_text(encoding="utf-8").replace("zotero_doi:", "zotero_issn: 9999-9999\nzotero_doi:"), encoding="utf-8")
        self.item["data"]["ISSN"] = "0965-8211, 1464-0686"
        result = self.sync.push(item_key="ABCDEFGH", yes=True, dry_run=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["conflicts"][0]["issue"], "multivalue-issn-loss")
        self.client.zotero_web_patch.assert_not_called()

    def test_push_replaces_verified_multivalue_issn_only_with_explicit_flag(self):
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_issn: 0965-8211; 1464-0687\nzotero_doi:"
            ),
            encoding="utf-8",
        )
        self.item["data"]["ISSN"] = "0965-8211; 1464-0686"

        preview = self.sync.push(item_key="ABCDEFGH", replace_issn=True)

        self.assertTrue(preview["success"])
        self.assertEqual(
            preview["items"][0]["changes"]["ISSN"]["after"], "0965-8211; 1464-0687"
        )
        self.client.zotero_web_patch.assert_not_called()

    def test_push_explicitly_replaces_duplicate_identical_issn_values(self):
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_issn: 2640-7922\nzotero_doi:"
            ),
            encoding="utf-8",
        )
        self.item["data"]["ISSN"] = "2640-7922, 2640-7922"

        preview = self.sync.push(item_key="ABCDEFGH", replace_issn=True)

        self.assertTrue(preview["success"])
        self.assertEqual(
            preview["items"][0]["changes"]["ISSN"]["after"], "2640-7922"
        )
        self.client.zotero_web_patch.assert_not_called()

    def test_push_does_not_replace_duplicate_issn_without_explicit_flag(self):
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "zotero_doi:", "zotero_issn: 2640-7922\nzotero_doi:"
            ),
            encoding="utf-8",
        )
        self.item["data"]["ISSN"] = "2640-7922, 2640-7922"

        preview = self.sync.push(item_key="ABCDEFGH")

        self.assertTrue(preview["success"])
        self.assertNotIn("ISSN", preview["items"][0]["changes"])
        self.client.zotero_web_patch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
