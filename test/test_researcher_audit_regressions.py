from __future__ import annotations

import sys
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(ROOT / "src")))

from scripts.manage.manager import WikiSourceManager
from scripts.manage.interoperability import InteroperabilityManager, normalize_doi, normalize_isbn
from scripts.manage.attachments import AttachmentManager
from scripts.search.base import Paper
from scripts.search.manager import SearchManager
from scripts import main as cli
from scripts import utils


def write_page(path: Path, page_id: str, body: str = "# 页面\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"---\npageType: source\nid: {page_id}\ntitle: 测试页面\n---\n{body}",
        encoding="utf-8",
    )


class ResearcherAuditRegressionTests(unittest.TestCase):
    def manager(self, root: Path) -> WikiSourceManager:
        (root / "AGENTS.md").write_text("# wiki\n", encoding="utf-8")
        for name in ("sources", "syntheses", "concepts", "entities", "reports", "raw"):
            (root / name).mkdir(exist_ok=True)
        return WikiSourceManager({"wiki_root": str(root)})

    def test_lint_reports_broken_link_without_content_audit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = self.manager(root)
            write_page(root / "sources" / "one.md", "source.same", "[[sources/missing]]\n")
            write_page(root / "sources" / "two.md", "source.same")

            result = manager.lint()

            issues = {issue["issue"] for issue in result["issues"]}
            self.assertNotIn("duplicate-id", issues)
            self.assertIn("broken-wikilink", issues)

    def test_lint_accepts_existing_raw_attachment(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = self.manager(root)
            (root / "raw").mkdir(exist_ok=True)
            (root / "raw" / "article.pdf").write_bytes(b"%PDF")
            write_page(root / "sources" / "one.md", "source.one", "[[raw/article.pdf]]\n")

            issues = manager.lint()["issues"]

            self.assertFalse(any(issue["issue"] == "broken-wikilink" for issue in issues))

    def test_lint_ignores_wikilinks_in_code_blocks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = self.manager(root)
            write_page(root / "sources" / "one.md", "source.one", "```markdown\n[[sources/example]]\n```\n`[[sources/inline]]`\n")

            issues = manager.lint()["issues"]

            self.assertFalse(any(issue["issue"] == "broken-wikilink" for issue in issues))

    def test_lint_checks_required_fields_not_source_content(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = self.manager(root)
            write_page(root / "sources" / "one.md", "source.one", "## Related\n\n- [[sources/one]]\n")

            issues = {issue["issue"] for issue in manager.lint()["issues"]}

            self.assertIn("missing-required-field", issues)
            self.assertNotIn("source-missing-zotero-binding", issues)
            self.assertNotIn("legacy-related-heading", issues)

    def test_validate_allows_preserved_root_items(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = self.manager(root)
            (root / ".openclaw-wiki").mkdir()
            (root / "inbox.md").write_text("# inbox\n", encoding="utf-8")
            (root / "WIKI.md").write_text("# wiki\n", encoding="utf-8")

            result = manager.validate()

            self.assertTrue(result["success"])
            self.assertEqual(result["forbidden_present"], [])

    def test_pull_does_not_regenerate_index_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)

            class PullManager(WikiSourceManager):
                def zotero_web_get(self, endpoint):
                    if endpoint == "/items/note1":
                        return {"key": "note1", "data": {"itemType": "note", "parentItem": "parent1", "note": "<p>笔记</p>"}}
                    if endpoint == "/items/parent1":
                        return {"key": "parent1", "data": {"itemType": "journalArticle", "title": "父文献"}}
                    raise AssertionError(endpoint)

                def index(self):
                    raise AssertionError("pull must not call index")

            manager = PullManager({"wiki_root": str(root)})
            (root / "AGENTS.md").write_text("# wiki\n", encoding="utf-8")
            for name in ("sources", "syntheses", "concepts", "entities", "reports", "raw"):
                (root / name).mkdir(exist_ok=True)

            result = manager.pull_note(note_key="note1")

            self.assertTrue(result["success"])
            self.assertFalse(any(root.rglob("index.md")))

    def test_index_method_does_not_create_index_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = self.manager(root)

            result = manager.index()

            self.assertFalse(result["success"])
            self.assertFalse(any(root.rglob("index.md")))

    def test_pull_writes_single_source_note_to_parent_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)

            class PullManager(WikiSourceManager):
                def zotero_web_get(self, endpoint):
                    if endpoint == "/items/note1":
                        return {"key": "note1", "data": {"itemType": "note", "parentItem": "parent1", "note": "<h1>阅读笔记</h1><p>证据内容</p>"}}
                    if endpoint == "/items/parent1":
                        return {"key": "parent1", "data": {"itemType": "journalArticle", "title": "父文献"}}
                    raise AssertionError(endpoint)

            manager = self.manager(root)
            manager.__class__ = PullManager
            write_page(root / "sources" / "parent.md", "source.parent")
            source_path = root / "sources" / "parent.md"
            source_path.write_text(source_path.read_text(encoding="utf-8").replace("title: 测试页面", "title: 测试页面\nzotero_item_key: parent1"), encoding="utf-8")

            result = manager.pull_note(note_key="note1")

            self.assertTrue(result["success"])
            self.assertIn("证据内容", source_path.read_text(encoding="utf-8"))
            self.assertFalse(any((root / "syntheses").glob("*.md")))

    def test_source_template_has_no_index_navigation(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = self.manager(Path(temp))

            content = manager.source(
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
            manager = self.manager(root)
            content = manager.source(
                source_id="source.demo", page_title="测试来源", paper_title="测试文献",
                item_key="ITEM1", citekey=None, attachment=None, item_type="journalArticle",
                doi=None, raw_path=None, creators=[], year=None, publication=None,
                volume=None, issue=None, pages=None, abstract=None, url=None,
            )
            path = root / "sources" / "demo.md"
            path.write_text(content, encoding="utf-8")

            issues = manager.lint()["issues"]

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
        from scripts.utils import frontmatter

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
            manager = self.manager(root)
            page = root / "syntheses" / "table.md"
            page.write_text(
                "---\npageType: synthesis\ntitle: 表格笔记\nzotero_parent_key: ITEM1\n---\n\n| A | B |\n|---|---|\n| 1 | 2 |\n",
                encoding="utf-8",
            )

            result = manager.push_note("syntheses/table.md", yes=True)

            self.assertFalse(result["success"])
            self.assertIn("unsupported_markdown", result)

    def test_manage_add_does_not_require_pull_only_argument(self):
        calls = {}

        class FakeManager:
            def __init__(self, cfg):
                pass

            def add(self, **kwargs):
                calls.update(kwargs)
                return {"success": True}

        args = SimpleNamespace(
            manage_cmd="add", item_key="ITEM1", slug=None, title=None, note_title=None,
            no_fulltext=False, overwrite=False, dry_run=True,
        )
        with patch("scripts.manage.WikiSourceManager", FakeManager):
            result = cli.cmd_manage(args, {})

        self.assertTrue(result["success"])
        self.assertEqual(calls["item_key"], "ITEM1")

    def test_manage_pull_defaults_to_item_property_preview(self):
        calls = {}

        class FakeManager:
            def __init__(self, cfg):
                pass

            def pull(self, **kwargs):
                calls.update(kwargs)
                return {"success": True}

        args = SimpleNamespace(
            manage_cmd="pull", source_file="sources/example.md", item_key=None,
            dry_run=False, yes=False,
        )
        with patch("scripts.manage.WikiSourceManager", FakeManager):
            result = cli.cmd_manage(args, {})

        self.assertTrue(result["success"])
        self.assertEqual(calls["source_file"], "sources/example.md")
        self.assertTrue(calls["dry_run"])

    def test_interoperability_normalizes_strong_identifiers(self):
        self.assertEqual(normalize_doi("https://doi.org/10.1000/ABC)."), "10.1000/abc")
        self.assertEqual(normalize_isbn("0-306-40615-2"), "0306406152")
        self.assertEqual(normalize_isbn("0-306-40615-3"), "")

    def test_audit_detects_duplicate_invalid_and_missing_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = self.manager(root)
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
            manager.zotero_inventory = lambda collection_key=None: ([item, {**item, "key": "ITEM0002", "title": "orphan", "data": {"itemType": "book", "title": "orphan", "tags": []}}], {"zotero_access": "mock", "zotero_total": 2})

            result = InteroperabilityManager(manager).audit()

            self.assertTrue(result["success"])
            self.assertFalse(result["consistent"])
            self.assertTrue(any(row["issue"] == "duplicate-zotero-item-key" for row in result["conflicts"]))
            self.assertTrue(any(row["issue"] == "source-item-key-not-found" for row in result["items"]))
            self.assertTrue(any(row["issue"] == "zotero-item-without-source" for row in result["items"]))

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
            tool = InteroperabilityManager(self.manager(root))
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
            tool = InteroperabilityManager(self.manager(Path(temp)))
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
            tool = InteroperabilityManager(self.manager(Path(temp)))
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
            tool = InteroperabilityManager(self.manager(Path(temp)))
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

    def test_publish_duplicate_check_uses_exact_identifier_search(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = self.manager(Path(temp))
            match = {
                "key": "DUPL1234",
                "data": {"key": "DUPL1234", "itemType": "journalArticle", "DOI": "10.1000/example", "title": "Example"},
            }
            manager.zotero_web_get = lambda path: [match]

            duplicate = InteroperabilityManager(manager)._find_duplicate_item({"doi": "10.1000/example"})

            self.assertEqual(duplicate["key"], "DUPL1234")

    def test_publish_duplicate_check_fails_on_repeated_search_page(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = self.manager(Path(temp))
            rows = [
                {"key": f"KEY{i:05d}", "data": {"key": f"KEY{i:05d}", "itemType": "journalArticle", "DOI": "10.2000/other"}}
                for i in range(100)
            ]
            manager.zotero_web_get = lambda path: rows

            with self.assertRaisesRegex(RuntimeError, "分页重复"):
                InteroperabilityManager(manager)._find_duplicate_item({"doi": "10.1000/example"})

    def test_backup_can_be_disabled_without_creating_zip(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = self.manager(root)
            backup_path = root / "reports" / "researcher-wiki-backup-latest.zip"
            manager.cfg["backup"] = {"enabled": False, "path": str(backup_path)}

            result = InteroperabilityManager(manager)._backup()

            self.assertIsNone(result)
            self.assertFalse(backup_path.exists())

    def test_backup_remains_enabled_by_default(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = self.manager(root)
            backup_path = root / "reports" / "wiki.zip"
            manager.cfg["backup"] = {"path": "reports/wiki.zip"}

            result = InteroperabilityManager(manager)._backup()

            self.assertEqual(result, str(backup_path))
            self.assertTrue(backup_path.is_file())

    def test_audit_resolves_zotero_refs_to_bound_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = self.manager(root)
            (root / "sources" / "one.md").write_text(
                "---\npageType: source\nid: source.one\ntitle: Example Study\nzotero_item_key: ABCD1234\n---\n",
                encoding="utf-8",
            )
            (root / "syntheses" / "review.md").write_text(
                "---\npageType: synthesis\nid: synthesis.review\ntitle: Review\nzotero_refs:\n  - key: ABCD1234\n---\n",
                encoding="utf-8",
            )
            item = {"key": "ABCD1234", "title": "Example Study", "citekey": "example2026", "tags": [{"tag": "wiki:source.one"}], "data": {"itemType": "journalArticle", "title": "Example Study"}, "identifiers": {"doi": "", "arxiv": "", "pmid": "", "isbn": "", "citekey": "example2026"}}
            manager.zotero_inventory = lambda collection_key=None: ([item], {"zotero_access": "mock", "zotero_total": 1})

            result = InteroperabilityManager(manager).audit()

            self.assertFalse(any(row["issue"] == "synthesis-citation-without-source" for row in result["items"]))

    def test_report_key_extraction_and_yaml_safe_update(self):
        from scripts.utils import frontmatter

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = self.manager(root)
            tool = InteroperabilityManager(manager)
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
            tool = InteroperabilityManager(self.manager(Path(temp)))

            result = tool.bind("sources/missing.md", "ABCD1234")

            self.assertFalse(result["success"])
            self.assertEqual(result["action"], "bind")

    def test_synthesis_extracts_strong_identifier_candidates_with_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = self.manager(root)
            (root / "syntheses" / "review.md").write_text(
                "---\npageType: synthesis\nid: synthesis.review\ntitle: review\n---\n"
                "arXiv: 2401.12345\nPMID: 12345678\nISBN: 0-306-40615-2\n",
                encoding="utf-8",
            )

            citations = InteroperabilityManager(manager).syntheses()[0]["citations"]

            self.assertEqual(
                {(row["kind"], row["line"]) for row in citations},
                {("arxiv", 6), ("pmid", 7), ("isbn", 8)},
            )

    def test_add_uses_inventory_compatible_item_reader(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)

            class FallbackManager(WikiSourceManager):
                def zotero_item(self, key):
                    return {"key": key, "data": {"itemType": "journalArticle", "title": "测试文献", "date": "2026"}}

                def bib(self, key):
                    return ""

                def pdf(self, key):
                    return None

            manager = FallbackManager({"wiki_root": str(root)})
            (root / "AGENTS.md").write_text("# wiki\n", encoding="utf-8")
            for name in ("sources", "syntheses", "concepts", "entities", "reports", "raw"):
                (root / name).mkdir(exist_ok=True)

            result = manager.add("ABCD1234", dry_run=True)

            self.assertTrue(result["success"])

    def test_add_returns_structured_error_when_zotero_web_item_is_unavailable(self):
        class UnavailableManager(WikiSourceManager):
            def zotero_item(self, key):
                return None

        with tempfile.TemporaryDirectory() as temp:
            result = UnavailableManager({"wiki_root": temp}).add("ABCD1234", dry_run=True)

            self.assertFalse(result["success"])
            self.assertEqual(result["error"], "Zotero Web API item unavailable: ABCD1234")

    def test_strict_zotero_item_lookup_distinguishes_not_found_from_api_failure(self):
        class LookupManager(WikiSourceManager):
            def __init__(self, error):
                super().__init__({"wiki_root": tempfile.gettempdir()})
                self.error = error

            def zotero_web_get(self, endpoint):
                raise RuntimeError(self.error)

        self.assertIsNone(LookupManager("Zotero Web API GET failed: HTTP 404: Not Found").zotero_item("ABCD1234", strict=True))
        with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
            LookupManager("Zotero Web API GET failed: HTTP 503: unavailable").zotero_item("ABCD1234", strict=True)
        with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
            LookupManager("Zotero Web API GET failed: HTTP 503: body mentions HTTP 404: elsewhere").zotero_item("ABCD1234", strict=True)

    def test_manager_has_no_zotero_local_api(self):
        self.assertFalse(hasattr(WikiSourceManager, "zotero"))

    def test_pdf_and_fulltext_use_zotero_web_api(self):
        class RemoteManager(WikiSourceManager):
            def zotero_web_get(self, endpoint):
                if endpoint == "/items/PARENT01/children":
                    return [{"key": "ATTACH01", "data": {"itemType": "attachment", "contentType": "application/pdf", "title": "PDF"}}]
                if endpoint == "/items/ATTACH01/fulltext":
                    return {"content": "远程全文"}
                raise AssertionError(endpoint)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = RemoteManager({"wiki_root": str(root)})
            attachment = manager.pdf("PARENT01")
            path, count = manager.text("ATTACH01", "remote", dry_run=True)

            self.assertEqual(attachment["key"], "ATTACH01")
            self.assertEqual(path, "raw/remote-zotero-fulltext.txt")
            self.assertEqual(count, 4)

    def test_config_loads_private_codex_env_before_openclaw_env(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {}, clear=True):
            home = Path(temp)
            (home / ".codex").mkdir()
            (home / ".codex" / ".env").write_text("JIANGUOYUN_USER=private-user\n", encoding="utf-8")

            with patch("scripts.utils.Path.home", return_value=home):
                loaded = utils.config()

            self.assertEqual(loaded["webdav"]["username"], "private-user")

    def test_attachment_upload_for_existing_zotero_attachment_requires_yes(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "paper.pdf"
            file.write_bytes(b"pdf")
            result = AttachmentManager({"webdav": {"url": "https://dav.example/"}}).upload(
                str(file), attachment_key="ATTACH01"
            )

            self.assertFalse(result["success"])
            self.assertEqual(result["error"], "attachment upload requires --yes")

    def test_attachment_download_rejects_relative_path_outside_raw(self):
        result = AttachmentManager({"webdav": {"url": "https://dav.example/"}}).download("https://dav.example/paper.pdf", "paper.pdf")

        self.assertFalse(result["success"])
        self.assertEqual(result["error"], "target_path must be under wiki/raw")

    def test_attachment_download_rejects_absolute_path_outside_wiki_raw(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "paper.pdf"
            result = AttachmentManager({"webdav": {"url": "https://dav.example/"}}).download(
                "https://dav.example/paper.pdf", str(target)
            )

        self.assertFalse(result["success"])
        self.assertEqual(result["error"], "target_path must be under wiki/raw")

    def test_remote_pdf_download_uses_user_agent_and_scoped_referer_without_webdav_auth(self):
        class Response:
            headers = {"Content-Type": "application/pdf"}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return b"%PDF-1.4 test"

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "raw").mkdir()
            manager = AttachmentManager({
                "wiki_root": str(root),
                "webdav": {
                    "url": "https://dav.example/dav",
                    "username": "private-user",
                    "password": "private-password",
                },
            })
            opened = []

            class Opener:
                def open(self, request, timeout):
                    opened.append((request, timeout))
                    return Response()

            with patch("scripts.manage.attachments.urllib.request.build_opener", return_value=Opener()):
                result = manager.download(
                    "https://publisher.example/paper.pdf",
                    "raw/paper.pdf",
                    referer="https://publisher.example/article",
                )

            self.assertTrue(result["success"])
            request, timeout = opened[0]
            self.assertEqual(request.get_header("User-agent"), "Mozilla/5.0")
            self.assertEqual(request.get_header("Referer"), "https://publisher.example/article")
            self.assertIsNone(request.get_header("Authorization"))
            self.assertEqual(timeout, 180)
            self.assertEqual((root / "raw" / "paper.pdf").read_bytes(), b"%PDF-1.4 test")

    def test_remote_download_rejects_cross_origin_referer_before_request(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "raw").mkdir()
            manager = AttachmentManager({"wiki_root": str(root), "webdav": {}})
            with patch("scripts.manage.attachments.urllib.request.urlopen") as urlopen:
                result = manager.download(
                    "https://publisher.example/paper.pdf",
                    "raw/paper.pdf",
                    referer="https://other.example/article",
                )

            self.assertFalse(result["success"])
            self.assertIn("same HTTPS origin", result["error"])
            urlopen.assert_not_called()
            self.assertFalse((root / "raw" / "paper.pdf").exists())

    def test_remote_pdf_download_rejects_mismatched_expected_title_without_writing(self):
        class Response:
            headers = {"Content-Type": "application/pdf"}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return b"%PDF-1.4 fake-content"

        class Opener:
            def open(self, request, timeout):
                return Response()

        class Page:
            def extract_text(self):
                return "双文化认同整合与心理适应的关系"

        class FakeReader:
            pages = [Page()]

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "raw").mkdir()
            manager = AttachmentManager({"wiki_root": str(root), "webdav": {}})
            with patch("scripts.manage.attachments.urllib.request.urlopen", return_value=Response()), patch(
                "pypdf.PdfReader", return_value=FakeReader()
            ):
                result = manager.download(
                    "https://publisher.example/paper.pdf",
                    "raw/paper.pdf",
                    expected_title="网络游戏消费的影响因素",
                )

            self.assertFalse(result["success"])
            self.assertEqual(result["code"], "pdf-title-mismatch")
            self.assertFalse((root / "raw" / "paper.pdf").exists())

    def test_pdf_title_validation_falls_back_to_pdfplumber_for_garbled_pypdf_text(self):
        class Page:
            def __init__(self, text):
                self.text = text

            def extract_text(self, *args, **kwargs):
                return self.text

        class FakePdf:
            pages = [Page("网络成瘾者的行为冲动性 来自爱荷华赌博任务的证据")]

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        class FakeReader:
            pages = [Page("garbled glyph mapping")]

        with patch("pypdf.PdfReader", return_value=FakeReader()), patch(
            "pdfplumber.open", return_value=FakePdf()
        ):
            result = AttachmentManager._invalid_pdf_title(
                b"%PDF-1.4 mock", "网络成瘾者的行为冲动性—— 来自爱荷华赌博任务的证据"
            )

        self.assertIsNone(result)

    def test_plain_attachment_transfer_rejects_zotero_webdav_package_path(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "paper.pdf"
            file.write_bytes(b"pdf")
            result = AttachmentManager({"webdav": {"url": "https://dav.example/"}}).upload(
                str(file), remote_path="zotero/ATTACH01.zip"
            )

            self.assertFalse(result["success"])
            self.assertEqual(result["error"], "reserved Zotero WebDAV attachment path")

    def test_jianguoyun_missing_attachment_parent_is_treated_as_missing_package(self):
        missing_parent = HTTPError(
            "https://dav.example/zotero/ATTACH01.prop",
            409,
            "Conflict",
            None,
            BytesIO(b"<s:exception>AncestorsNotFound</s:exception>"),
        )
        manager = AttachmentManager({"webdav": {"url": "https://dav.example/"}})

        with patch("scripts.manage.attachments.urllib.request.urlopen", side_effect=missing_parent):
            self.assertIsNone(manager._webdav_get("zotero/ATTACH01.prop"))

    def test_missing_zotero_webdav_package_explains_local_storage_is_not_checked(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "raw").mkdir()
            manager = AttachmentManager({"webdav": {"url": "https://dav.example/"}})
            attachment = {"key": "ATTACH01", "data": {"filename": "paper.pdf"}}

            with (
                patch("scripts.manage.attachments.WIKI_ROOT", root),
                patch.object(manager, "_zotero_attachment", return_value=attachment),
                patch.object(manager, "_webdav_get", return_value=None),
            ):
                result = manager.download(None, "raw/paper.pdf", attachment_key="ATTACH01")

            self.assertFalse(result["success"])
            self.assertEqual(result["error"], "Zotero WebDAV attachment package missing")
            self.assertIn("不访问 Zotero Desktop 或本机 storage", result["hint"])
            self.assertFalse((root / "raw" / "paper.pdf").exists())

    def test_attachment_upload_restores_original_package_after_partial_failure(self):
        class PartialFailureAttachmentManager(AttachmentManager):
            def __init__(self):
                super().__init__({"webdav": {"url": "https://dav.example/"}})
                self.remote = {
                    "zotero/ATTACH01.zip": b"old-archive",
                    "zotero/ATTACH01.prop": b"old-prop",
                }
                self.put_count = 0

            def _zotero_attachment(self, attachment_key):
                return {"key": attachment_key, "version": 4, "data": {"filename": "paper.pdf"}}

            def _webdav_get(self, remote_path):
                return self.remote.get(remote_path)

            def _webdav_put(self, remote_path, content):
                self.put_count += 1
                if self.put_count == 2:
                    raise RuntimeError("模拟 PROP 写入失败")
                self.remote[remote_path] = content

            def _webdav_delete(self, remote_path):
                self.remote.pop(remote_path, None)

        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "paper.pdf"
            file.write_bytes(b"new-pdf")
            manager = PartialFailureAttachmentManager()
            result = manager.upload(str(file), attachment_key="ATTACH01", yes=True)

        self.assertFalse(result["success"])
        self.assertTrue(result["recovered"])
        self.assertEqual(manager.remote["zotero/ATTACH01.zip"], b"old-archive")
        self.assertEqual(manager.remote["zotero/ATTACH01.prop"], b"old-prop")

    def test_source_ids_extract_all_strong_identifier_kinds(self):
        tool = InteroperabilityManager(self.manager(Path(tempfile.mkdtemp())))

        arxiv = tool._id_from_text("arxiv/2401.12345")
        pmid = tool._id_from_text("pmid/12345678")
        isbn = tool._id_from_text("isbn/0-306-40615-2")

        self.assertEqual(arxiv["arxiv"], "2401.12345")
        self.assertEqual(pmid["pmid"], "12345678")
        self.assertEqual(isbn["isbn"], "0306406152")

    def test_source_update_replaces_supplied_source_ids(self):
        from scripts.utils import frontmatter

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manager = self.manager(root)
            page = root / "sources" / "preserve.md"
            page.write_text(
                "---\npageType: source\nid: source.preserve\ntitle: preserve\nzotero_item_key: OLD00001\n"
                "sourceIds:\n  - arxiv/2401.12345\n  - pmid/12345678\n---\n# 正文\n",
                encoding="utf-8",
            )

            InteroperabilityManager(manager)._update_source(page, {"zotero_item_key": "NEW00001", "sourceIds": ["doi/10.1000/test", "pmid/12345678"]})
            metadata, _ = frontmatter(page.read_text(encoding="utf-8"))

            self.assertEqual(metadata["sourceIds"], ["doi/10.1000/test", "pmid/12345678"])

    def test_public_cli_places_summarize_under_manage(self):
        parser = cli.build_parser()
        top_level = next(action for action in parser._actions if action.dest == "module")
        manage_parser = top_level.choices["manage"]
        manage_action = next(action for action in manage_parser._actions if action.dest == "manage_cmd")

        self.assertEqual(set(top_level.choices), {"search", "manage"})
        self.assertIn("summarize", manage_action.choices)
        self.assertNotIn("query", manage_action.choices)
        self.assertNotIn("index", manage_action.choices)

    @patch("scripts.summarize.summarizer.WikiSourceManager")
    @patch("scripts.summarize.summarizer.Summarizer._call_deepseek")
    def test_summarize_returns_zotero_bibliography_and_deepseek_json(self, call_deepseek, manager_class):
        from scripts.summarize import Summarizer

        manager = manager_class.return_value
        manager.zotero_item.return_value = {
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
        manager.pdf.return_value = {"key": "PDF12345", "title": "全文 PDF"}
        call_deepseek.return_value = {
            "one_sentence_summary": "网络使用与自传体记忆存在可检验的关联。",
            "key_points": ["研究聚焦网络使用。", "研究检验自传体记忆。"],
        }

        result = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-chat"}}).summarize("abcd1234")

        self.assertTrue(result["success"])
        self.assertEqual(result["item_key"], "ABCD1234")
        self.assertEqual(result["abstract_source"], "zotero_abstract")
        self.assertEqual(result["abstract"], "该研究检验网络使用与自传体记忆之间的关系。")
        self.assertEqual(result["input_priority"], ["argument_abstract", "zotero_abstract", "bound_source_pdf_or_text_abstract"])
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
