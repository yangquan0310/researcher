"""发布内容与开发目录、用户数据及安装环境相互独立。"""

from __future__ import annotations

import io
import json
from pathlib import Path
import stat
import zipfile

import pytest
import yaml

from tools import build_release as build, release_common as release, stage_plugin
from tools.check_public import check_bytes

PLUGIN = release.ROOT / "src/plugin"


@pytest.fixture
def files():
    return {name: (PLUGIN / name).read_bytes() for name in release.PLUGIN_FILES}


def test_plugin_pair_and_workflow(files):
    manifest = json.loads(files["plugin.json"])
    version = manifest["version"]
    release.check_plugin(files, version)
    skill = yaml.safe_load(files["skills/researcher/SKILL.md"].decode().split("---", 2)[1])
    require = yaml.safe_load(files["skills/researcher/agents/openai.yaml"])
    assert skill["name"] == "researcher" and skill["description"]
    assert "$researcher" in require["interface"]["default_prompt"]
    market = json.loads((release.ROOT / release.MARKET).read_bytes())
    assert market["name"] == "researcher-local"
    assert market["plugins"][0]["source"] == {"path": "./src/plugin", "source": "local"}
    assert not any(name.endswith((".py", ".env", ".exe", ".ps1", ".whl")) for name in files)
    assert set(p.relative_to(PLUGIN).as_posix() for p in PLUGIN.rglob("*") if p.is_file()) == files.keys()
    data = build.archive(files)
    assert build.archive(dict(reversed(list(files.items())))) == data
    assert release.plugin_zip(data, version) == files


@pytest.mark.parametrize("path", ("mcp.json", ".mcp.json", "plugin.json", ".codex-plugin/plugin.json"))
def test_reject_alternate_server_or_version(files, path):
    version = json.loads(files["plugin.json"])["version"]
    data = json.loads(files[path])
    if "mcpServers" in data and isinstance(data["mcpServers"], dict):
        data["mcpServers"]["researcher"]["args"].append("--yes")
    else:
        data["version"] = "9.9.9"
    files[path] = json.dumps(data).encode()
    with pytest.raises(ValueError):
        release.check_plugin(files, version)


@pytest.mark.parametrize("tag", (b"<script/>", b'<image href="https://example.org"/>', b'<rect onclick="x"/>'))
def test_icon_is_static(files, tag):
    files[release.ICON] = files[release.ICON].replace(b"</svg>", tag + b"</svg>")
    with pytest.raises(ValueError):
        release.check_plugin(files, json.loads(files["plugin.json"])["version"])


@pytest.mark.parametrize("name", (
    "../config", "/abs", "c:relative", "path\\name", ".env", ".env.local", "keys.pem",
    "src/.researcher/local", "raw/page.md", "logs.db", ".git/HEAD", "photo.png",
))
def test_reject_non_public_files(name):
    assert check_bytes(name, b"x")


@pytest.mark.parametrize("text", (
    b"sk-" + b"x" * 40, b"ghp_" + b"q" * 38, b"password = '" + b"x" * 25 + b"'",
    b"C:" + b"/Users/" + b"example/source", b"-----BEGIN " + b"RSA PRIVATE KEY-----",
))
def test_scanner_does_not_echo_secrets(text):
    problems = check_bytes("note.md", text)
    assert problems and text.decode() not in str(problems)


def test_symlink_and_duplicate_attachments():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        info = zipfile.ZipInfo("one")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        info.create_system = 3
        z.writestr(info, b"outside")
    with pytest.raises(ValueError):
        release.read_files(stream.getvalue(), {"one"})
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        z.writestr("one", b"a")
        with pytest.warns(UserWarning):
            z.writestr("one", b"b")
    with pytest.raises(ValueError):
        release.read_files(stream.getvalue(), {"one", "two"})


def test_new_release_never_includes_extras(files):
    files["skills/researcher/.env"] = b"placeholder"
    with pytest.raises(ValueError):
        release.plugin_zip(build.archive(files), json.loads(files["plugin.json"])["version"])


@pytest.mark.parametrize("path", ("../outside", r"\\machine\share\market", r"\\?\UNC\other\test"))
def test_refuse_nonlocal_and_parent_paths(path):
    with pytest.raises(ValueError):
        release.local_path(Path(path))


def test_reject_linked_parent(tmp_path, monkeypatch):
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        # 某些 Windows 帐户没有创建符号链接的权限，另行模拟目录联接标签。
        from types import SimpleNamespace

        original = Path.lstat
        monkeypatch.setattr(Path, "lstat", lambda path: (
            SimpleNamespace(st_mode=stat.S_IFDIR, st_reparse_tag=0xA0000003)
            if path == link else original(path)
        ))
    with pytest.raises(ValueError):
        release.local_path(link / "market")


def test_release_versions():
    metadata = {"version": "0.3.0-beta.1", "channel": "beta", "source_commit": "a" * 40}
    assert release.filenames(json.dumps(metadata).encode()) == (
        "researcher_workbench-0.3.0b1-py3-none-any.whl", "researcher-0.3.0-beta.1.zip",
    )
    for key, value in (("version", "../version"), ("channel", "alpha"), ("source_commit", "HEAD")):
        with pytest.raises(ValueError):
            release.versions(json.dumps({**metadata, key: value}).encode())


def test_source_tree_contains_only_package_and_plugin_inputs():
    actual = {p.relative_to(release.ROOT).as_posix() for p in (release.ROOT / "src").rglob("*")
              if p.is_file() and "__pycache__" not in p.parts}
    expected = release.PY_FILES | set(release.PACKAGE_DATA) | {
        "src/plugin/" + name for name in release.PLUGIN_FILES
    }
    assert actual == expected


def test_drift_in_locks_blocks_release(monkeypatch):
    baseline = "a" * 40
    data = json.dumps({**json.loads((release.ROOT / "src/VERSION.json").read_bytes()), "source_commit": baseline}).encode()
    monkeypatch.setattr(build, "index_files", lambda: ({"src/VERSION.json": data}, []))

    def git(*args):
        if args[0] == "merge-base":
            return baseline
        if args[0] == "diff":
            assert "uv.lock" in args
            return "uv.lock"
        return ""

    monkeypatch.setattr(build, "git", git)
    with pytest.raises(ValueError, match="构建输入"):
        build.source_files()


def test_replacement_skill_rejected_after_rehash(monkeypatch, files, tmp_path):
    version = json.loads(files["plugin.json"])["version"]
    trusted = {"src/plugin/" + k: v for k, v in files.items()}
    files["skills/researcher/SKILL.md"] += b"\nextra\n"
    archive = build.archive(files)
    checks = release.checksums({"plugin.zip": archive})
    assert release.digest(archive).encode() in checks
    monkeypatch.setattr(stage_plugin, "source_files", lambda: trusted)
    monkeypatch.setattr(stage_plugin, "verified_release", lambda _: (b"", release.plugin_zip(archive, version)))
    dest = tmp_path / "stage"
    with pytest.raises(ValueError, match="插件文件与源码"):
        stage_plugin.stage(tmp_path, dest)
    assert not dest.exists()


def test_release_reuse_rejects_hard_links(tmp_path):
    item = tmp_path / "one"
    item.write_bytes(b"one")
    assert build.same_artifact(item, b"one")
    assert not build.same_artifact(item, b"changed")
    alias = tmp_path / "alias"
    alias.hardlink_to(item)
    assert not build.same_artifact(alias, b"one")
