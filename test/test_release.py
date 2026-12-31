"""发布内容与开发目录、用户数据及安装环境相互独立。"""

from __future__ import annotations

import io
import json
from pathlib import Path
import stat
import zipfile

import pytest
import yaml

from tools import build_release as build, check_public, release_common as release, stage_plugin
from tools.check_public import check_bytes

PLUGIN = release.ROOT / "plugins/researcher"


@pytest.fixture
def files():
    return {name: (PLUGIN / name).read_bytes() for name in release.PLUGIN_FILES}


def test_refactor_delivery(files):
    from tools.smoke_installed import check_reading

    check_reading()
    version = (release.ROOT / "src/VERSION.json").read_bytes()
    assert json.loads(files["plugin.json"])["version"] == release.versions(version)[0]
    guide = (release.ROOT / "docs/researcher-distribution.md").read_text(encoding="utf-8")
    assert all(name in guide for name in release.filenames(version))
    assert release.PACKAGE_DATA["src/researcher/wiki/wiki-guide.md"] == "researcher/wiki/wiki-guide.md"
    assert not any(p.startswith(("src/researcher/manage/", "src/researcher/summarize/")) for p in release.PY_FILES)
    assert not any(p.endswith((".py", ".whl", ".env")) for p in files)


def test_mit_license_matches_direct_install_and_zip(files):
    license_text = (release.ROOT / "LICENSE").read_bytes()
    assert license_text.startswith(b"MIT License\n")
    assert files["LICENSE"] == license_text
    version = json.loads(files["plugin.json"])["version"]
    files["LICENSE"] = b"MIT"
    with pytest.raises(ValueError, match="许可"):
        release.plugin_zip(build.archive(files), version)


def test_plugin_pair_and_workflow(files):
    manifest = json.loads(files["plugin.json"])
    version = manifest["version"]
    release.check_plugin(files, version)
    skill = yaml.safe_load(files["skills/researcher/SKILL.md"].decode().split("---", 2)[1])
    require = yaml.safe_load(files["skills/researcher/agents/openai.yaml"])
    assert skill["name"] == "researcher" and skill["description"]
    assert "$researcher" in require["interface"]["default_prompt"]
    market = release.check_market((release.ROOT / release.MARKET).read_bytes())
    assert market["name"] == "researcher-plugins" and market["interface"]["displayName"] == "Researcher"
    assert market["plugins"][0]["source"] == {"path": "./plugins/researcher", "source": "local"}
    assert not any(name.endswith((".py", ".env", ".exe", ".ps1", ".whl")) for name in files)
    assert set(p.relative_to(PLUGIN).as_posix() for p in PLUGIN.rglob("*") if p.is_file()) == files.keys()
    data = build.archive(files)
    assert build.archive(dict(reversed(list(files.items())))) == data
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.namelist() == sorted(files)
        assert {"plugin.json", "mcp.json", ".codex-plugin/plugin.json", ".mcp.json",
                "skills/researcher/SKILL.md", release.ICON} <= set(archive.namelist())
    assert release.plugin_zip(data, version) == files


def test_setup_is_explicit_and_packaged(files):
    setup = "skills/researcher-setup"
    config = yaml.safe_load(files[f"{setup}/agents/openai.yaml"])
    assert config["policy"]["allow_implicit_invocation"] is False
    expected = f"./{setup}/SKILL.md"
    manifest = json.loads(files["plugin.json"])
    assert manifest["extensions"]["com.openai"]["onboardingSkill"] == expected
    assert json.loads(files[".codex-plugin/plugin.json"])["onboardingSkill"] == expected
    manifest["extensions"]["com.openai"]["onboardingSkill"] = "../setup/SKILL.md"
    files["plugin.json"] = json.dumps(manifest).encode()
    with pytest.raises(ValueError):
        release.check_plugin(files, manifest["version"])


def test_github_instructions_match_market_and_wheel(files):
    root = release.ROOT
    market = release.check_market((root / release.MARKET).read_bytes())
    name = market["plugins"][0]["name"]
    guide = files["skills/researcher/references/distribution.md"].decode()
    readme = (root / "README.md").read_text(encoding="utf-8")
    install = (root / "docs/installation.md").read_text(encoding="utf-8")
    wheel, _ = release.filenames((root / "src/VERSION.json").read_bytes())
    for doc in (readme, install, guide):
        assert "codex plugin marketplace add yangquan0310/researcher" in doc
        assert f"codex plugin add {name}@{market['name']}" in doc
        assert "researcher-workbench[mcp] @ git+https://github.com/yangquan0310/researcher.git@beta" in doc
    assert wheel in install and wheel in guide


def test_public_market_rejects_extra_files(files, tmp_path):
    files["../../untracked"] = b"unexpected"
    with pytest.raises(ValueError):
        stage_plugin.write_market(tmp_path / "market", (release.ROOT / release.MARKET).read_bytes(), files)
    assert not (tmp_path / "market").exists()


def test_reject_wrapped_plugin(files):
    wrapped = {"researcher/" + name: content for name, content in files.items()}
    with pytest.raises(ValueError, match="非法或重复路径"):
        release.plugin_zip(build.archive(wrapped), json.loads(files["plugin.json"])["version"])


@pytest.mark.parametrize("change", ("identity", "source", "policy", "extra", "duplicate"))
def test_reject_altered_market(change):
    market = json.loads((release.ROOT / release.MARKET).read_bytes())
    plugin = market["plugins"][0]
    if change == "identity":
        market["name"] = "researcher-local"
    elif change == "source":
        plugin["source"]["path"] = "../other"
    elif change == "policy":
        plugin["policy"]["installation"] = "INSTALLED_BY_DEFAULT"
    elif change == "extra":
        market["plugins"].append(plugin)
    data = json.dumps(market).encode()
    if change == "duplicate":
        data = b'{"name":"other",' + data[1:]
    with pytest.raises(ValueError, match="市场"):
        release.check_market(data)


def test_offline_market_is_separate(monkeypatch, files, tmp_path):
    source = {f"plugins/researcher/{name}": data for name, data in files.items()}
    for name in (release.MARKET, "src/VERSION.json"):
        source[name] = (release.ROOT / name).read_bytes()
    monkeypatch.setattr(stage_plugin, "source_files", lambda: source)
    monkeypatch.setattr(stage_plugin, "verified_release", lambda _: (b"", files))
    monkeypatch.setattr(stage_plugin, "check_wheel", lambda *_: None)
    dest = tmp_path / "market"
    stage_plugin.stage(tmp_path, dest)
    public = json.loads(source[release.MARKET])
    market = json.loads((dest / release.MARKET).read_bytes())
    assert market == {**public, "name": "researcher-local", "interface": {"displayName": "Researcher Local"}}
    assert {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()} == {
        release.MARKET, *(f"plugins/researcher/{name}" for name in files)
    }
    for name, content in files.items():
        assert (dest / "plugins/researcher" / name).read_bytes() == content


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


@pytest.mark.parametrize("prefix", ["src/researcher/wiki", "researcher/wiki"])
def test_wiki_package_only(prefix):
    src = f"{prefix}/notes.py"
    allowed = frozenset({src, f"{prefix}/wiki-guide.md"})
    assert not check_bytes(src, b"pass", wiki_files=allowed)
    assert not check_bytes(f"{prefix}/wiki-guide.md", b"# Guide", wiki_files=allowed)
    assert check_bytes(src, b"pass")
    for name in ("wiki/sources/x.md", f"{prefix}/note.md", f"{prefix}/private.py", f"{prefix}/.env"):
        assert check_bytes(name, b"x", wiki_files=allowed)
    assert check_bytes(src, b"\0", wiki_files=allowed)
    assert check_bytes(src, b"sk-" + b"x" * 40, wiki_files=allowed)
    for name in ("wiki/personal.py", f"{prefix}/raw/x.py", f"{prefix}/x/y.py", f"{prefix}/other.md"):
        assert check_bytes(name, b"x", wiki_files=allowed | {name})


def test_only_indexed_manifest_allows_wiki_sources(monkeypatch):
    code = "src/researcher/wiki/example.py"
    guide = "src/researcher/wiki/wiki-guide.md"
    manifest = {"python": [code], "data": {guide: guide.removeprefix("src/")}}
    names = ["tools/release-files.json", code, guide, "src/researcher/wiki/notes.py", "researcher/wiki/example.py"]
    entries = b"".join(f"100644 {i} 0\t{name}\0".encode() for i, name in enumerate(names))

    def git(argv, **kwargs):
        if argv[1] == "ls-files":
            return entries
        assert argv[1] == "cat-file"
        data = [json.dumps(manifest).encode(), b"pass", b"# Guide", b"pass", b"pass"]
        return b"".join(f"{i} blob {len(blob)}\n".encode() + blob + b"\n" for i, blob in enumerate(data))

    monkeypatch.setattr(check_public.subprocess, "check_output", git)
    assert [msg.split("：")[0] for msg in check_public.check_index()] == names[3:]
    manifest["data"][guide] = "researcher/wiki/other.md"
    assert [msg.split("：")[0] for msg in check_public.check_index()] == names[2:]


def test_wiki_wheel_members_require_explicit_permission():
    files = {"researcher/wiki/notes.py": b"pass", "researcher/wiki/wiki-guide.md": b"# Guide"}
    archive = build.archive(files)
    names = frozenset(files)
    with pytest.raises(ValueError, match="受限或异常路径"):
        release.read_files(archive, names)
    assert release.read_files(archive, names, wiki_files=names) == files
    files["researcher/wiki/private.py"] = b"pass"
    with pytest.raises(ValueError, match="受限或异常路径"):
        release.read_files(build.archive(files), set(files), wiki_files=names)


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


@pytest.mark.parametrize("extra", ("skills/researcher/.env", "scripts/run.py", release.MARKET))
def test_new_release_never_includes_extras(files, extra):
    files[extra] = b"placeholder"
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
    actual = {p.relative_to(release.ROOT).as_posix() for folder in ("src", "plugins", ".agents/plugins")
              for p in (release.ROOT / folder).rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    expected = release.PY_FILES | set(release.PACKAGE_DATA) | {release.MARKET} | {
        "plugins/researcher/" + name for name in release.PLUGIN_FILES
    }
    assert actual == expected


def test_build_checks_plugin_directory_and_market(monkeypatch, files):
    source = {f"plugins/researcher/{name}": data for name, data in files.items()}
    for name in release.PY_FILES | set(release.PACKAGE_DATA) | {release.MARKET, "LICENSE"}:
        source[name] = (release.ROOT / name).read_bytes()
    baseline = json.loads(source["src/VERSION.json"])["source_commit"]
    monkeypatch.setattr(build, "git", lambda *args: baseline if args[0] == "merge-base" else "")
    monkeypatch.setattr(build, "index_files", lambda: (source, []))
    assert release.plugin_source(build.source_files()) == files
    extra = "plugins/other/plugin.json"
    source[extra] = b"{}"
    with pytest.raises(ValueError, match="发布清单"):
        build.source_files()
    del source[extra]
    source[release.MARKET] = b"{}"
    with pytest.raises(ValueError, match="市场"):
        build.source_files()


@pytest.mark.parametrize("path", ("LICENSE", "uv.lock", "plugins/researcher/plugin.json", release.MARKET))
def test_input_drift_blocks_release(monkeypatch, path):
    baseline = "a" * 40
    data = json.dumps({**json.loads((release.ROOT / "src/VERSION.json").read_bytes()), "source_commit": baseline}).encode()
    monkeypatch.setattr(build, "index_files", lambda: ({"src/VERSION.json": data}, []))

    def git(*args):
        if args[0] == "merge-base":
            return baseline
        if args[0] == "diff":
            assert path.split("/")[0] in args
            return path
        return ""

    monkeypatch.setattr(build, "git", git)
    with pytest.raises(ValueError, match="构建输入"):
        build.source_files()


def test_replacement_skill_rejected_after_rehash(monkeypatch, files, tmp_path):
    version = json.loads(files["plugin.json"])["version"]
    trusted = {"plugins/researcher/" + k: v for k, v in files.items()}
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
