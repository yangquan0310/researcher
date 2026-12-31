"""只在临时用户目录中测试 wiki 初始化，不使用任何外部服务。"""

import json
import os
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.main import execute, main
from researcher.paths import checked_wiki_root, create_new_file
from researcher.wiki import initialize
from researcher.wiki.validation import PAGE_TYPES

GUIDE = Path(initialize.__file__).with_name("wiki-guide.md")
RAW = {"raw/articles", "raw/papers", "raw/books", "raw/notes", "raw/assets"}


@pytest.fixture
def wiki(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "personal" / "wiki"
    monkeypatch.setenv("WIKI_ROOT", str(root))
    return root


def run(*args, expected=0):
    code, result = execute(["manage", "init", *map(str, args)])
    assert code == expected
    assert result["success"] is (expected == 0)
    assert result["schema_version"] == "1.0"
    assert result["action"] == ("parse" if expected == 2 else "init")
    if code != 2:
        assert result["dry_run"] is ("--yes" not in args)
    return result


def test_empty_preview_apply_validate_and_repeat(wiki, capsys):
    for args in ([], ["--dry-run"]):
        result = run(*args)
        assert result["wiki_root"] == str(wiki)
        assert result["stats"] == {"existing": 0, "created": 0, "pending": 12, "conflicts": 0}
        assert {row["action"] for row in result["items"]} == {"create"}
        assert not wiki.parent.exists()
    assert main(["manage", "init", "--yes"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["stats"]["created"] == 12
    assert {row["action"] for row in result["items"]} == {"created"}
    required = PAGE_TYPES
    assert {item.relative_to(wiki).as_posix() for item in wiki.rglob("*")} == set(required) | RAW | {"AGENTS.md"}
    assert (wiki / "AGENTS.md").read_bytes() == GUIDE.read_bytes()
    assert execute(["manage", "validate", "--strict"])[0] == 0
    assert run("--yes")["stats"] == {"existing": 12, "created": 0, "pending": 0, "conflicts": 0}
    assert not (Path.home() / ".researcher").exists()


def test_empty_existing_directory_and_custom_contents_are_preserved(wiki):
    wiki.mkdir(parents=True)
    assert run()["stats"]["pending"] == 12
    assert not list(wiki.iterdir())
    (wiki / "sources").mkdir()
    (wiki / "extra").mkdir()
    note = wiki / "sources" / "note.md"
    note.write_bytes(b"existing content")
    guide = wiki / "AGENTS.md"
    custom = b"custom\r\ninstructions\r\n"
    guide.write_bytes(custom)
    before = guide.stat().st_mtime_ns
    with patch.object(Path, "read_bytes", side_effect=AssertionError("已有指南时不需要读取模板或正文")):
        result = run("--yes")
    assert result["stats"]["created"] == 10
    assert result["stats"]["existing"] == 2
    assert guide.read_bytes() == custom and guide.stat().st_mtime_ns == before
    assert note.read_bytes() == b"existing content" and (wiki / "extra").is_dir()
    assert run("--yes")["stats"]["created"] == 0


@pytest.mark.parametrize("path", ["~/custom", "./custom", "absolute", "~"])
def test_explicit_root_applies_to_this_command_only(wiki, path):
    expected = Path.home() if path == "~" else Path.home() / "custom"
    value = str(expected) if path == "absolute" else path
    assert run("--path", value)["wiki_root"] == str(expected)
    assert not (expected / "AGENTS.md").exists()
    assert run("--path", value, "--yes")["stats"]["created"] == 12
    assert (expected / "AGENTS.md").read_bytes() == GUIDE.read_bytes()
    assert run()["wiki_root"] == str(wiki)
    assert not wiki.exists() and not (Path.home() / ".researcher").exists()


def test_all_conflicts_are_reported_before_any_creation(wiki):
    (wiki / "AGENTS.md").mkdir(parents=True)
    (wiki / "raw").mkdir()
    (wiki / "raw" / "notes").write_bytes(b"not a directory")
    (wiki / "sources").write_bytes(b"note")
    before = set(wiki.rglob("*"))
    for args in ([], ["--yes"]):
        result = run(*args, expected=1)
        assert {v["path"] for v in result["conflicts"]} == {"sources", "raw/notes", "AGENTS.md"}
        assert result["stats"]["created"] == 0
        assert set(wiki.rglob("*")) == before


@pytest.mark.parametrize("args", [
    ["--dry-run", "--yes"], ["--y"], ["--path"], ["--force"], ["--overwrite"],
])
def test_invalid_flags_do_not_write(wiki, args):
    run(*args, expected=2)
    assert not wiki.parent.exists()


@pytest.mark.parametrize("value", [
    "", "   ", "../elsewhere", "wiki/../other", "C:relative", "//host/share",
    r"\\host\share", "~//other", "~someone/wiki", "~/bad:name", "NUL", "~/.researcher", "~/.researcher/subdir",
])
def test_invalid_or_unsafe_targets(wiki, value):
    run("--path", value, "--yes", expected=1)
    assert not list(Path.home().iterdir())


def test_mapped_drive_rejected_before_any_path_probe(wiki):
    with patch("ctypes.windll", create=True) as windows, patch("sys.platform", "win32"), \
            patch.object(Path, "lstat", side_effect=AssertionError("禁止探测映射网络盘")):
        windows.kernel32.GetDriveTypeW.return_value = 4
        with pytest.raises(ValueError, match="映射网络盘"):
            checked_wiki_root(wiki, create=True)
        windows.kernel32.GetDriveTypeW.assert_called_once_with(wiki.anchor)
    assert not wiki.parent.exists()


def test_direct_creation_cannot_enter_private_directory(wiki):
    private = Path.home() / ".researcher"
    with pytest.raises(ValueError, match="私有配置目录"):
        checked_wiki_root(private / "new-wiki", create=True)
    assert not private.exists()


def test_volume_root_and_non_directory_ancestor_are_blocked(wiki):
    run("--path", wiki.anchor, expected=1)
    wiki.parent.write_bytes(b"file")
    run("--yes", expected=1)
    assert wiki.parent.read_bytes() == b"file"


def test_linked_guide_blocks_all_writes(wiki):
    wiki.mkdir(parents=True)
    original = Path.home() / "elsewhere"
    original.write_bytes(b"unchanged")
    (wiki / "AGENTS.md").hardlink_to(original)
    result = run("--yes", expected=1)
    assert result["conflicts"][0]["path"] == "AGENTS.md"
    assert original.read_bytes() == b"unchanged"
    assert list(wiki.iterdir()) == [wiki / "AGENTS.md"]


@pytest.mark.parametrize("which", ["parent", "wiki", "raw", "raw/books", "AGENTS.md"])
def test_rejects_linked_ancestors_and_items_without_following(wiki, monkeypatch, which):
    wiki.mkdir(parents=True)
    outside = Path.home() / "outside"
    outside.mkdir()
    link = {"parent": wiki.parent, "wiki": wiki}.get(which, wiki / which)
    original = Path.lstat

    def lstat(path, *args, **kwargs):
        if path == link:
            return SimpleNamespace(st_mode=stat.S_IFDIR, st_reparse_tag=0xA0000003)
        assert link not in path.parents
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", lstat)
    run("--yes", expected=1)
    assert not list(outside.iterdir()) and not list(wiki.iterdir())


def test_symbolic_link_to_another_directory_is_rejected(wiki):
    outside = Path.home() / "outside"
    outside.mkdir()
    if os.name == "nt":
        # 无需管理员权限，通过 lstat 的符号链接类型验证 Windows 拒绝路径。
        original = Path.lstat
        with patch.object(Path, "lstat", lambda path: SimpleNamespace(st_mode=stat.S_IFLNK)
                          if path == wiki.parent else original(path)):
            run("--yes", expected=1)
    else:
        wiki.parent.symlink_to(outside, target_is_directory=True)
        run("--yes", expected=1)
    assert not list(outside.iterdir())


@pytest.mark.parametrize("invalid", [b"", b"\xff"])
def test_invalid_template_cannot_leave_a_partial_tree(wiki, invalid):
    with patch.object(Path, "read_bytes", return_value=invalid):
        assert run("--yes", expected=1)["errors"][0]["code"] == "invalid-template"
    assert not wiki.parent.exists()


def test_installed_template_can_be_a_cached_package_resource(wiki, monkeypatch):
    package = Path.home() / "package"
    package.mkdir()
    cached = Path.home() / "guide-cache"
    cached.write_bytes(GUIDE.read_bytes())
    monkeypatch.setattr(initialize, "__file__", str(package / "initialize.py"))
    run("--yes", expected=1)
    assert not wiki.parent.exists()
    (package / "wiki-guide.md").hardlink_to(cached)
    run("--yes")
    guide = wiki / "AGENTS.md"
    assert guide.read_bytes() == cached.read_bytes()
    assert not guide.samefile(cached)


def test_empty_config_uses_declared_forbidden_items(wiki, monkeypatch):
    from researcher._settings import DEFAULTS

    monkeypatch.setitem(DEFAULTS["manage"]["validation"], "forbidden_root_items", ["sources"])
    status, preview = execute(["manage", "init", "--yes"], cfg={})
    assert status == 1 and preview["conflicts"][0]["path"] == "sources"
    assert not wiki.exists()
    (wiki / "sources").mkdir(parents=True)
    status, result = execute(["manage", "validate", "--strict"], cfg={})
    assert status == 1 and result["forbidden_present"] == ["sources"]
    _, result = execute(["manage", "validate"], cfg={"validation": {"forbidden_root_items": []}})
    assert result["forbidden_present"] == []


def test_conflicting_validation_setting_stops_before_creation(wiki, monkeypatch):
    monkeypatch.setenv("VALIDATION_FORBIDDEN_ROOT_ITEMS", "sources")
    assert run("--yes", expected=1)["conflicts"][0]["path"] == "sources"
    assert not wiki.parent.exists()


def test_racing_writer_keeps_complete_guide_and_can_resume(wiki):
    def other_writer(path, content):
        path.write_bytes(b"another writer")
        create_new_file(path, content)

    with patch.object(initialize, "create_new_file", side_effect=other_writer):
        result = run("--yes", expected=1)
    assert result["stats"]["created"] == 11
    assert (wiki / "AGENTS.md").read_bytes() == b"another writer"
    assert len(list(wiki.rglob("*"))) == 12
    assert run("--yes")["stats"]["existing"] == 12


def test_failed_publication_leaves_no_partial_guide_and_can_resume(wiki):
    operation = "os.rename" if os.name == "nt" else "os.link"
    with patch(operation, side_effect=PermissionError("internal details")):
        result = run("--yes", expected=1)
    assert "internal details" not in json.dumps(result)
    assert not (wiki / "AGENTS.md").exists()
    assert len(list(wiki.rglob("*"))) == 11
    assert run("--yes")["stats"]["created"] == 1
    assert (wiki / "AGENTS.md").read_bytes() == GUIDE.read_bytes()
