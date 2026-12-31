"""只使用伪造值和独立主目录，验证 CLI、迁移和调用边界。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = os.environ.get("RESEARCHER_PACKAGE_ROOT", str(ROOT / "src"))
sys.path.insert(0, PACKAGE)

from researcher import __version__, configuration
from researcher._private_files import create_private_file
from researcher.configuration import PRIVATE_NAMES
from researcher.main import cmd_manage, execute

PRIVATE = {
    "WFDATA_APP_KEY": "wf-fixture",
    "SEMANTIC_SCHOLAR_API_KEY": "scholar-fixture",
    "SUMMARIZE_API_KEY": "summary-fixture",
    "ZOTERO_USER_ID": "985231",
    "ZOTERO_API_KEY": "zotero-fixture",
    "RESEARCHER_WEBDAV_URL": "https://dav.example.test/user/zotero",
    "RESEARCHER_WEBDAV_USER": "dav-fixture",
    "RESEARCHER_WEBDAV_PASSWORD": "fixture=#'value",
}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("RESEARCHER_ENV", raising=False)
    return tmp_path


def legacy(home: Path, values: dict, *, skill=False) -> Path:
    path = home / (".agents/skills/researcher/.env" if skill else ".codex/.env")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{key}={value}\n" for key, value in values.items()), encoding="utf-8")
    return path


def run(*args, expected=0):
    code, result = execute(["config", *args])
    assert code == expected
    assert result["success"] is (code == 0)
    assert result["schema_version"] == "1.0"
    output = json.dumps(result)
    assert not any(value in output for value in PRIVATE.values())
    return result


def test_preview_init_and_status_leave_user_files_alone(home):
    private = home / ".researcher"
    assert run("status")["stats"]["configured"] == 0
    assert run("init")["dry_run"] is True
    assert run("migrate", "--dry-run")["items"] == []
    assert not private.exists()
    assert run("init", "--yes")["stats"]["created"] is True
    assert list(private.iterdir()) == [private / "config.json"]
    assert json.loads((private / "config.json").read_text()) == {}
    (private / "config.json").write_text('{"summarize": {"timeout": 95}}')
    assert run("init", "--yes")["stats"]["created"] is False
    assert configuration.config()["summarize"]["timeout"] == 95
    assert run("migrate", "--yes")["stats"]["written"] == 0
    assert not (private / ".env").exists()


def test_migration_copies_only_eight_items_and_never_exports(home, monkeypatch):
    assert set(PRIVATE) == set(PRIVATE_NAMES)
    a = legacy(home, PRIVATE, skill=True)
    b = legacy(home, {**PRIVATE, "UNRELATED_API_KEY": "other-fixture", "SUMMARIZE_TIMEOUT": "90"})
    before = [a.read_bytes(), b.read_bytes()]
    monkeypatch.setenv("ZOTERO_API_KEY", "process-only")
    target = home / ".researcher" / ".env"
    preview = run("migrate")
    assert preview["stats"] == {"selected": 8, "written": 0, "conflicts": 0}
    assert all(len(item["sources"]) == 2 for item in preview["items"])
    assert not target.parent.exists()
    assert run("migrate", "--yes")["stats"]["written"] == 8
    assert not any(value in target.read_text() for value in ("other-fixture", "process-only", "SUMMARIZE_TIMEOUT"))
    assert [a.read_bytes(), b.read_bytes()] == before
    assert run("migrate", "--yes")["stats"]["written"] == 0
    assert run("status")["stats"]["configured"] == 8
    assert configuration.config()["manage"]["zotero"]["api_key"] == "process-only"
    monkeypatch.delenv("ZOTERO_API_KEY")
    assert configuration.load_local_env() == PRIVATE
    assert not set(PRIVATE).intersection(os.environ)
    assert "UNRELATED_API_KEY" not in os.environ
    assert configuration.config()["manage"]["webdav"]["password"] == PRIVATE["RESEARCHER_WEBDAV_PASSWORD"]
    if os.name == "nt":
        from researcher._windows_acl import check_private
        check_private(target.parent, True)
        check_private(target, False)
    else:
        assert stat.S_IMODE(target.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_conflicts_block_both_preview_and_confirmation(home):
    legacy(home, PRIVATE)
    legacy(home, {"WFDATA_APP_KEY": "different-fixture"}, skill=True)
    for args in (["migrate"], ["migrate", "--yes"]):
        result = run(*args, expected=1)
        assert result["conflicts"] == [{"name": "WFDATA_APP_KEY", "code": "source-conflict"}]
        assert "different-fixture" not in json.dumps(result)
    assert not (home / ".researcher").exists()


def test_legacy_empty_value_does_not_restore_another_sources_key(home):
    legacy(home, PRIVATE)
    legacy(home, {"WFDATA_APP_KEY": ""}, skill=True)
    assert configuration.config()["search"]["wanfang"]["app_key"] == ""
    assert run("migrate", "--yes", expected=1)["conflicts"] == [
        {"name": "WFDATA_APP_KEY", "code": "source-conflict"},
    ]
    assert not (home / ".researcher").exists()


@pytest.mark.parametrize("env_key,value,settings,field", [
    ("ZOTERO_LIBRARY_TYPE", "groups", {"zotero": {"library_type": "groups"}}, "manage.zotero.library_type"),
    ("WIKI_ROOT", "~/custom-wiki", {"wiki_root": "~/custom-wiki"}, "manage.wiki_root"),
])
def test_migration_requires_the_same_destinations(home, env_key, value, settings, field):
    original = legacy(home, {**PRIVATE, env_key: value})
    before = original.read_bytes()
    for args in (["migrate"], ["migrate", "--yes"]):
        result = run(*args, expected=1)
        assert field in result["error"]
        assert value not in json.dumps(result)
    assert not (home / ".researcher").exists()
    create_private_file("config.json", json.dumps({"manage": settings}))
    expected = configuration.config()["manage"]
    assert run("migrate", "--yes")["stats"]["written"] == 8
    assert configuration.config()["manage"] == expected
    assert original.read_bytes() == before
    assert env_key not in (home / ".researcher" / ".env").read_text()


def test_existing_target_is_preserved_and_does_not_mix_old_secrets(home):
    legacy(home, PRIVATE)
    create_private_file(".env", "WFDATA_APP_KEY=\n")
    assert configuration.config()["search"]["wanfang"]["app_key"] == ""
    assert configuration.config()["summarize"]["api_key"] == ""
    assert run("migrate", "--yes", expected=1)["stats"]["conflicts"] == 8
    assert (home / ".researcher" / ".env").read_text() == "WFDATA_APP_KEY=\n"


def test_explicit_missing_file_blocks_fallback_and_migration(home, monkeypatch):
    legacy(home, PRIVATE)
    monkeypatch.setenv("RESEARCHER_ENV", str(home / "not-there.env"))
    with pytest.raises(FileNotFoundError):
        configuration.config()
    for args in (["status"], ["init", "--yes"], ["migrate", "--yes"]):
        result = run(*args, expected=1)
        assert "RESEARCHER_ENV" in result["error"]
        assert "not-there" not in json.dumps(result)
    assert not (home / ".researcher").exists()


def test_explicit_file_and_process_overrides_are_independent(home, monkeypatch):
    legacy(home, PRIVATE)
    explicit = home / "explicit.env"
    explicit.write_text("WFDATA_APP_KEY=only-selected\nSUMMARIZE_TIMEOUT=180\n")
    monkeypatch.setenv("RESEARCHER_ENV", str(explicit))
    monkeypatch.setenv("WFDATA_APP_KEY", "")
    assert run("migrate", "--yes")["stats"]["written"] == 1
    cfg = configuration.config()
    assert cfg["search"]["wanfang"]["app_key"] == ""
    assert cfg["manage"]["zotero"]["api_key"] == ""
    assert cfg["summarize"]["timeout"] == 180
    monkeypatch.delenv("WFDATA_APP_KEY")
    monkeypatch.delenv("RESEARCHER_ENV")
    assert configuration.load_local_env() == {"WFDATA_APP_KEY": "only-selected"}
    assert configuration.config(explicit)["summarize"]["timeout"] == 180


def test_process_over_user_preference_and_defaults(home, monkeypatch):
    create_private_file("config.json", json.dumps({
        "summarize": {"timeout": 45, "model": "local-model"},
        "manage": {"wiki_root": "~/papers"}, "search": {"wanfang": {"rows": 12}},
    }))
    create_private_file(".env", "SUMMARIZE_TIMEOUT=75\nSUMMARIZE_MODEL=ignored\n")
    monkeypatch.setenv("SUMMARIZE_MODEL", "ignored-again")
    assert configuration.config()["summarize"]["timeout"] == 75
    monkeypatch.setenv("SUMMARIZE_TIMEOUT", "90")
    cfg = configuration.config()
    assert cfg["summarize"]["timeout"] == 90
    assert cfg["summarize"]["model"] == "local-model"
    assert cfg["manage"]["wiki_root"] == str(home / "papers")
    assert cfg["search"]["wanfang"]["rows"] == 12
    assert cfg["search"]["wanfang"]["timeout"] == 30


@pytest.mark.parametrize("content", [
    '[]', 'bad-json', '{"search": 1}', '{"unknown": 1}', '{"manage": {}, "manage": {}}',
    '{"search": {"wanfang": {"app_key": "hidden-fixture"}}}',
    '{"summarize": {"api_base": "https://example.test"}}',
    '{"manage": {"webdav": {"url": "https://example.test/dav"}}}',
    '{"manage": {"zotero": {"library_type": "invalid"}}}',
    '{"manage": {"validation": {"forbidden_root_items": ["../outside"]}}}',
    '{"manage": {"validation": {"forbidden_root_items": ["/outside"]}}}',
    '{"manage": {"validation": {"forbidden_root_items": ["C:drive"]}}}',
    '{"manage": {"wiki_root": "relative"}}', '{"manage": {"wiki_root": "~/../sibling"}}',
    '{"summarize": {"model": ""}}', '{"summarize": {"max_tokens": true}}',
    '{"search": {"arxiv": {"request_interval": NaN}}}', '{"search": {"wanfang": {"rows": 51}}}',
])
def test_bad_user_settings_do_not_fall_back_or_echo(content):
    create_private_file("config.json", content)
    result = run("status", expected=1)
    assert "hidden-fixture" not in json.dumps(result)


@pytest.mark.parametrize("key, value", [
    ("SUMMARIZE_API_BASE", "http://example.test"),
    ("SUMMARIZE_API_BASE", "https://example.test?signature=hidden-fixture"),
    ("SUMMARIZE_API_BASE", "https://example.test:65536"),
    ("ZOTERO_WEB_API_URL", "https://example.test"),
    ("RESEARCHER_WEBDAV_URL", "https://example.test"),
    ("RESEARCHER_WEBDAV_URL", "https://example.test/a/%2e%2e/b"),
    ("RESEARCHER_WEBDAV_URL", "https://example.test/a%2Fb"),
    ("RESEARCHER_WEBDAV_URL", "https://name@example.test/dav"),
    ("RESEARCHER_WEBDAV_URL", "https://example.test/dav#hidden-fixture"),
    ("ARXIV_REQUEST_INTERVAL", "NaN"), ("SUMMARIZE_TIMEOUT", "hidden-fixture"),
])
def test_invalid_destinations_and_settings_are_rejected(home, key, value):
    legacy(home, {**PRIVATE, key: value})
    assert "hidden-fixture" not in json.dumps(run("status", expected=1))
    run("migrate", "--yes", expected=1)
    assert not (home / ".researcher").exists()


def test_custom_summary_endpoint_cannot_redirect_another_sources_key(home, monkeypatch):
    legacy(home, PRIVATE)
    monkeypatch.setenv("SUMMARIZE_API_BASE", "https://summary.example.test")
    run("status", expected=1)
    monkeypatch.setenv("SUMMARIZE_API_KEY", "explicit-fixture")
    assert configuration.config()["summarize"]["api_base"] == "https://summary.example.test"
    legacy(home, {**PRIVATE, "SUMMARIZE_API_BASE": "https://summary.example.test"})
    run("migrate", "--yes", expected=1)
    assert not (home / ".researcher").exists()


@pytest.mark.parametrize("command", ["stats", "get", "list", "filter", "validate", "lint"])
def test_local_commands_use_configured_wiki_without_extensions(home, command):
    root = home / "notes"
    (root / "sources").mkdir(parents=True)
    (root / "sources" / "sample.md").write_text(
        "---\nid: source.sample\ntitle: local-only\npageType: source\n---\n", encoding="utf-8",
    )
    legacy(home, {
        "WIKI_ROOT": "~/notes",
        "RESEARCHER_WEBDAV_URL": PRIVATE["RESEARCHER_WEBDAV_URL"],
        "SUMMARIZE_TIMEOUT": "not-a-number",
        "ZOTERO_LIBRARY_TYPE": "unconfigured",
    })
    extra = ["--source-id", "source.sample"] if command == "get" else []
    code, result = execute(["manage", command, *extra])
    assert code == 0 and result["success"]
    if command == "stats":
        assert result["stats"]["total_sources"] == 1
    if command == "get":
        assert result["source"]["title"] == "local-only"
    assert not (home / ".agents" / "wiki").exists()


def test_basic_commands_keep_extension_values_out_of_business_and_results(home):
    legacy(home, {**PRIVATE, "ZOTERO_WEB_API_URL": "https://other.example.test"})
    # 返回的题录或笔记可能碰巧包含本机已知的私有值。
    sample = " ".join(PRIVATE.values())
    with (
        patch("researcher.search.SearchManager") as search,
        patch("researcher.main.cmd_manage", wraps=cmd_manage) as manage,
        patch("researcher.wiki.query.stats", return_value={"sample": sample}) as stats,
    ):
        search.return_value.search.return_value = {"papers": [{"title": sample}]}
        for argv in (["search", "--keyword", "sample"], ["manage", "stats"]):
            code, result = execute(argv)
            assert code == 0 and result["success"]
            assert not any(value in json.dumps(result) for value in PRIVATE.values())
    search_cfg = search.call_args.args[0]
    assert set(search_cfg) == {"search"}
    assert search_cfg["search"]["wanfang"]["app_key"] == PRIVATE["WFDATA_APP_KEY"]
    assert search_cfg["search"]["semantic_scholar"]["api_key"] == PRIVATE["SEMANTIC_SCHOLAR_API_KEY"]
    manage.assert_called_once()
    local_cfg = manage.call_args.args[1]
    assert set(local_cfg) == {"manage"}
    assert {"zotero", "webdav"}.isdisjoint(local_cfg["manage"])
    stats.assert_called_once_with(home / ".agents" / "wiki")


@pytest.mark.parametrize("extension", [
    {"summarize": {"timeout": 0}},
    {"manage": {"zotero": {"library_type": "not-ready"}}},
    {"manage": {"zotero": {"pull_excluded_parent_titles": [""]}}},
])
def test_unused_preference_does_not_block_local_notes(extension):
    create_private_file("config.json", json.dumps(extension))
    assert execute(["manage", "stats"])[0] == 0
    run("status", expected=1)


@pytest.mark.parametrize("invalid", [
    {"summarize": {"model": {"api_key": "hidden-fixture"}}},
    {"manage": {"zotero": {"pull_excluded_parent_titles": "wrong-shape"}}},
    {"manage": {"zotero": {"pull_excluded_parent_titles": [{"url": "hidden-fixture"}]}}},
])
def test_unused_preference_still_rejects_invalid_structure(invalid):
    create_private_file("config.json", json.dumps(invalid))
    code, result = execute(["manage", "stats"])
    assert code == 1 and "hidden-fixture" not in json.dumps(result)


def test_cli_search_ignores_incomplete_webdav_and_summary(home):
    legacy(home, {
        "RESEARCHER_WEBDAV_URL": PRIVATE["RESEARCHER_WEBDAV_URL"],
        "SUMMARIZE_API_BASE": "http://summary.example.test",
        "ARXIV_REQUEST_INTERVAL": "0",
    })
    with patch("researcher.search.arxiv.open_service") as service:
        service.return_value.__enter__.return_value.read.return_value = b'<feed xmlns="http://www.w3.org/2005/Atom"/>'
        code, result = execute(["search", "--source", "arxiv", "--keyword", "memory"])
        assert code == 0 and result["primary_engine"] == "arxiv"
        request = service.call_args.args[0]
        assert request.full_url.startswith("https://export.arxiv.org/")
        assert not request.has_header("Authorization")
        assert service.call_count == 1
        code, result = execute(["search", "--source", "wanfang", "--keyword", "memory"])
        assert code == 1 and "WFDATA_APP_KEY" in result["error"]
        assert service.call_count == 1
    run("status", expected=1)
    run("migrate", expected=1)


def test_mcp_local_command_uses_same_basic_settings(home):
    pytest.importorskip("mcp")
    from researcher.mcp_server import _invoke

    legacy(home, {"RESEARCHER_WEBDAV_URL": PRIVATE["RESEARCHER_WEBDAV_URL"]})
    assert _invoke("wiki_stats", {})["success"]
    assert not _invoke("preview_pull", {"item_key": "ABCD1234"})["success"]
    with patch("researcher.search.arxiv.open_service") as service, patch("researcher.search.arxiv.time.sleep"):
        service.return_value.__enter__.return_value.read.return_value = b'<feed xmlns="http://www.w3.org/2005/Atom"/>'
        result = _invoke("search_papers", {"source": "arxiv", "keyword": "memory"})
        assert result["success"] and result["primary_engine"] == "arxiv"
        service.assert_called_once()


@pytest.mark.parametrize("key,value,command", [
    ("ZOTERO_WEB_API_URL", "https://other.example.test", ["audit"]),
    ("SUMMARIZE_API_BASE", "http://other.example.test", ["summarize", "--item-key", "ABCD1234"]),
    ("RESEARCHER_WEBDAV_URL", "https://dav.example.test/folder", ["upload", "--file-path", "raw/book.pdf"]),
])
def test_selected_extension_and_config_checks_still_reject_invalid_settings(home, key, value, command):
    legacy(home, {key: value})
    assert execute(["manage", "stats"])[0] == 0
    target = {
        "audit": "researcher.extensions.zotero.client.ZoteroClient",
        "summarize": "researcher.summarize.Summarizer",
        "upload": "researcher.manage.attachments.AttachmentManager",
    }[command[0]]
    with patch(target) as service:
        code, result = execute(["manage", *command])
        assert code == 1 and key in result["error"]
        service.assert_not_called()
    run("status", expected=1)
    run("migrate", expected=1)


@pytest.mark.parametrize("argv", [["manage", "stats"], ["search", "--source", "arxiv", "--keyword", "sample"]])
def test_basic_commands_keep_path_and_user_json_protections(home, monkeypatch, argv):
    legacy(home, {"WIKI_ROOT": "~/notes"})
    with patch("researcher.main.cmd_manage") as wiki, patch("researcher.search.SearchManager") as search:
        monkeypatch.setenv("RESEARCHER_ENV", str(home / "missing.env"))
        assert execute(argv)[0] == 1
        monkeypatch.delenv("RESEARCHER_ENV")
        monkeypatch.setenv("WIKI_ROOT", "~/../other")
        assert execute(argv)[0] == 1
        monkeypatch.delenv("WIKI_ROOT")
        create_private_file("config.json", '{"summarize":{"api_base":"https://other.example.test"}}')
        assert execute(argv)[0] == 1
        wiki.assert_not_called()
        search.assert_not_called()


def test_default_lookup_ignores_cwd(home, monkeypatch):
    folder = home / "cwd"
    folder.mkdir()
    (folder / ".env").write_text("WFDATA_APP_KEY=not-authorized\n")
    (folder / "config.json").write_text('{"summarize": {"model": "not-authorized"}}')
    monkeypatch.chdir(folder)
    assert "not-authorized" not in str(configuration.config())
    monkeypatch.setenv("RESEARCHER_ENV", ".env")
    run("status", expected=1)


def test_existing_links_and_unexpected_targets_are_rejected(home):
    run("init", "--yes")
    path = home / ".researcher"
    with pytest.raises(ValueError):
        create_private_file("../outside", "test")
    os.link(path / "config.json", home / "copy")
    run("status", expected=1)
    with pytest.raises(ValueError):
        create_private_file("config.json", "{}")


def test_reject_unprotected_directory(home):
    target = home / ".researcher"
    target.mkdir()
    if os.name != "nt":
        target.chmod(0o755)
    run("init", "--yes", expected=1)
    assert not list(target.iterdir())


def test_directory_links_are_rejected_before_any_write(home, monkeypatch):
    target, link = home / "unrelated", home / ".researcher"
    target.mkdir()
    if os.name == "nt":
        # Windows 低权限测试进程未必能创建联接，模拟 lstat 返回的重解析点标志。
        from types import SimpleNamespace
        original = Path.lstat

        def lstat(path):
            if path == link:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return original(path)

        monkeypatch.setattr(Path, "lstat", lstat)
    else:
        link.symlink_to(target, target_is_directory=True)
    run("init", "--yes", expected=1)
    assert not list(target.iterdir())


def test_concurrent_creation_does_not_clobber_other_settings(home):
    legacy(home, PRIVATE)
    target = home / ".researcher" / ".env"

    def other_writer(_fd):
        target.write_text("WFDATA_APP_KEY=other-writer\n", encoding="utf-8")

    with patch("researcher._private_files.os.fsync", side_effect=other_writer):
        run("migrate", "--yes", expected=1)
    assert target.read_text(encoding="utf-8") == "WFDATA_APP_KEY=other-writer\n"
    assert list(target.parent.iterdir()) == [target]


def test_failure_before_publication_leaves_no_partial_file(home):
    legacy(home, PRIVATE)
    with patch("researcher._private_files.os.fsync", side_effect=OSError("write failed")):
        run("migrate", "--yes", expected=1)
    assert not list((home / ".researcher").iterdir())


def test_auth_headers_signatures_paths_and_keys_are_not_exposed(home):
    legacy(home, PRIVATE)
    msg = (
        "403 Forbidden. Authorization: Bearer remote-fixture\n"
        "https://dav.example.test/path?signature=signed-fixture\n"
        f'{home / "sensitive-path"}\n'
        f'{PRIVATE["SUMMARIZE_API_KEY"]}\n{PRIVATE["WFDATA_APP_KEY"]}'
    )
    with patch("researcher.main.cmd_search", side_effect=RuntimeError(msg)):
        code, result = execute(["search", "--keyword", "sample"])
    assert code == 1
    text = json.dumps(result)
    assert "403 Forbidden" in text
    assert "fixture" not in text and "sensitive-path" not in text


def test_redaction_preserves_paper_titles_and_removes_auth_fields():
    title = "Basic research on social cognition and bearer tokens"
    item = {"title": title, "Authorization": "Bearer hidden-fixture", "url": "https://example.test/?sig=hidden-fixture"}
    with patch("researcher.main.cmd_search", return_value={"papers": [item]}):
        code, result = execute(["search", "--keyword", "sample"], cfg={})
    assert code == 0
    assert result["papers"][0]["title"] == title
    assert "hidden-fixture" not in json.dumps(result)


@pytest.mark.parametrize("text", [
    "参考 https://user:dummy+secret@example.org/path",
    "https://user:dummy%2Bsecret@example.org/path",
    "https://example.org/data?X-Amz-Signature=dummy-secret",
    "https://example.org/data?%74oken=dummy-secret",
    "external Bearer dummy-secret",
    "Bearer token-dummy-secret",
    "https://example.org/p?X-Amz-Credential=dummy-secret",
    "https://example.org/p?session_id=dummy-secret",
    "https://example.org/p?AWSAccessKeyId=dummy-secret",
    "https://example.org/p?securityToken=dummy-secret",
    "https://example.org/p?X-Goog-Credential=dummy-secret",
])
def test_success_payload_hides_incidental_authentication(text):
    with patch("researcher.main.cmd_search", return_value={"papers": [{"title": "Basic research", "abstract": text}]}):
        code, result = execute(["search", "--keyword", "sample"], cfg={})
    assert code == 0
    assert result["papers"][0]["title"] == "Basic research"
    assert "dummy" not in json.dumps(result)


def test_in_process_execution_does_not_print_or_exit(capsys):
    for args, expected in [
        (["--version"], 0), (["manage", "--help"], 0), (["search"], 2),
        (["config", "migrate", "--y"], 2), (["config", "init", "--dry-run", "--yes"], 2),
        (["config", "status", "--yes"], 2), (["config", "status"], 0),
        (["search", "--source", "not-for-output"], 2),
    ]:
        code, result = execute(args)
        assert code == expected
        assert "not-for-output" not in json.dumps(result)
    with patch("researcher.main.cmd_search", side_effect=SystemExit(99)):
        assert execute(["search", "--keyword", "sample"], cfg={})[0] == 1
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("args", [["--version"], ["config", "status"]])
def test_module_entrypoint_needs_no_uv_or_host(home, args):
    env = {"PATH": "", "USERPROFILE": str(home), "HOME": str(home), "PYTHONPATH": PACKAGE, "PYTHONUTF8": "1"}
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    proc = subprocess.run([sys.executable, "-B", "-m", "researcher", *args], env=env, cwd=home,
                          capture_output=True, encoding="utf-8", check=True, timeout=20)
    assert not proc.stderr
    if args[0] == "--version":
        assert proc.stdout.strip() == "researcher " + __version__
    else:
        assert json.loads(proc.stdout)["stats"]["configured"] == 0
