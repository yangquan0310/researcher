"""离线核对 Zotero 请求、条目读写和普通笔记的确认条件。"""

import io
import json
import os
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))


def test_strict_lookup_only_treats_404_as_absent(tmp_path):
    from researcher.extensions.zotero.items import ZoteroItems

    client = Mock()
    items = ZoteroItems(tmp_path, client)
    client.zotero_web_get.side_effect = RuntimeError("Zotero Web API GET failed: HTTP 404: missing")
    assert items.zotero_item("ABCD1234", strict=True) is None
    client.zotero_web_get.side_effect = RuntimeError("unavailable")
    with pytest.raises(RuntimeError, match="unavailable"):
        items.zotero_item("ABCD1234", strict=True)


def test_inventory_counts_children_and_advances_by_raw_page_size(tmp_path):
    from researcher.extensions.zotero.client import ZoteroClient
    from researcher.extensions.zotero.items import ZoteroItems

    client = ZoteroClient({"api_key": "fake", "library_type": "groups", "library_id": "123"})
    pages = [
        [{"key": "ABCD1234", "data": {"itemType": "book"}}, {"itemType": "note"}],
        [{"itemType": "annotation"}, {"itemType": "attachment"}, {"itemType": "book", "deleted": 1}],
    ]
    responses = []
    for page in pages:
        response = io.BytesIO(json.dumps(page).encode())
        response.headers = {"Total-Results": "5"}
        responses.append(response)
    with patch("researcher.extensions.zotero.client.open_service", side_effect=responses) as request:
        records, snapshot = ZoteroItems(tmp_path, client).zotero_inventory()

    assert [call.args[0].full_url for call in request.call_args_list] == [
        f"https://api.zotero.org/groups/123/items/top?limit=100&start={offset}" for offset in (0, 2)
    ]
    assert [record["key"] for record in records] == ["ABCD1234"]
    assert snapshot == {
        "zotero_access": "web", "zotero_total": 1, "zotero_api_total": 5,
        "zotero_excluded": {"attachment": 1, "note": 1, "annotation": 1, "deleted": 1},
        "collection_key": None,
    }


def test_note_preview_then_create_and_update_use_remote_version(tmp_path):
    from researcher.extensions.zotero.client import ZoteroClient
    from researcher.extensions.zotero.notes import ZoteroNotes
    from researcher.wiki.frontmatter import frontmatter

    client = ZoteroClient({})
    client.zotero_web_post = Mock(return_value={"successful": {"0": {"key": "NOTE1234", "version": 7}}})
    client.zotero_web_put = Mock(return_value={})
    client.zotero_web_get = Mock(side_effect=[
        {"version": version, "data": {"itemType": "note"}} for version in (7, 8, 9)
    ])
    notes = ZoteroNotes(tmp_path, client)
    page = tmp_path / "syntheses" / "demo.md"
    page.parent.mkdir()
    before = "---\ntitle: A & B\nzotero_parent_key: ABCD1234\n---\n\n- **例子**\n"
    page.write_text(before, encoding="utf-8")
    plan = notes.push_note("syntheses/demo.md")["planned"]
    assert plan["requires_yes"] and plan["action"] == "create"
    assert "<h1>A &amp; B</h1>" in plan["html_preview"]
    assert "<li><strong>例子</strong></li>" in plan["html_preview"]
    client.zotero_web_post.assert_not_called()
    assert page.read_text(encoding="utf-8") == before
    assert notes.push_note("syntheses/demo.md", yes=True)["zotero_note_version"] == 7
    client.zotero_web_post.assert_called_once_with(
        "/items", [{"itemType": "note", "parentItem": "ABCD1234", "note": plan["html_preview"]}]
    )
    assert notes.push_note("syntheses/demo.md", yes=True)["zotero_note_version"] == 9
    client.zotero_web_put.assert_called_once_with(
        "/items/NOTE1234", {"itemType": "note", "parentItem": "ABCD1234", "note": plan["html_preview"]}, version=8
    )
    meta, body = frontmatter(page.read_text(encoding="utf-8"))
    assert meta["zotero_note_key"] == "NOTE1234" and meta["zotero_note_version"] == 9
    assert body.strip() == "- **例子**"


def test_add_preserves_preview_and_overwrite_semantics(tmp_path):
    from researcher.extensions.zotero.items import ZoteroItems

    client = Mock()
    item = {"key": "ABCD1234", "data": {"itemType": "book", "title": "Sample"}}
    attachment = {"key": "ATTACH01", "data": {"itemType": "attachment", "contentType": "application/pdf"}}
    client.zotero_web_get.side_effect = [
        item, [attachment], {"content": "原文"}, item, [attachment], {"content": "原文"}, item, item, [],
    ]
    items = ZoteroItems(tmp_path, client)
    plan = items.add("ABCD1234", slug="example", dry_run=True)
    assert plan["success"] and plan["dry_run"] and plan["fulltext_chars"] == 2
    assert not list(tmp_path.iterdir())
    written = items.add("ABCD1234", slug="example")
    assert written == {**plan, "dry_run": False}
    page = tmp_path / "sources" / "example.md"
    assert "zotero_item_key: ABCD1234" in page.read_text(encoding="utf-8")
    assert (tmp_path / written["raw_path"]).read_text(encoding="utf-8") == "原文"
    assert not items.add("ABCD1234", slug="example", title="Updated")["success"]
    assert "Updated" not in page.read_text(encoding="utf-8")
    assert items.add("ABCD1234", slug="example", title="Updated", overwrite=True)["success"]
    assert 'title: "Updated"' in page.read_text(encoding="utf-8")


@pytest.fixture
def note_source(tmp_path):
    from researcher.extensions.zotero.client import ZoteroClient
    from researcher.extensions.zotero.notes import ZoteroNotes

    page = tmp_path / "sources" / "example.md"
    page.parent.mkdir()
    page.write_text("---\nid: source.demo\nzotero_item_key: ABCD1234\n---\n\n原有正文\n", encoding="utf-8")
    client = ZoteroClient({})
    remote = {"/items/ABCD1234": {"key": "ABCD1234", "data": {"title": "父条目"}}}
    client.zotero_web_get = Mock(side_effect=remote.__getitem__)
    return ZoteroNotes(tmp_path, client), page, remote


@pytest.fixture
def bound_notes(note_source):
    notes, page, remote = note_source
    for key, title in (("NOTE0001", "甲"), ("NOTE0002", "乙")):
        remote[f"/items/{key}"] = {
            "key": key,
            "data": {"itemType": "note", "parentItem": "ABCD1234", "note": f"<h1>{title}</h1><p>原笔记{title}</p>"},
        }
        assert notes.pull_note(note_key=key)["written"][0]["note_key"] == key
        if key == "NOTE0001":
            with page.open("a", encoding="utf-8") as file:
                file.write("\n## 人工说明\n\n保留这段文字。\n")
    remote["/items/NOTE0002"]["data"]["note"] = "<h1>乙修订</h1><p>新版内容</p>"
    return notes, page


@pytest.mark.parametrize("suffix", ["", "\n## 人工说明\n\n保留这段文字。\n"], ids=["last", "before-heading"])
def test_refresh_empty_note_preserves_whole_page(note_source, suffix):
    notes, page, remote = note_source
    remote["/items/NOTE0001"] = {
        "key": "NOTE0001", "data": {"itemType": "note", "parentItem": "ABCD1234", "note": "<p></p>"},
    }
    first = notes.pull_note(note_key="NOTE0001")
    assert first["written"][0]["note_key"] == "NOTE0001"
    with page.open("a", encoding="utf-8") as file:
        file.write(suffix)
    original = page.read_bytes()
    assert original.count(b"<!-- researcher:zotero-note:NOTE0001 -->") == 1

    assert not notes.pull_note(note_key="NOTE0001")["written"]
    assert page.read_bytes() == original
    assert notes.pull_note(note_key="NOTE0001", overwrite=True, dry_run=True)["written"][0]["dry_run"]
    assert page.read_bytes() == original
    for _ in range(3):
        assert notes.pull_note(note_key="NOTE0001", overwrite=True) == first
        assert page.read_bytes() == original


@pytest.mark.parametrize("intro", ["", "<h1>Title</h1><h2>First</h2><p>Opening.</p>"], ids=["h2", "h1-two-h2"])
def test_refresh_note_with_headings_stays_inside_target(note_source, tmp_path, intro):
    notes, page, remote = note_source
    html = intro + "<h2>Section</h2><p>New content.</p>"
    for key, body in (("NOTE0001", "<p>前文</p>"), ("NOTE0002", html), ("NOTE0003", "<p>后文</p>")):
        remote[f"/items/{key}"] = {
            "key": key, "data": {"itemType": "note", "parentItem": "ABCD1234", "note": body},
        }
        assert notes.pull_note(note_key=key)["written"][0]["note_key"] == key
        if key == "NOTE0002":
            with page.open("a", encoding="utf-8") as file:
                file.write("\n## 人工说明\n\n保留这段文字。\n")

    original = page.read_bytes()
    for key in ("NOTE0001", "NOTE0002", "NOTE0003"):
        assert original.count(f"<!-- researcher:zotero-note:{key} -->".encode()) == 1
    for text in ("前文", "## 人工说明", "保留这段文字。", "后文"):
        assert original.count(text.encode()) == 1
    assert original.count(b"New content.") == original.count(b"Section") == 1
    if intro:
        assert original.index(b"First") < original.index(b"Opening.") < original.index(b"Section")
    for _ in range(3):
        assert notes.pull_note(note_key="NOTE0002", overwrite=True)["written"][0]["note_key"] == "NOTE0002"
        assert page.read_bytes() == original

    remote["/items/NOTE0002"]["data"]["note"] = html.replace("New content.", "Revised.")
    assert notes.pull_note(note_key="NOTE0002", overwrite=True)["written"][0]["note_key"] == "NOTE0002"
    assert page.read_bytes() == original.replace(b"New content.", b"Revised.")

    assert "## Section" in notes.html_to_markdown(html).splitlines()
    result = notes.pull_note(note_key="NOTE0002", as_synthesis=True)
    synthesis = tmp_path / result["written"][0]["file"]
    assert "\n## Section\n\nRevised." in synthesis.read_text(encoding="utf-8")


@pytest.mark.parametrize("separator", ["", "\n"], ids=["single-newline", "blank-line"])
def test_overwrite_only_replaces_the_target_note(bound_notes, separator):
    notes, page = bound_notes
    before = page.read_text(encoding="utf-8")
    prefix = before[:before.index("## Zotero 笔记：乙")]
    suffix = "## 相关链接\n\n不得改动。\n"
    page.write_text(before + separator + suffix, encoding="utf-8")
    original = page.read_bytes()

    refused = notes.pull_note(note_key="NOTE0002")
    assert not refused["written"] and refused["skipped"][0]["reason"] == "note already imported"
    assert page.read_bytes() == original
    preview = notes.pull_note(note_key="NOTE0002", overwrite=True, dry_run=True)
    assert preview["written"][0]["dry_run"] is True
    assert page.read_bytes() == original
    result = notes.pull_note(note_key="NOTE0002", overwrite=True)
    assert result["written"][0]["note_key"] == "NOTE0002"
    updated = page.read_text(encoding="utf-8")
    assert updated.startswith(prefix)
    assert updated.endswith("新版内容\n" + separator + suffix)
    assert updated.count("<!-- researcher:zotero-note:NOTE0002 -->") == 1
    assert "新版内容" in updated and "原笔记乙" not in updated


@pytest.mark.parametrize("damage", ["missing-heading", "duplicate-marker", "inline-marker"])
def test_overwrite_skips_ambiguous_note_sections(bound_notes, damage):
    notes, page = bound_notes
    current = page.read_text(encoding="utf-8")
    marker = "<!-- researcher:zotero-note:NOTE0002 -->"
    if damage == "missing-heading":
        current = current.replace("## Zotero 笔记：乙\n\n", "")
    elif damage == "duplicate-marker":
        current += f"\n## Zotero 笔记：副本\n\n{marker}\n\n副本内容\n"
    else:
        current = current.replace(marker, marker + " 人工正文")
    page.write_text(current, encoding="utf-8")
    original = page.read_bytes()

    for dry_run in (True, False):
        result = notes.pull_note(note_key="NOTE0002", overwrite=True, dry_run=dry_run)
        assert not result["written"]
        assert result["skipped"][0]["note_key"] == "NOTE0002"
        assert page.read_bytes() == original


def test_synthesis_import_only_records_real_zotero_references(bound_notes, tmp_path):
    from researcher.wiki.frontmatter import frontmatter

    notes, _ = bound_notes
    preview = notes.pull_note(note_key="NOTE0001", as_synthesis=True, dry_run=True)
    assert preview["written"][0]["dry_run"] is True
    assert not (tmp_path / "syntheses").exists()

    result = notes.pull_note(note_key="NOTE0001", as_synthesis=True)
    page = tmp_path / result["written"][0]["file"]
    text = page.read_text(encoding="utf-8")
    meta, body = frontmatter(text)
    assert "knowledge/notes/" not in text and "sources" not in meta
    assert meta["zotero_note_key"] == "NOTE0001"
    assert meta["zotero_parent_key"] == "ABCD1234"
    assert meta["zotero_refs"] == [{"key": "ABCD1234", "role": "primary"}]
    assert "原笔记甲" in body


def test_reimporting_a_synthesis_requires_explicit_overwrite(bound_notes, tmp_path):
    notes, _ = bound_notes
    first = notes.pull_note(note_key="NOTE0001", as_synthesis=True)
    page = tmp_path / first["written"][0]["file"]
    imported = page.read_bytes()
    with page.open("a", encoding="utf-8") as file:
        file.write("\n## 人工说明\n\n保留人工校对的内容。\n")
    edited = page.read_bytes()

    refused = notes.pull_note(note_key="NOTE0001", as_synthesis=True)
    assert not refused["written"] and refused["skipped"][0]["reason"] == "file exists"
    assert page.read_bytes() == edited
    preview = notes.pull_note(note_key="NOTE0001", as_synthesis=True, overwrite=True, dry_run=True)
    assert preview["written"][0]["dry_run"] is True
    assert page.read_bytes() == edited
    result = notes.pull_note(note_key="NOTE0001", as_synthesis=True, overwrite=True)
    assert result["written"] == first["written"]
    assert page.read_bytes() == imported


def test_synthesis_binding_ignores_note_keys_in_body_text(bound_notes, tmp_path):
    notes, _ = bound_notes
    folder = tmp_path / "syntheses"
    folder.mkdir()
    decoy = folder / "a.md"
    decoy.write_text("---\npageType: synthesis\n---\n\n示例\nzotero_note_key: NOTE0001\n", encoding="utf-8")
    original = decoy.read_bytes()
    target = folder / "renamed.md"
    target.write_text("---\npageType: synthesis\nzotero_note_key: 'NOTE0001'\n---\n\n旧稿\n", encoding="utf-8")

    result = notes.pull_note(note_key="NOTE0001", as_synthesis=True, overwrite=True)
    assert result["written"][0]["file"] == "syntheses/renamed.md"
    assert decoy.read_bytes() == original
    assert "原笔记甲" in target.read_text(encoding="utf-8")
