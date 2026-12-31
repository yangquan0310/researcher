"""本地记录和查询在无外接服务时也可直接使用。"""

import pytest
import yaml

from researcher.main import execute
from researcher.wiki.frontmatter import frontmatter
from researcher.wiki.notes import atomic_write


def run(*args, status=0):
    code, data = execute(["manage", *args])
    assert code == status, data.get("errors")
    assert data["success"] == (status == 0)
    return data


@pytest.fixture
def wiki(tmp_path, monkeypatch):
    root = tmp_path / "独立 wiki"
    monkeypatch.setenv("WIKI_ROOT", str(root))
    monkeypatch.setenv("RESEARCHER_WEBDAV_URL", "https://unused.example.test/")
    monkeypatch.setenv("ZOTERO_WEB_API_URL", "https://unused.example.test/")
    monkeypatch.setenv("SUMMARIZE_TIMEOUT", "unused")
    run("init", "--yes")
    return root


def test_local_workflow_without_integrations(wiki):
    name = "raw/notes/阅读 记录.md"
    text = "复核 Memory Test。\n第二段保留格式。"
    args = ["write", "--path", name, "--content", text]
    target = wiki / name
    assert run(*args)["dry_run"]
    assert run(*args, "--dry-run")["dry_run"]
    assert not target.exists()
    result = run(*args, "--yes")
    assert not result["dry_run"] and result["items"][0]["path"] == name
    saved = target.read_text(encoding="utf-8")
    meta, body = frontmatter(saved)
    assert meta["title"] == "阅读 记录" and meta["rawType"] == "note" and meta["path"] == name
    assert meta["id"].startswith("raw.") and body.strip() == text
    assert run("lint", "--strict")["consistent"]
    assert run("query", "--keyword", "memory test")["items"][0]["path"] == name
    assert run("query", "--keyword", "阅读")["items"][0]["title"] == "阅读 记录"
    assert run("query", "--keyword", "未出现")["items"] == []
    assert run("query", "--path", name)["items"][0]["content"] == saved
    run(*args, "--yes", status=1)
    assert target.read_text(encoding="utf-8") == saved
    assert len(list(wiki.rglob("*.md"))) == 2


def page(kind="source", page_id="source.local", **extra):
    meta = {"title": "本地材料", "pageType": kind, "id": page_id,
            "createdAt": "2025-05-02T12:00:00+08:00", "updatedAt": "2025-05-02T12:00:00+08:00", **extra}
    return "---\n" + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False) + "---\n\n核实来源 [原文](https://example.org/)"


def test_atomic_write_only_replaces_existing_sources(wiki, monkeypatch):
    target = wiki / "sources" / "example.md"
    with pytest.raises(ValueError):
        atomic_write(wiki, target, "unapproved")
    assert not target.exists()
    raw = wiki / "raw/notes/example.md"
    raw.write_text("raw", encoding="utf-8")
    with pytest.raises(ValueError):
        atomic_write(wiki, raw, "unapproved")
    assert raw.read_text(encoding="utf-8") == "raw"
    target.write_text("original", encoding="utf-8")

    def reject_replace(*args):
        raise PermissionError

    monkeypatch.setattr(type(target), "replace", reject_replace)
    with pytest.raises(PermissionError):
        atomic_write(wiki, target, "replacement")
    assert target.read_text(encoding="utf-8") == "original"
    assert list(target.parent.iterdir()) == [target]


def test_bound_note_stays_local(wiki):
    src = page(zotero_item_key="ABCD1234", zotero_type="paper")
    run("write", "--path", "sources/a.md", "--content", src, "--yes")
    assert run("get", "--source-id", "source.local")["source"]["frontmatter"]["zotero_item_key"] == "ABCD1234"
    assert (wiki / "sources/a.md").read_text(encoding="utf-8") == src


def test_source_list_only_counts_direct_pages(wiki):
    folder = wiki / "sources" / "nested"
    folder.mkdir()
    (folder / "b.md").write_text(page(page_id="source.nested"), encoding="utf-8")
    run("write", "--path", "sources/a.md", "--content", page(), "--yes")
    assert run("stats")["stats"]["total_sources"] == 1
    assert [row["id"] for row in run("list")["sources"]] == ["source.local"]
    assert run("query", "--keyword", "核实来源")["stats"]["count"] == 2
    run("write", "--path", "sources/duplicate.md", "--content", page(page_id="source.nested"), "--yes", status=1)
    assert not (wiki / "sources/duplicate.md").exists()


def test_structured_source_without_zotero_and_duplicate_id(wiki):
    content = page()
    run("write", "--path", "sources/local.md", "--content", content, "--yes")
    assert (wiki / "sources/local.md").read_text(encoding="utf-8") == content
    assert run("get", "--source-id", "source.local")["source"]["title"] == "本地材料"
    assert run("lint", "--strict")["consistent"]
    run("write", "--path", "sources/other.md", "--content", content, "--yes", status=1)
    assert not (wiki / "sources/other.md").exists()


@pytest.mark.parametrize("name, content", [
    ("raw/notes/a.md", "  "), ("sources/a.md", "缺少完整字段"), ("entities/a.md", page()),
    ("entities/a.md", page("entity", "entity.a")), ("sources/a.md", page(zotero_type="paper")),
    ("sources/a.md", page().replace("title:", "title: 重复\ntitle:")),
    ("raw/notes/a.md", "---\ninvalid"), ("raw/notes/a.md", "完整\x00正文"),
    ("raw/notes/a.md", page("raw", "raw.a", rawType="note", path="raw/notes/b.md")),
    ("raw/notes/a.md", page("raw", "raw.a", rawType="asset", path="raw/notes/a.md")),
    ("concepts/a.md", page("concept", "wrong.a")),
    ("sources/a.md", page("source", " source.a ")),
])
def test_invalid_note_does_not_write(wiki, name, content):
    run("write", "--path", name, "--content=" + content, "--yes", status=1)
    assert not (wiki / name).exists()


@pytest.mark.parametrize("path", [
    "../a.md", "raw/notes/../../private.md", "raw/notes/.secret.md", "AGENTS.md",
    "raw/notes/AGENTS.md", "other/example.md", "sources/s.md:other.md", "raw/notes/item.pdf",
    "raw/notes/", "raw//notes/aa.md", "raw/notes/../a.md", "raw/notes/NUL.md",
])
def test_only_relative_markdown_in_content_areas(wiki, path):
    run("query", "--path", path, status=1)
    run("write", "--path", path, "--content", "正文", "--yes", status=1)
    assert not list((wiki / "raw").rglob("*.md"))


def test_query_limits_scope_and_private_values(wiki, monkeypatch):
    secret = "fixture-private-value"
    monkeypatch.setenv("ZOTERO_API_KEY", secret)
    (wiki / "other.md").write_text("测试", encoding="utf-8")
    for area in ("sources", "concepts", "raw/notes", "entities", "syntheses", "reports"):
        (wiki / area / "example.md").write_text("测试正文 " + secret, encoding="utf-8")
    data = run("query", "--keyword", "测试")
    assert len(data["items"]) == 6 and secret not in str(data)
    assert secret not in str(run("query", "--path", "raw/notes/example.md"))
    assert len(run("query", "--keyword", "测试", "--limit", "2")["items"]) == 2
    assert run("query", "--keyword", ".*")["items"] == []
    assert run("query", "--keyword", "科研 wiki 操作指南")["items"] == []


def test_paths_reject_hardlinks(wiki):
    path = "raw/notes/test.md"
    target = wiki / path
    target.hardlink_to(wiki / "AGENTS.md")
    run("query", "--path", path, status=1)
    run("write", "--path", path, "--content", "正文", "--yes", status=1)
    assert (wiki / "AGENTS.md").read_bytes() == target.read_bytes()


@pytest.mark.parametrize("args, status", [
    (["query", "--keyword", " "], 1), (["query", "--path", "sources/missing.md"], 1),
    (["query", "--keyword", "测试", "--limit", "0"], 1), (["query"], 2),
    (["query", "--path", "raw/notes/one.md", "--keyword", "测试"], 2),
    (["query", "--path", "raw/notes/one.md", "--limit", "1"], 1),
    (["write", "--path", "raw/notes/one.md", "--content", "正文", "--yes", "--dry-run"], 2),
])
def test_bad_note_arguments(wiki, args, status):
    run(*args, status=status)
    assert not (wiki / "raw/notes/one.md").exists()


def test_query_skips_hidden_documents_and_metadata(wiki):
    for name in (".private.md", "AGENTS.md", "AGENTS.override.md"):
        (wiki / "sources" / name).write_text("仅存私有区域", encoding="utf-8")
    (wiki / "sources" / "visible.md").write_text(page(tag="仅存私有区域"), encoding="utf-8")
    assert run("query", "--keyword", "仅存私有区域")["items"] == []


def test_write_does_not_touch_guide_outside_or_before_setup(wiki, monkeypatch):
    guide = (wiki / "AGENTS.md").read_bytes()
    for name in (str(wiki / "raw/notes/one.md"), "concepts/AGENTS.override.md", "raw/missing/one.md"):
        run("write", "--path", name, "--content", "正文", "--yes", status=1)
    assert (wiki / "AGENTS.md").read_bytes() == guide
    new = wiki.parent / "尚未建立"
    monkeypatch.setenv("WIKI_ROOT", str(new))
    run("write", "--path", "raw/notes/test.md", "--content", "正文", "--yes", status=1)
    assert not new.exists()


@pytest.mark.parametrize("key, marker", [("password", "|"), ('"access_token"', ">-"), ("api_key", "|+")])
def test_query_hides_block_credentials_before_extracting_snippets(wiki, key, marker):
    name = "raw/notes/sensitive.md"
    secret = "fixture-block-value"
    (wiki / name).write_text(
        f"---\ntitle: 公共标题\nnested:\n  {key}: {marker}\n    {secret}\n\n    另一行凭据\n---\n可见正文",
        encoding="utf-8",
    )
    result = run("query", "--path", name)
    assert "可见正文" in str(result) and secret not in str(result) and "另一行凭据" not in str(result)
    assert not run("query", "--keyword", secret)["items"]
    assert not run("query", "--keyword", "另一行凭据")["items"]
    assert run("query", "--keyword", "公共标题")["stats"]["count"] == 1


def test_query_uses_normalized_yaml_title(wiki):
    (wiki / "concepts/a.md").write_text("---\ntitle: >-\n  First\n  Title\n---\nBody", encoding="utf-8")
    assert run("query", "--keyword", "first title")["items"][0]["title"] == "First Title"
