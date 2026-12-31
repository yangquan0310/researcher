"""全新进程中验证本地命令和只读工具独立于外部服务。"""

import os
from pathlib import Path
import subprocess
import sys


def test_local_commands_never_import_extensions(tmp_path):
    src = Path(__file__).resolve().parents[1] / "src"
    empty = tmp_path / "empty.env"
    empty.touch()
    root = tmp_path / "wiki"
    env = dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path),
               RESEARCHER_ENV=str(empty), WIKI_ROOT=str(root))
    script = r"""
import os
from pathlib import Path
import socket
import sys

sys.path.insert(0, sys.argv[1])
blocked = {"researcher.extensions", "researcher.manage", "researcher.summarize"}
attempts = []


class BlockExtensions:
    def find_spec(self, fullname, path=None, target=None):
        if fullname in blocked:
            attempts.append(fullname)
            raise AssertionError(fullname)


def offline(*args, **kwargs):
    attempts.append("network")
    raise AssertionError("network")


sys.meta_path.insert(0, BlockExtensions())
socket.create_connection = socket.socket.connect = socket.socket.connect_ex = offline

from researcher import main, mcp_server
assert Path(main.__file__).resolve().is_relative_to(Path(sys.argv[1]))


def run(*args):
    status, result = main.execute(["manage", *args])
    assert status == 0 and result["success"], (args[0], result["errors"], attempts)
    return result


root = Path(os.environ["WIKI_ROOT"])
assert run("init")["stats"]["pending"] == 12
assert not root.exists()
assert run("init", "--yes")["stats"]["created"] == 12
assert run("init", "--yes")["stats"]["created"] == 0
page = '''---
title: Local
pageType: source
id: source.local
createdAt: 2025-05-02T12:00:00+08:00
updatedAt: 2025-05-02T12:00:00+08:00
---

local content
'''
write = ["write", "--path", "sources/local.md", "--content", page]
assert run(*write)["dry_run"] and not (root / "sources/local.md").exists()
assert run(*write, "--yes")["stats"]["created"] == 1
assert run("query", "--keyword", "content")["stats"]["count"] == 1
assert run("validate", "--strict")["consistent"]
assert run("lint", "--strict")["consistent"]
assert run("list")["count"] == 1
assert run("get", "--source-id", "source.local")["source"]["title"] == "Local"
assert run("filter", "--has-zotero-key", "false")["count"] == 1
assert run("stats")["stats"]["total_sources"] == 1
for tool in ("wiki_stats", "validate_wiki", "lint_wiki", "get_source"):
    args = {"source_id": "source.local"} if tool == "get_source" else {}
    result = mcp_server._invoke(tool, args)
    assert result["success"] is True, (tool, result["errors"])
assert not attempts, attempts
assert not blocked.intersection(sys.modules)
"""
    subprocess.run([sys.executable, "-I", "-B", "-c", script, str(src)],
                   cwd=tmp_path, env=env, check=True, timeout=30)
