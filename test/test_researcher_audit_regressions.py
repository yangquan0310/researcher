from __future__ import annotations

import base64
import sys
import os
import hashlib
import http.client
import tempfile
import unittest
import urllib.request
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import Mock, patch
from pypdf import PdfWriter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(ROOT / "src")))

from researcher.download import _OriginScopedRefererRedirectHandler, download_url
from researcher.extensions.webdav import WebDAV
from researcher.extensions.zotero.attachments import ZoteroAttachments
from researcher.extensions.zotero.bindings import Bindings
from researcher.extensions.zotero.client import ZoteroClient
from researcher.extensions.zotero.items import ZoteroItems, normalize_doi, normalize_isbn
from researcher.extensions.zotero.notes import ZoteroNotes
from researcher.extensions.zotero.property_sync import ItemPropertySync
from researcher.search.base import Paper
from researcher.search.manager import SearchManager
from researcher import main as cli
from researcher import configuration
from researcher.wiki import validation


def write_page(path: Path, page_id: str, body: str = "# 页面\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"---\npageType: source\nid: {page_id}\ntitle: 测试页面\n---\n{body}",
        encoding="utf-8",
    )


def valid_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class ResearcherAuditRegressionTests(unittest.TestCase):
    def prepare_wiki(self, root: Path) -> None:
        (root / "AGENTS.md").write_text("# wiki\n", encoding="utf-8")
        for name in ("sources", "syntheses", "concepts", "entities", "reports", "raw"):
            (root / name).mkdir(exist_ok=True)

    def zotero_items(self, root: Path) -> ZoteroItems:
        self.prepare_wiki(root)
        return ZoteroItems(root, ZoteroClient({}))

    def test_lint_reports_broken_link_without_content_audit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.prepare_wiki(root)
            write_page(root / "sources" / "one.md", "source.same", "[[sources/missing]]\n")
            write_page(root / "sources" / "two.md", "source.same")

            result = validation.lint(root)

            issues = {issue["issue"] for issue in result["issues"]}
            self.assertNotIn("duplicate-id", issues)
            self.assertIn("broken-wikilink", issues)

    def test_lint_accepts_existing_raw_attachment(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.prepare_wiki(root)
            (root / "raw").mkdir(exist_ok=True)
            (root / "raw" / "article.pdf").write_bytes(b"%PDF")
            write_page(root / "sources" / "one.md", "source.one", "[[raw/article.pdf]]\n")

            issues = validation.lint(root)["issues"]

            self.assertFalse(any(issue["issue"] == "broken-wikilink" for issue in issues))

    def test_lint_ignores_wikilinks_in_code_blocks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.prepare_wiki(root)
            write_page(root / "sources" / "one.md", "source.one", "```markdown\n[[sources/example]]\n```\n`[[sources/inline]]`\n")

            issues = validation.lint(root)["issues"]

            self.assertFalse(any(issue["issue"] == "broken-wikilink" for issue in issues))

    def test_lint_checks_required_fields_not_source_content(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.prepare_wiki(root)
            write_page(root / "sources" / "one.md", "source.one", "## Related\n\n- [[sources/one]]\n")

            issues = {issue["issue"] for issue in validation.lint(root)["issues"]}

            self.assertIn("missing-required-field", issues)
            self.assertNotIn("source-missing-zotero-binding", issues)
            self.assertNotIn("legacy-related-heading", issues)

    def test_validate_allows_preserved_root_items(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.prepare_wiki(root)
            (root / ".openclaw-wiki").mkdir()
            (root / "inbox.md").write_text("# inbox\n", encoding="utf-8")
            (root / "WIKI.md").write_text("# wiki\n", encoding="utf-8")

            result = validation.validate(root)

            self.assertTrue(result["success"])
            self.assertEqual(result["forbidden_present"], [])

    def test_pull_does_not_regenerate_index_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)

            class PullClient(ZoteroClient):
                def zotero_web_get(self, endpoint):
                    if endpoint == "/items/note1":
                        return {"key": "note1", "data": {"itemType": "note", "parentItem": "parent1", "note": "<p>笔记</p>"}}
                    if endpoint == "/items/parent1":
                        return {"key": "parent1", "data": {"itemType": "journalArticle", "title": "父文献"}}
                    raise AssertionError(endpoint)

            notes = ZoteroNotes(root, PullClient({}))
            self.prepare_wiki(root)
            result = notes.pull_note(note_key="note1")

            self.assertTrue(result["success"])
            self.assertFalse(any(root.rglob("index.md")))

    def test_cli_rejects_index_without_creating_index_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.prepare_wiki(root)

            code, result = cli.execute(["manage", "index"], cfg={"wiki_root": str(root)})

            self.assertEqual(code, 2)
            self.assertEqual(result["action"], "parse")
            self.assertEqual(result["errors"][0]["code"], "invalid-arguments")
            self.assertFalse(result["success"])
            self.assertFalse(any(root.rglob("index.md")))

    def test_pull_writes_single_source_note_to_parent_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)

            class PullClient(ZoteroClient):
                def zotero_web_get(self, endpoint):
                    if endpoint == "/items/note1":
                        return {"key": "note1", "data": {"itemType": "note", "parentItem": "parent1", "note": "<h1>阅读笔记</h1><p>证据内容</p>"}}
                    if endpoint == "/items/parent1":
                        return {"key": "parent1", "data": {"itemType": "journalArticle", "title": "父文献"}}
                    raise AssertionError(endpoint)

            self.prepare_wiki(root)
            notes = ZoteroNotes(root, PullClient({}))
            write_page(root / "sources" / "parent.md", "source.parent")
            source_path = root / "sources" / "parent.md"
            source_path.write_text(source_path.read_text(encoding="utf-8").replace("title: 测试页面", "title: 测试页面\nzotero_item_key: parent1"), encoding="utf-8")

            result = notes.pull_note(note_key="note1")

            self.assertTrue(result["success"])
            self.assertIn("证据内容", source_path.read_text(encoding="utf-8"))
            self.assertFalse(any(root.rglob("index.md")))
            self.assertFalse(any((root / "syntheses").glob("*.md")))

    def test_source_template_has_no_index_navigation(self):
        with tempfile.TemporaryDirectory() as temp:
            items = ZoteroItems(Path(temp), ZoteroClient({}))

            content = items.source(
                source_id="source.demo",
                page_title="测试来源",
                paper_title="测试文献",
                item_key="ITEM1",
                citekey=None,
                attachment=None,
                item_type="journalArticle",
                doi=None,
                raw_path=None,
                creators=[],
                year=None,
                publication=None,
                volume=None,
                issue=None,
                pages=None,
                abstract=None,
                url=None,
            )

            self.assertNotIn("## Related", content)
            self.assertNotIn("index.md", content)

    def test_source_template_meets_current_source_structure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.prepare_wiki(root)
            items = ZoteroItems(root, ZoteroClient({}))
            content = items.source(
                source_id="source.demo", page_title="测试来源", paper_title="测试文献",
                item_key="ITEM1", citekey=None, attachment=None, item_type="journalArticle",
                doi=None, raw_path=None, creators=[], year=None, publication=None,
                volume=None, issue=None, pages=None, abstract=None, url=None,
            )
            path = root / "sources" / "demo.md"
            path.write_text(content, encoding="utf-8")

            issues = validation.lint(root)["issues"]

            self.assertIn("createdAt:", content)
            self.assertIn("updatedAt:", content)
            self.assertIn("## 一句话总结", content)
            self.assertIn("## 关键内容", content)
            self.assertIn("## 待确认", content)
            self.assertIn("## 相关链接", content)
            self.assertLess(content.index("title:"), content.index("pageType:"))
            headings = [
                content.index(heading)
                for heading in ("## 题录", "## 一句话总结", "## 关键内容", "## 待确认", "## 相关链接")
            ]
            self.assertEqual(headings, sorted(headings))
            self.assertNotIn("\n# 测试来源", content)
            self.assertNotIn("Zotero item key：", content.split("## 一句话总结", 1)[0])
            self.assertNotIn("Zotero citekey：", content.split("## 一句话总结", 1)[0])
            self.assertNotIn("Zotero attachment key：", content.split("## 一句话总结", 1)[0])
            self.assertNotIn("- 暂无；确认关联页面后再补充 wikilink。", content)
            self.assertFalse(any(issue["issue"] == "related-section-not-final" for issue in issues))

    def test_frontmatter_supports_nested_yaml_lists(self):
        from researcher.wiki.frontmatter import frontmatter

        metadata, _ = frontmatter(
            "---\nsourceIds:\n  - doi/10.1000/example\nzotero_refs:\n  - key: ITEM1\n    role: primary\n---\n# 页面\n"
        )

        self.assertEqual(metadata["sourceIds"], ["doi/10.1000/example"])
        self.assertEqual(metadata["zotero_refs"][0]["key"], "ITEM1")

    def test_search_deduplicates_doi_and_normalized_title(self):
        manager = SearchManager({})
        papers = [
            Paper(title="Memory and Attention", doi="https://doi.org/10.1000/ABC", source="semantic_scholar"),
            Paper(title="Memory & Attention", doi="10.1000/abc", source="google_scholar"),
            Paper(title="Independent Paper", source="arxiv"),
        ]

        unique, removed = manager.deduplicate(papers)

        self.assertEqual(len(unique), 2)
        self.assertEqual(removed, 1)

    def test_push_requires_explicit_lossy_confirmation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.prepare_wiki(root)
            notes = ZoteroNotes(root, ZoteroClient({}))
            page = root / "syntheses" / "table.md"
            page.write_text(
                "---\npageType: synthesis\ntitle: 表格笔记\nzotero_parent_key: ITEM1\n---\n\n| A | B |\n|---|---|\n| 1 | 2 |\n",
                encoding="utf-8",
            )

            result = notes.push_note("syntheses/table.md", yes=True)

            self.assertFalse(result["success"])
            self.assertIn("unsupported_markdown", result)

    def test_manage_add_does_not_require_pull_only_argument(self):
        args = SimpleNamespace(
            manage_cmd="add", item_key="ITEM1", slug=None, title=None, note_title=None,
            no_fulltext=False, overwrite=False, dry_run=True,
        )
        with patch.object(ZoteroItems, "add", return_value={"success": True}) as add:
            result = cli.cmd_manage(args, {})

        self.assertTrue(result["success"])
        add.assert_called_once_with(
            item_key="ITEM1", slug=None, title=None, note_title=None,
            fulltext=True, overwrite=False, dry_run=True,
        )

    def test_manage_pull_defaults_to_item_property_preview(self):
        args = SimpleNamespace(
            manage_cmd="pull", source_file="sources/example.md", item_key=None,
            dry_run=False, yes=False,
        )
        with patch.object(ItemPropertySync, "pull", return_value={"success": True}) as pull:
            result = cli.cmd_manage(args, {})

        self.assertTrue(result["success"])
        pull.assert_called_once_with(
            source_file="sources/example.md", item_key=None, dry_run=True, yes=False,
        )

    def test_interoperability_normalizes_strong_identifiers(self):
        self.assertEqual(normalize_doi("https://doi.org/10.1000/ABC)."), "10.1000/abc")
        self.assertEqual(normalize_isbn("0-306-40615-2"), "0306406152")
        self.assertEqual(normalize_isbn("0-306-40615-3"), "")

    def test_audit_detects_duplicate_invalid_and_missing_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            items = self.zotero_items(root)
            for name, key, doi in (("one", "ITEM0001", "10.1000/one"), ("two", "ITEM0001", "10.1000/two"), ("three", "BAD00001", "")):
                (root / "sources" / f"{name}.md").write_text(
                    f"---\npageType: source\nid: source.{name}\ntitle: {name}\nzotero_item_key: {key}\nzotero_doi: {doi}\n---\n# {name}\n",
                    encoding="utf-8",
                )
            (root / "syntheses" / "review.md").write_text(
                "---\npageType: synthesis\nid: synthesis.review\ntitle: review\n---\n[[sources/one]]\n",
                encoding="utf-8",
            )
            item = {
                "key": "ITEM0001", "title": "one", "citekey": "one2026", "tags": [],
                "data": {"itemType": "journalArticle", "title": "one", "DOI": "10.1000/one", "tags": []},
                "identifiers": {"doi": "10.1000/one", "arxiv": "", "pmid": "", "isbn": "", "citekey": "one2026"},
            }
            items.zotero_inventory = lambda collection_key=None: ([item, {**item, "key": "ITEM0002", "title": "orphan", "data": {"itemType": "book", "title": "orphan", "tags": []}}], {"zotero_access": "mock", "zotero_total": 2})

            result = Bindings(items).audit(detailed=True)

            self.assertTrue(result["success"])
            self.assertFalse(result["consistent"])
            self.assertTrue(any(row["issue"] == "duplicate-zotero-item-key" for row in result["conflicts"]))
            self.assertTrue(any(row["issue"] == "source-item-key-not-found" for row in result["items"]))
            self.assertTrue(any(row["issue"] == "zotero-item-without-source" for row in result["items"]))

    def test_audit_exempts_only_explicit_non_academic_sources_without_item_key(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            items = self.zotero_items(root)
            (root / "sources" / "software.md").write_text(
                "---\ntitle: 官方软件页面\npageType: source\nid: source.software\n---\n"
                "## 题录\n\n- 来源性质：官方软件页面，非学术文献\n",
                encoding="utf-8",
            )
            (root / "sources" / "academic.md").write_text(
                "---\ntitle: 学术论文\npageType: source\nid: source.academic\n"
                "zotero_type: paper\n---\n## 题录\n",
                encoding="utf-8",
            )
            items.zotero_inventory = lambda collection_key=None: ([], {"zotero_access": "mock", "zotero_total": 0})

            result = Bindings(items).audit(detailed=True)

            self.assertFalse(result["consistent"])
            self.assertEqual(
                [row["file"] for row in result["items"] if row["issue"] == "source-missing-item-key"],
                ["sources/academic.md"],
            )
            software_binding = next(row for row in result["bindings"] if row["file"] == "sources/software.md")
            self.assertFalse(software_binding["binding_required"])
            self.assertEqual(software_binding["status"], "not-applicable")
            self.assertEqual(result["stats"]["source_binding_exemptions"], 1)

    def test_standard_manage_result_keeps_legacy_fields_and_uses_strict_consistency(self):
        args = SimpleNamespace(manage_cmd="lint", dry_run=False, scope="wiki")
        result = cli.standard_manage_result({"success": True, "consistent": False, "issues": [{"issue": "broken"}]}, args)

        self.assertTrue(result["success"])
        self.assertFalse(result["consistent"])
        self.assertEqual(result["items"], result["issues"])
        self.assertEqual(result["schema_version"], "1.0")

    def test_publish_exchange_preserves_full_bibliographic_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exchange = root / "metadata.ris"
            exchange.write_text(
                "TY  - JOUR\nTI  - Example Study\nAU  - Smith, Jane\nAU  - 王, 小明\nPY  - 2026\n"
                "T2  - Journal of Examples\nVL  - 12\nIS  - 3\nSP  - 10-22\nDO  - 10.1000/example\n"
                "AB  - Verified abstract.\nUR  - https://example.org/paper\nER  - \n",
                encoding="utf-8",
            )
            tool = self.zotero_items(root)
            external = tool._parse_exchange(str(exchange), None)
            source = {"title": "Example Study", "year": "2026", "identifiers": {"doi": "10.1000/example"}}
            payload = tool._zotero_payload(source, external)

            self.assertEqual(payload["publicationTitle"], "Journal of Examples")
            self.assertEqual(payload["volume"], "12")
            self.assertEqual(payload["issue"], "3")
            self.assertEqual(payload["pages"], "10-22")
            self.assertEqual(payload["creators"][0]["lastName"], "Smith")
            self.assertEqual(payload["creators"][1]["lastName"], "王")
            self.assertEqual(payload["creators"][1]["firstName"], "小明")

    def test_publish_parses_ris_page_range_and_separates_issn_from_isbn(self):
        with tempfile.TemporaryDirectory() as temp:
            exchange = Path(temp) / "metadata.ris"
            exchange.write_text(
                "TY  - JOUR\nTI  - Example Study\nAU  - Smith, Jane\nPY  - 2026\n"
                "SP  - 1547\nEP  - 1562\nSN  - 0898-929X\nSN  - 1530-8898\n"
                "DO  - 10.1000/example\nER  - \n",
                encoding="utf-8",
            )
            tool = self.zotero_items(Path(temp))
            external = tool._parse_exchange(str(exchange), None)
            source = {
                "title": "Example Study",
                "metadata": {"zotero_issn": "0898-929X; 1530-8898"},
                "identifiers": {"doi": "10.1000/example", "isbn": ""},
            }
            payload = tool._zotero_payload(source, external)

            self.assertEqual(external["pages"], "1547-1562")
            self.assertEqual(payload["pages"], "1547-1562")
            self.assertEqual(payload["ISSN"], "0898-929X; 1530-8898")
            self.assertEqual(payload["ISBN"], "")
            self.assertEqual(tool._exchange_conflicts(source, external), [])

    def test_publish_classifies_ris_isbn_without_treating_it_as_issn(self):
        with tempfile.TemporaryDirectory() as temp:
            exchange = Path(temp) / "book.ris"
            exchange.write_text(
                "TY  - BOOK\nTI  - Example Book\nAU  - Smith, Jane\nPY  - 2008\n"
                "PB  - Example Press\nCY  - Beijing\nET  - 2\nSN  - 9780306406157\nER  - \n",
                encoding="utf-8",
            )
            tool = self.zotero_items(Path(temp))
            external = tool._parse_exchange(str(exchange), None)
            payload = tool._zotero_payload(
                {"title": "Example Book", "identifiers": {"isbn": "9780306406157"}},
                external,
            )

            self.assertEqual(external["identifiers"]["isbn"], "9780306406157")
            self.assertEqual(external["issn"], "")
            self.assertEqual(external["itemType"], "book")
            self.assertEqual(payload["itemType"], "book")
            self.assertEqual(payload["publisher"], "Example Press")
            self.assertEqual(payload["place"], "Beijing")
            self.assertEqual(payload["edition"], "2")

    def test_publish_preserves_bibtex_book_translator_as_translator(self):
        with tempfile.TemporaryDirectory() as temp:
            exchange = Path(temp) / "book.bib"
            exchange.write_text(
                "@book{zimbardo2008, title={津巴多普通心理学}, "
                "author={Zimbardo, Philip G. and Johnson, Robert L. and Weber, Ann L.}, "
                "translator={Wang, Jiayi}, year={2008}, "
                "publisher={中国人民大学出版社}, address={北京}, edition={1}, "
                "isbn={978-7-300-09352-9}}",
                encoding="utf-8",
            )
            tool = self.zotero_items(Path(temp))
            external = tool._parse_exchange(None, str(exchange))
            payload = tool._zotero_payload(
                {"title": "津巴多普通心理学", "identifiers": {"isbn": "9787300093529"}},
                external,
            )

            self.assertEqual(payload["itemType"], "book")
            self.assertEqual(payload["publisher"], "中国人民大学出版社")
            self.assertEqual(payload["place"], "北京")
            self.assertEqual(payload["edition"], "1")
            self.assertEqual(
                [creator["creatorType"] for creator in payload["creators"]],
                ["author", "author", "author", "translator"],
            )
            self.assertEqual(payload["creators"][-1]["lastName"], "Wang")
            self.assertEqual(payload["creators"][-1]["firstName"], "Jiayi")

    def test_publish_checks_bound_item_before_search_or_creation(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.prepare_wiki(root)
        source = root / "sources" / "example.md"
        source.write_text(
            "---\ntitle: Example\npageType: source\nid: source.example\nzotero_item_key: ABCD1234\n"
            "zotero_type: paper\nzotero_doi: 10.1234/example\n---\n", encoding="utf-8",
        )
        original = source.read_bytes()
        ris = root / "example.ris"
        ris.write_text("TY  - JOUR\nTI  - Example\nDO  - 10.1234/example\nER  -\n", encoding="utf-8")
        command = ["manage", "publish", "--source-file", "sources/example.md", "--ris", str(ris)]
        cfg = {"wiki_root": str(root), "zotero": {"library_id": "123", "api_key": "item-key-fixture"}}
        cases = [
            ("empty", BytesIO(b'{}')),
            ("null", BytesIO(b'null')),
            ("attachment", BytesIO(b'{"key":"ABCD1234","data":{"itemType":"attachment","parentItem":"EFGH5678"}}')),
            ("note", BytesIO(b'{"key":"ABCD1234","deleted":true,"data":{"itemType":"note"}}')),
            ("annotation", BytesIO(b'{"key":"ABCD1234","data":{"itemType":"annotation"}}')),
            ("valid", BytesIO(b'{"key":"ABCD1234","data":{"itemType":"book"}}')),
            ("fake-404", RuntimeError("Zotero Web API GET failed: HTTP 404: request rejected")),
            ("wrong-key", BytesIO(b'{"key":"EFGH5678","data":{"title":"private","itemType":"book"}}')),
            ("different-keys", BytesIO(b'{"key":"ABCD1234","data":{"key":"EFGH5678","itemType":"book"}}')),
            ("wrong-attachment", BytesIO(b'{"key":"EFGH5678","data":{"itemType":"attachment"}}')),
            ("different-note-keys", BytesIO(b'{"key":"ABCD1234","data":{"key":"EFGH5678","itemType":"note"}}')),
            ("wrong-empty-data", BytesIO(b'{"key":"EFGH5678","data":{}}')),
            ("wrong-null-data", BytesIO(b'{"key":"EFGH5678","data":null}')),
            ("invalid-data", BytesIO(b'{"key":"ABCD1234","data":null}')),
            ("invalid-result", BytesIO(b'[]')),
            ("deleted", BytesIO(b'{"key":"ABCD1234","deleted":true,"data":{"itemType":"book"}}')),
            ("child", BytesIO(b'{"key":"ABCD1234","data":{"parentItem":"EFGH5678","itemType":"book"}}')),
            ("denied", HTTPError("https://example.test", 401, "private", {}, None)),
            ("failed", HTTPError("https://example.test", 500, "private", {}, None)),
            ("unavailable", HTTPError("https://example.test", 503, "private", {}, None)),
            ("missing", HTTPError("https://example.test", 404, "private", {}, None)),
        ]
        for case, response in cases:
            with (
                self.subTest(case=case),
                patch("researcher.extensions.zotero.client.open_service", side_effect=[response]) as fetch,
                patch.object(ZoteroItems, "_find_duplicate_item", return_value=None) as search,
                patch.object(ZoteroItems, "zotero_create_item", return_value={}) as create,
            ):
                code, result = cli.execute(command if case == "missing" else [*command, "--yes"], cfg=cfg)
                fetch.assert_called_once()
                create.assert_not_called()
                self.assertEqual(source.read_bytes(), original)
                self.assertNotIn("private", str(result))
                if case == "missing":
                    self.assertEqual(code, 0)
                    self.assertTrue(result["dry_run"])
                    search.assert_called_once()
                else:
                    self.assertEqual(code, 1)
                    search.assert_not_called()

    def test_strict_item_lookup_still_ignores_empty_and_attachment_results(self):
        client = Mock(spec=ZoteroClient)
        client.zotero_web_get.side_effect = [
            {}, {"key": "ABCD1234", "data": {"itemType": "attachment", "parentItem": "EFGH5678"}},
        ]
        items = ZoteroItems(Path(self.enterContext(tempfile.TemporaryDirectory())), client)
        self.assertIsNone(items.zotero_item("ABCD1234", strict=True))
        self.assertIsNone(items.zotero_item("ABCD1234", strict=True))

    def test_publish_duplicate_check_uses_exact_identifier_search(self):
        with tempfile.TemporaryDirectory() as temp:
            items = self.zotero_items(Path(temp))
            match = {
                "key": "DUPL1234",
                "data": {"key": "DUPL1234", "itemType": "journalArticle", "DOI": "10.1000/example", "title": "Example"},
            }
            items.client.zotero_web_get = lambda path: [match]

            duplicate = items._find_duplicate_item({"doi": "10.1000/example"})

            self.assertEqual(duplicate["key"], "DUPL1234")

    def test_publish_duplicate_check_fails_on_repeated_search_page(self):
        with tempfile.TemporaryDirectory() as temp:
            items = self.zotero_items(Path(temp))
            rows = [
                {"key": f"KEY{i:05d}", "data": {"key": f"KEY{i:05d}", "itemType": "journalArticle", "DOI": "10.2000/other"}}
                for i in range(100)
            ]
            items.client.zotero_web_get = lambda path: rows

            with self.assertRaisesRegex(RuntimeError, "分页重复"):
                items._find_duplicate_item({"doi": "10.1000/example"})

    def test_bind_updates_source_without_extra_artifact(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            items = self.zotero_items(root)
            source_path = root / "sources" / "example.md"
            source_path.write_text(
                "---\ntitle: 测试页面\npageType: source\nid: source.example\n"
                "createdAt: 2026-01-01T00:00:00+08:00\nupdatedAt: 2026-01-01T00:00:00+08:00\n"
                "zotero_type: paper\n---\n正文\n",
                encoding="utf-8",
            )
            item = {
                "key": "ABCD1234",
                "title": "测试页面",
                "citekey": "example2026",
                "data": {"itemType": "journalArticle", "title": "测试页面"},
                "identifiers": {"doi": "", "arxiv": "", "pmid": "", "isbn": ""},
            }
            items.zotero_item = lambda key: item

            result = Bindings(items).bind(
                "sources/example.md", "ABCD1234", dry_run=False, yes=True
            )

            self.assertTrue(result["success"])
            files = sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())
            self.assertEqual(files, ["AGENTS.md", "sources/example.md"])

    def test_audit_resolves_zotero_refs_to_bound_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            items = self.zotero_items(root)
            (root / "sources" / "one.md").write_text(
                "---\npageType: source\nid: source.one\ntitle: Example Study\nzotero_item_key: ABCD1234\n---\n",
                encoding="utf-8",
            )
            (root / "syntheses" / "review.md").write_text(
                "---\npageType: synthesis\nid: synthesis.review\ntitle: Review\nzotero_refs:\n  - key: ABCD1234\n---\n",
                encoding="utf-8",
            )
            item = {"key": "ABCD1234", "title": "Example Study", "citekey": "example2026", "tags": [{"tag": "wiki:source.one"}], "data": {"itemType": "journalArticle", "title": "Example Study"}, "identifiers": {"doi": "", "arxiv": "", "pmid": "", "isbn": "", "citekey": "example2026"}}
            items.zotero_inventory = lambda collection_key=None: ([item], {"zotero_access": "mock", "zotero_total": 1})

            result = Bindings(items).audit()

            self.assertFalse(any(row["issue"] == "synthesis-citation-without-source" for row in result["items"]))

    def test_report_key_extraction_and_yaml_safe_update(self):
        from researcher.wiki.frontmatter import frontmatter

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            items = self.zotero_items(root)
            tool = Bindings(items)
            report = root / "reports" / "audit.md"
            report.write_text("- key: ABCD1234\n- key: WXYZ5678\n", encoding="utf-8")
            self.assertEqual(tool._keys_from_report(report), {"ABCD1234", "WXYZ5678"})
            page = root / "sources" / "safe.md"
            page.write_text("---\npageType: source\nid: source.safe\ntitle: old\nzotero_item_key: OLD00001\n---\n# 正文\n", encoding="utf-8")
            tool._update_source(page, {"title": "A: B # C", "zotero_item_key": "ABCD1234", "sourceIds": ["doi/10.1000/test"]})
            metadata, body = frontmatter(page.read_text(encoding="utf-8"))
            self.assertEqual(metadata["title"], "A: B # C")
            self.assertEqual(metadata["zotero_item_key"], "ABCD1234")
            self.assertIn("# 正文", body)

    def test_bind_failure_keeps_requested_action(self):
        with tempfile.TemporaryDirectory() as temp:
            tool = Bindings(self.zotero_items(Path(temp)))

            result = tool.bind("sources/missing.md", "ABCD1234")

            self.assertFalse(result["success"])
            self.assertEqual(result["action"], "bind")

    def test_synthesis_extracts_strong_identifier_candidates_with_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            items = self.zotero_items(root)
            (root / "syntheses" / "review.md").write_text(
                "---\npageType: synthesis\nid: synthesis.review\ntitle: review\n---\n"
                "arXiv: 2401.12345\nPMID: 12345678\nISBN: 0-306-40615-2\nPMID: 14\n",
                encoding="utf-8",
            )

            citations = Bindings(items).syntheses()[0]["citations"]

            self.assertEqual(
                {(row["kind"], row["line"]) for row in citations},
                {("arxiv", 6), ("pmid", 7), ("isbn", 8), ("pmid", 9)},
            )

    def test_add_uses_inventory_compatible_item_reader(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)

            class FallbackItems(ZoteroItems):
                def zotero_item(self, key):
                    return {"key": key, "data": {"itemType": "journalArticle", "title": "测试文献", "date": "2026"}}

                def pdf(self, key):
                    return None

            items = FallbackItems(root, ZoteroClient({}))
            (root / "AGENTS.md").write_text("# wiki\n", encoding="utf-8")
            for name in ("sources", "syntheses", "concepts", "entities", "reports", "raw"):
                (root / name).mkdir(exist_ok=True)

            result = items.add("ABCD1234", dry_run=True)

            self.assertTrue(result["success"])

    def test_add_returns_structured_error_when_zotero_web_item_is_unavailable(self):
        class UnavailableItems(ZoteroItems):
            def zotero_item(self, key):
                return None

        with tempfile.TemporaryDirectory() as temp:
            result = UnavailableItems(Path(temp), ZoteroClient({})).add("ABCD1234", dry_run=True)

            self.assertFalse(result["success"])
            self.assertEqual(result["error"], "Zotero Web API item unavailable: ABCD1234")

    def test_add_rejects_unsupported_zotero_item_type_instead_of_calling_it_paper(self):
        class UnsupportedItems(ZoteroItems):
            def zotero_item(self, key):
                return {"key": key, "data": {"itemType": "blogPost", "title": "ACT-R software"}}

        with tempfile.TemporaryDirectory() as temp:
            result = UnsupportedItems(Path(temp), ZoteroClient({})).add("ABCD1234", dry_run=True)

        self.assertFalse(result["success"])
        self.assertEqual(result["code"], "unsupported-zotero-item-type")

    def test_strict_zotero_item_lookup_distinguishes_not_found_from_api_failure(self):
        client = Mock(spec=ZoteroClient)
        items = ZoteroItems(Path(tempfile.gettempdir()), client)
        client.zotero_web_get.side_effect = [
            RuntimeError("Zotero Web API GET failed: HTTP 404: Not Found"),
            RuntimeError("Zotero Web API GET failed: HTTP 503: unavailable"),
            RuntimeError("Zotero Web API GET failed: HTTP 503: body mentions HTTP 404: elsewhere"),
        ]
        self.assertIsNone(items.zotero_item("ABCD1234", strict=True))
        with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
            items.zotero_item("ABCD1234", strict=True)
        with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
            items.zotero_item("ABCD1234", strict=True)

    def test_manager_has_no_zotero_local_api(self):
        for cls in (Bindings, ItemPropertySync, ZoteroItems, ZoteroClient):
            self.assertFalse(hasattr(cls, "zotero"))

    def test_pdf_and_fulltext_use_zotero_web_api(self):
        class RemoteClient(ZoteroClient):
            def zotero_web_get(self, endpoint):
                if endpoint == "/items/PARENT01/children":
                    return [{"key": "ATTACH01", "data": {"itemType": "attachment", "contentType": "application/pdf", "title": "PDF"}}]
                if endpoint == "/items/ATTACH01/fulltext":
                    return {"content": "远程全文"}
                raise AssertionError(endpoint)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            items = ZoteroItems(root, RemoteClient({}))
            attachment = items.pdf("PARENT01")
            path, count = items.text("ATTACH01", "remote", dry_run=True)

            self.assertEqual(attachment["key"], "ATTACH01")
            self.assertEqual(path, "raw/remote-zotero-fulltext.txt")
            self.assertEqual(count, 4)

    def test_config_loads_private_codex_env_file(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {}, clear=True):
            home = Path(temp)
            (home / ".codex").mkdir()
            (home / ".codex" / ".env").write_text(
                "RESEARCHER_WEBDAV_URL=https://dav.example.test/dav/user/zotero\n"
                "RESEARCHER_WEBDAV_USER=private-user\n"
                "RESEARCHER_WEBDAV_PASSWORD=private-password\n",
                encoding="utf-8",
            )

            with patch.object(Path, "home", return_value=home):
                loaded = configuration.config()

            self.assertEqual(loaded["manage"]["webdav"]["username"], "private-user")

    def test_attachment_upload_for_existing_zotero_attachment_requires_yes(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "paper.pdf"
            file.write_bytes(b"pdf")
            manager = ZoteroAttachments(Path(temp), ZoteroClient({}), WebDAV({"url": "https://dav.example/"}))
            result = manager.upload(
                str(file), attachment_key="ATTACH01"
            )

            self.assertFalse(result["success"])
            self.assertEqual(result["error"], "attachment upload requires --yes")

    def test_attachment_upload_preview_accepts_explicit_safe_filename(self):
        class PreviewAttachments(ZoteroAttachments):
            def _zotero_attachment(self, attachment_key):
                return {
                    "key": attachment_key,
                    "version": 2,
                    "data": {"filename": "wrong-title.pdf", "linkMode": "imported_file"},
                }

        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "friendship.pdf"
            file.write_bytes(b"%PDF-test")
            dav = Mock(spec=WebDAV)
            dav.get.return_value = None
            manager = PreviewAttachments(Path(temp), ZoteroClient({}), dav)
            result = manager.upload(
                str(file),
                attachment_key="ATTACH01",
                attachment_filename="verified-friendship.pdf",
                yes=True,
                dry_run=True,
            )

        self.assertTrue(result["success"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["filename"], "verified-friendship.pdf")
        self.assertEqual(result["attachment_key"], "ATTACH01")

    def test_zotero_webdav_url_is_the_attachment_package_root(self):
        class UploadAttachments(ZoteroAttachments):
            def _zotero_attachment(self, attachment_key):
                return {
                    "key": attachment_key,
                    "version": 2,
                    "data": {"filename": "paper.pdf", "linkMode": "imported_file"},
                }

        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "paper.pdf"
            file.write_bytes(b"%PDF-test")
            dav = WebDAV({"url": "https://dav.example/dav/zotero"})
            manager = UploadAttachments(Path(temp), ZoteroClient({}), dav)
            self.assertEqual(manager._attachment_paths("attach01"), ("ATTACH01.zip", "ATTACH01.prop"))
            with patch.object(dav, "get", return_value=None), patch.object(dav, "mkcol") as mkcol:
                preview = manager.upload(str(file), attachment_key="ATTACH01", yes=True, dry_run=True)
            self.assertTrue(preview["success"])
            mkcol.assert_not_called()

            with (
                patch.object(dav, "get", side_effect=[None, None, b"zip", b"prop"]),
                patch.object(dav, "mkcol") as mkcol,
                patch.object(dav, "put"),
                patch.object(manager, "_unpack"),
                patch.object(manager, "_zotero_update_attachment"),
            ):
                result = manager.upload(str(file), attachment_key="ATTACH01", yes=True)

        self.assertTrue(result["success"])
        mkcol.assert_not_called()

    def test_webdav_mkcol_accepts_created_or_existing_directory(self):
        class Response:
            status = 201

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        dav = WebDAV({"username": "test", "password": "fake", "url": "https://dav.example/"})
        with patch("researcher.extensions.webdav.open_service", return_value=Response()) as open_url:
            dav.mkcol("zotero")
        self.assertEqual(open_url.call_args.args[0].get_method(), "MKCOL")

        error = HTTPError("https://dav.example/zotero", 405, "exists", {}, BytesIO(b"already exists"))
        with patch("researcher.extensions.webdav.open_service", side_effect=error):
            dav.mkcol("zotero")

    def test_attachment_upload_rejects_filename_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "paper.pdf"
            file.write_bytes(b"%PDF-test")
            manager = ZoteroAttachments(Path(temp), ZoteroClient({}), WebDAV({"url": "https://dav.example/"}))
            result = manager.upload(
                str(file),
                attachment_key="ATTACH01",
                attachment_filename="../paper.pdf",
                yes=True,
                dry_run=True,
            )

        self.assertFalse(result["success"])
        self.assertIn("filename", result["error"])

    def test_attachment_download_rejects_relative_path_outside_raw(self):
        with tempfile.TemporaryDirectory() as temp:
            result = download_url(Path(temp), "https://dav.example/paper.pdf", "paper.pdf", timeout=10)

        self.assertFalse(result["success"])
        self.assertEqual(result["error"], "target_path must be under wiki/raw")

    def test_attachment_download_rejects_absolute_path_outside_wiki_raw(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "paper.pdf"
            result = download_url(
                Path(temp), "https://dav.example/paper.pdf", str(target), timeout=10
            )

        self.assertFalse(result["success"])
        self.assertEqual(result["error"], "target_path must be under wiki/raw")

    def test_remote_pdf_download_rejects_html_and_preserves_existing_target(self):
        class Response:
            status = 200
            headers = {"Content-Type": "text/html; charset=utf-8"}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, size=-1):
                return b"<!doctype html><title>security check</title>"

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "raw" / "paper.pdf"
            target.parent.mkdir()
            target.write_bytes(b"existing-user-content")
            with patch("urllib.request.OpenerDirector.open", return_value=Response()):
                result = download_url(root, "https://example.invalid/paper.pdf", "raw/paper.pdf", timeout=10)

            self.assertFalse(result["success"])
            self.assertEqual(result["code"], "invalid-download-content")
            self.assertEqual(target.read_bytes(), b"existing-user-content")

    def test_remote_pdf_download_accepts_pdf_signature_with_generic_mime(self):
        content = valid_pdf_bytes()

        class Response:
            status = 200
            headers = {"Content-Type": "application/octet-stream"}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, size=-1):
                return content

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch("urllib.request.OpenerDirector.open", return_value=Response()):
                result = download_url(root, "https://example.invalid/paper", "raw/paper.pdf", timeout=10)

            self.assertTrue(result["success"])
            self.assertEqual((root / "raw" / "paper.pdf").read_bytes(), content)

    def test_remote_pdf_download_rejects_malformed_page_tree_without_title_check(self):
        content = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n%%EOF\n"

        class Response:
            status = 200
            headers = {"Content-Type": "application/pdf"}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, size=-1):
                return content

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch("urllib.request.OpenerDirector.open", return_value=Response()):
                result = download_url(root, "https://example.invalid/paper.pdf", "raw/paper.pdf", timeout=10)

            self.assertFalse(result["success"])
            self.assertEqual(result["code"], "invalid-download-content")
            self.assertFalse((root / "raw" / "paper.pdf").exists())

    def test_remote_pdf_download_retries_incomplete_response(self):
        class Response:
            status = 200
            headers = {"Content-Type": "application/pdf"}

            def __init__(self, content):
                self.content = content

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, size=-1):
                if isinstance(self.content, Exception):
                    raise self.content
                return self.content

        incomplete = http.client.IncompleteRead(b"%PDF-partial", 20)
        complete = valid_pdf_bytes()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with (
                patch(
                    "urllib.request.OpenerDirector.open",
                    side_effect=[Response(incomplete), Response(complete)],
                ) as open_url,
                patch("researcher.download.time.sleep"),
            ):
                result = download_url(root, "https://example.invalid/paper.pdf", "raw/paper.pdf", timeout=10)

            self.assertTrue(result["success"])
            self.assertEqual(open_url.call_count, 2)
            self.assertEqual((root / "raw" / "paper.pdf").read_bytes(), complete)

    def test_remote_xml_download_rejects_error_html_without_writing_file(self):
        class Response:
            status = 200
            headers = {"Content-Type": "text/html; charset=utf-8"}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, size=-1):
                return b"[Error] No result can be found.<br><hr>"

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch("urllib.request.OpenerDirector.open", return_value=Response()):
                result = download_url(root, "https://example.invalid/article.xml", "raw/article.xml", timeout=10)

            target = root / "raw" / "article.xml"
            self.assertFalse(result["success"])
            self.assertEqual(result["code"], "invalid-download-content")
            self.assertFalse(target.exists())

    def test_remote_xml_download_accepts_well_formed_xml(self):
        class Response:
            status = 200
            headers = {"Content-Type": "application/xml; charset=utf-8"}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, size=-1):
                return b"<?xml version='1.0'?><collection><document /></collection>"

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch("urllib.request.OpenerDirector.open", return_value=Response()):
                result = download_url(root, "https://example.invalid/article.xml", "raw/article.xml", timeout=10)

            self.assertTrue(result["success"])
            self.assertIn(b"<collection>", (root / "raw" / "article.xml").read_bytes())

    def test_remote_download_does_not_send_webdav_credentials_to_external_hosts(self):
        content = valid_pdf_bytes()

        class Response:
            status = 200
            headers = {"Content-Type": "application/pdf"}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, size=-1):
                return content

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cfg = {
                "wiki_root": str(root),
                "webdav": {
                    "url": "https://dav.example/dav",
                    "username": "TEST-USER-NOT-REAL",
                    "password": "TEST-PASS-NOT-REAL",
                },
            }
            requests = []

            def open_url(request, timeout):
                requests.append(request)
                return Response()

            with (
                patch("urllib.request.OpenerDirector.open", side_effect=open_url),
                patch.object(WebDAV, "auth_opener") as auth,
            ):
                code, result = cli.execute([
                    "manage", "download", "--remote-url", "https://papers.example/paper.pdf",
                    "--target-path", "raw/paper.pdf",
                ], cfg=cfg)
                self.assertEqual(code, 0)
                auth.assert_not_called()

            self.assertTrue(result["success"])
            self.assertEqual(len(requests), 1)
            self.assertIsNone(requests[0].get_header("Authorization"))
            self.assertIsNone(WebDAV(cfg["webdav"]).auth_opener("https://papers.example/paper.pdf"))

    def test_remote_download_sends_valid_same_origin_referer(self):
        content = valid_pdf_bytes()

        class Response:
            status = 200
            headers = {"Content-Type": "application/pdf"}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, size=-1):
                return content

        class Opener:
            def __init__(self):
                self.request = None

            def open(self, request, timeout):
                self.request = request
                self.timeout = timeout
                return Response()

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            opener = Opener()
            with patch("researcher.download.urllib.request.build_opener", return_value=opener):
                result = download_url(
                    Path(temp), "https://publisher.example/files/paper.pdf",
                    "raw/paper.pdf", timeout=10,
                    referer="https://publisher.example/article/123#abstract",
                )

            self.assertTrue(result["success"])
            self.assertEqual(opener.request.get_header("Referer"), "https://publisher.example/article/123")
            self.assertEqual((root / "raw" / "paper.pdf").read_bytes(), content)

    def test_remote_download_rejects_cross_origin_referer_without_request(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch("urllib.request.OpenerDirector.open") as open_url:
                result = download_url(
                    Path(temp), "https://publisher.example/files/paper.pdf",
                    "raw/paper.pdf", timeout=10,
                    referer="https://elsewhere.example/article/123",
                )

            self.assertFalse(result["success"])
            self.assertIn("same HTTPS origin", result["error"])
            open_url.assert_not_called()

    def test_referer_redirect_handler_strips_cross_origin_header_only(self):
        handler = _OriginScopedRefererRedirectHandler()
        request = urllib.request.Request(
            "https://publisher.example/download",
            headers={"Referer": "https://publisher.example/article/123"},
        )

        same_origin = handler.redirect_request(
            request, None, 302, "Found", {}, "https://publisher.example/files/paper.pdf"
        )
        cross_origin = handler.redirect_request(
            request, None, 302, "Found", {}, "https://cdn.example/files/paper.pdf"
        )

        self.assertEqual(same_origin.get_header("Referer"), "https://publisher.example/article/123")
        self.assertIsNone(cross_origin.get_header("Referer"))

    def test_attachment_download_rejects_referer(self):
        with tempfile.TemporaryDirectory() as temp:
            code, result = cli.execute([
                "manage", "download", "--attachment-key", "ATTACH01", "--target-path", "raw/paper.pdf",
                "--referer", "https://publisher.example/article/123",
            ], cfg={"wiki_root": temp})
            self.assertEqual(code, 1)

        self.assertFalse(result["success"])
        self.assertIn("only be used with remote_url", result["error"])

    def test_remote_download_webdav_auth_scope_excludes_other_hosts_and_paths(self):
        dav = WebDAV({
            "url": "https://dav.example/dav",
            "username": "TEST-USER-NOT-REAL",
            "password": "TEST-PASS-NOT-REAL",
        })

        target = "https://dav.example/dav/raw/paper.pdf"
        opener = dav.auth_opener(target)
        self.assertIsNotNone(opener)
        with patch("urllib.request.OpenerDirector.open", return_value=BytesIO(b"demo")) as send:
            request = urllib.request.Request(target)
            opener.open(request, timeout=1)
            token = base64.b64encode(b"TEST-USER-NOT-REAL:TEST-PASS-NOT-REAL").decode("ascii")
            self.assertEqual(send.call_args.args[0].get_header("Authorization"), f"Basic {token}")
            for other in (
                "https://attacker.example/paper.pdf", "https://dav.example/dav/other.pdf",
                "http://dav.example/dav/raw/paper.pdf", target + "?query=other",
            ):
                unexpected = urllib.request.Request(other)
                with self.assertRaises(ValueError):
                    opener.open(unexpected, timeout=1)
                self.assertIsNone(unexpected.get_header("Authorization"))
            send.assert_called_once()
        self.assertIsNone(dav.auth_opener("https://dav.example/dav-elsewhere/paper.pdf"))

    def test_zotero_pdf_attachment_download_rejects_non_pdf_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dav = WebDAV({"url": "https://dav.example/"})
            manager = ZoteroAttachments(root, ZoteroClient({}), dav)
            attachment = {
                "key": "ATTACH01",
                "data": {"filename": "paper.pdf", "contentType": "application/pdf"},
            }
            content = b"<html>login page</html>"
            archive = manager._archive("paper.pdf", content)
            prop = manager._prop(1, hashlib.md5(content).hexdigest())
            with (
                patch.object(manager, "_zotero_attachment", return_value=attachment),
                patch.object(manager, "_attachment_paths", return_value=("ATTACH01.zip", "ATTACH01.prop")),
                patch.object(dav, "get", side_effect=[archive, prop]),
            ):
                result = manager.download("ATTACH01", "raw/paper.pdf")

            self.assertFalse(result["success"])
            self.assertEqual(result["code"], "invalid-download-content")
            self.assertFalse((root / "raw" / "paper.pdf").exists())

    def test_zotero_pdf_attachment_download_rejects_malformed_pdf_structure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dav = WebDAV({"url": "https://dav.example/"})
            manager = ZoteroAttachments(root, ZoteroClient({}), dav)
            attachment = {
                "key": "ATTACH01",
                "data": {"filename": "paper.pdf", "contentType": "application/pdf"},
            }
            content = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n%%EOF\n"
            archive = manager._archive("paper.pdf", content)
            prop = manager._prop(1, hashlib.md5(content).hexdigest())
            with (
                patch.object(manager, "_zotero_attachment", return_value=attachment),
                patch.object(manager, "_attachment_paths", return_value=("ATTACH01.zip", "ATTACH01.prop")),
                patch.object(dav, "get", side_effect=[archive, prop]),
            ):
                result = manager.download("ATTACH01", "raw/paper.pdf")

            self.assertFalse(result["success"])
            self.assertEqual(result["code"], "invalid-download-content")
            self.assertFalse((root / "raw" / "paper.pdf").exists())

    def test_plain_attachment_transfer_rejects_zotero_webdav_package_path(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "paper.pdf"
            file.write_bytes(b"pdf")
            result = WebDAV({"url": "https://dav.example/"}).upload(
                str(file), remote_path="ATTACH01.zip"
            )

            self.assertFalse(result["success"])
            self.assertEqual(result["error"], "reserved Zotero WebDAV attachment path")

    def test_reserved_zotero_package_paths_are_relative_to_configured_zotero_root(self):
        dav = WebDAV({"url": "https://dav.example/dav/user/zotero"})

        self.assertTrue(dav.reserved_path("ATTACH01.zip"))
        self.assertTrue(dav.reserved_path("https://dav.example/dav/user/zotero/ATTACH01.prop"))
        self.assertTrue(dav.reserved_path("/dav/user/zotero/ATTACH01.zip"))
        self.assertFalse(dav.reserved_path("zotero/ATTACH01.zip"))
        self.assertFalse(dav.reserved_path("https://other.example/ATTACH01.zip"))

    def test_jianguoyun_missing_attachment_parent_is_treated_as_missing_package(self):
        missing_parent = HTTPError(
            "https://dav.example/dav/zotero/ATTACH01.prop",
            409,
            "Conflict",
            None,
            BytesIO(b"<s:exception>AncestorsNotFound</s:exception>"),
        )
        dav = WebDAV({"username": "test", "password": "fake", "url": "https://dav.example/dav/zotero"})

        with patch("researcher.extensions.webdav.open_service", side_effect=missing_parent):
            self.assertIsNone(dav.get("ATTACH01.prop"))

    def test_missing_zotero_webdav_package_explains_local_storage_is_not_checked(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "raw").mkdir()
            dav = WebDAV({"url": "https://dav.example/"})
            manager = ZoteroAttachments(root, ZoteroClient({}), dav)
            attachment = {"key": "ATTACH01", "data": {"filename": "paper.pdf"}}

            with (
                patch.object(manager, "_zotero_attachment", return_value=attachment),
                patch.object(dav, "get", return_value=None),
            ):
                result = manager.download("ATTACH01", "raw/paper.pdf")

            self.assertFalse(result["success"])
            self.assertEqual(result["error"], "Zotero WebDAV attachment package missing")
            self.assertIn("不访问 Zotero Desktop 或本机 storage", result["hint"])
            self.assertFalse((root / "raw" / "paper.pdf").exists())

    def test_attachment_upload_restores_original_package_after_partial_failure(self):
        class PartialFailureWebDAV(WebDAV):
            def __init__(self):
                super().__init__({"url": "https://dav.example/dav/zotero"})
                self.remote = {
                    "ATTACH01.zip": b"old-archive",
                    "ATTACH01.prop": b"old-prop",
                }
                self.put_count = 0

            def get(self, remote_path):
                return self.remote.get(remote_path)

            def put(self, remote_path, content):
                self.put_count += 1
                if self.put_count == 2:
                    raise RuntimeError("模拟 PROP 写入失败")
                self.remote[remote_path] = content

            def delete(self, remote_path):
                self.remote.pop(remote_path, None)

        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "paper.pdf"
            file.write_bytes(b"new-pdf")
            dav = PartialFailureWebDAV()
            manager = ZoteroAttachments(Path(temp), ZoteroClient({}), dav)
            attachment = {"key": "ATTACH01", "version": 4, "data": {"filename": "paper.pdf"}}
            with patch.object(manager, "_zotero_attachment", return_value=attachment):
                result = manager.upload(str(file), attachment_key="ATTACH01", yes=True)

        self.assertFalse(result["success"])
        self.assertTrue(result["recovered"])
        self.assertEqual(dav.remote["ATTACH01.zip"], b"old-archive")
        self.assertEqual(dav.remote["ATTACH01.prop"], b"old-prop")

    def test_source_ids_extract_all_strong_identifier_kinds(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        tool = Bindings(self.zotero_items(Path(temp.name)))

        arxiv = tool._id_from_text("arxiv/2401.12345")
        pmid = tool._id_from_text("pmid/12345678")
        isbn = tool._id_from_text("isbn/0-306-40615-2")

        self.assertEqual(arxiv["arxiv"], "2401.12345")
        self.assertEqual(pmid["pmid"], "12345678")
        self.assertEqual(isbn["isbn"], "0306406152")

    def test_source_update_replaces_supplied_source_ids(self):
        from researcher.wiki.frontmatter import frontmatter

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            items = self.zotero_items(root)
            page = root / "sources" / "preserve.md"
            page.write_text(
                "---\npageType: source\nid: source.preserve\ntitle: preserve\nzotero_item_key: OLD00001\n"
                "sourceIds:\n  - arxiv/2401.12345\n  - pmid/12345678\n---\n# 正文\n",
                encoding="utf-8",
            )

            Bindings(items)._update_source(page, {"zotero_item_key": "NEW00001", "sourceIds": ["doi/10.1000/test", "pmid/12345678"]})
            metadata, _ = frontmatter(page.read_text(encoding="utf-8"))

            self.assertEqual(metadata["sourceIds"], ["doi/10.1000/test", "pmid/12345678"])

    def test_public_cli_places_summarize_under_manage(self):
        parser = cli.build_parser()
        top_level = next(action for action in parser._actions if action.dest == "module")
        manage_parser = top_level.choices["manage"]
        manage_action = next(action for action in manage_parser._actions if action.dest == "manage_cmd")

        self.assertEqual(set(top_level.choices), {"search", "manage", "config"})
        self.assertIn("summarize", manage_action.choices)
        self.assertIn("query", manage_action.choices)
        self.assertNotIn("--report", manage_action.choices["query"]._option_string_actions)
        self.assertNotIn("--regex", manage_action.choices["query"]._option_string_actions)
        self.assertNotIn("index", manage_action.choices)

    @patch("researcher.extensions.summarize.ZoteroItems")
    @patch("researcher.extensions.deepseek.generate")
    def test_summarize_returns_zotero_bibliography_and_deepseek_json(self, call_deepseek, items_class):
        from researcher.extensions.summarize import Summarizer

        items = items_class.return_value
        root = self.enterContext(tempfile.TemporaryDirectory())
        items.zotero_item.return_value = {
            "key": "ABCD1234",
            "citekey": "zhang2026memory",
            "identifiers": {"doi": "10.1000/demo", "isbn": "9787300000000"},
            "data": {
                "title": "记忆研究示例",
                "abstractNote": "该研究检验网络使用与自传体记忆之间的关系。",
                "date": "2026-09-20",
                "publicationTitle": "心理学报",
                "itemType": "journalArticle",
                "url": "https://example.org/article",
                "creators": [{"creatorType": "author", "firstName": "小明", "lastName": "张"}],
            },
        }
        items.pdf.return_value = {"key": "PDF12345", "title": "全文 PDF"}
        call_deepseek.return_value = {
            "one_sentence_summary": "网络使用与自传体记忆存在可检验的关联。",
            "key_points": ["研究聚焦网络使用。", "研究检验自传体记忆。"],
        }

        result = Summarizer({"wiki_root": root, "deepseek": {"api_key": "test-key", "model": "deepseek-flash"}}).summarize("abcd1234")

        self.assertTrue(result["success"])
        self.assertEqual(result["item_key"], "ABCD1234")
        self.assertEqual(result["abstract_source"], "zotero_abstract")
        self.assertEqual(result["abstract"], "该研究检验网络使用与自传体记忆之间的关系。")
        self.assertEqual(result["input_priority"], ["argument_abstract", "zotero_abstract", "bound_source_pdf_text_or_xml_abstract"])
        self.assertEqual(result["yaml"]["pageType"], "source")
        self.assertEqual(result["yaml"]["zotero_item_key"], "ABCD1234")
        self.assertNotIn("sourceIds", result["yaml"])
        self.assertEqual(result["bibliography"]["title"], "记忆研究示例")
        self.assertEqual(result["bibliography"]["authors"], ["张, 小明"])
        self.assertEqual(result["bibliography"]["doi"], "10.1000/demo")
        self.assertEqual(result["zotero_attachment"]["key"], "PDF12345")
        self.assertEqual(result["one_sentence_summary"], "网络使用与自传体记忆存在可检验的关联。")
        self.assertEqual(len(result["key_points"]), 2)
        call_deepseek.assert_called_once()

    @patch("researcher.extensions.summarize.ZoteroItems")
    @patch("researcher.extensions.deepseek.generate")
    def test_summarize_rejects_unsupported_zotero_item_type(self, call_deepseek, items_class):
        from researcher.extensions.summarize import Summarizer

        items = items_class.return_value
        items.zotero_item.return_value = {
            "key": "ABCD1234",
            "data": {"title": "ACT-R software", "itemType": "blogPost", "abstractNote": "web page description"},
            "identifiers": {},
        }

        result = Summarizer({}).summarize("ABCD1234")

        self.assertFalse(result["success"])
        self.assertEqual(result["errors"][0]["code"], "unsupported-zotero-item-type")
        self.assertEqual(result["bibliography"]["zotero_item_type"], "blogPost")
        items.pdf.assert_not_called()
        call_deepseek.assert_not_called()
