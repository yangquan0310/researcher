"""固定 CLI、MCP 和分层迁移期间的导入约束。"""

import argparse
import ast
from importlib.util import resolve_name
import os
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher import main as cli


_ENTRY_POINTS = {"researcher.main", "researcher.mcp_server", "researcher.mcp_tools"}
_EXTENSIONS = {"researcher.extensions", "researcher.manage", "researcher.summarize"}


def forbidden_imports(source: str, package: str) -> set[str]:
    """按导入所在包解析相对路径，只比较 researcher 的直接子模块名。"""
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            # 包含导入项，才能识别 from researcher import extensions 等写法。
            names.update(f"{module}.{alias.name}" for alias in node.names)
    roots = {".".join(name.split(".")[:2]) for name in names}
    if package == "researcher.extensions" or package.startswith("researcher.extensions."):
        return roots & _ENTRY_POINTS
    return roots & (_ENTRY_POINTS | _EXTENSIONS)


def test_dependency_guard_resolves_relative_imports():
    assert forbidden_imports("from ..extensions import webdav", "researcher.wiki") == {"researcher.extensions"}
    assert forbidden_imports("import researcher.mcp_server", "researcher.reading") == {"researcher.mcp_server"}
    assert forbidden_imports("from . import local", "researcher.search") == set()


def test_dependency_guard_checks_aliases_and_nested_imports():
    source = """
from researcher import extensions as extra, main, search
from ... import manage as old, mcp_tools
def load():
    import os, researcher.summarize.manager as summary
    from researcher.mcp_server import main
"""
    assert forbidden_imports(source, "researcher.reading.pdf") == {
        "researcher.extensions", "researcher.manage", "researcher.summarize",
        "researcher.main", "researcher.mcp_tools", "researcher.mcp_server",
    }
    assert forbidden_imports("from researcher import management, main_utils", "researcher.wiki") == set()


def test_extensions_can_use_local_modules_but_not_entry_points():
    source = """
from .. import webdav
from researcher import wiki, reading, search, main
from ...mcp_server import main as serve
import researcher.mcp_tools
"""
    assert forbidden_imports(source, "researcher.extensions.zotero") == {
        "researcher.main", "researcher.mcp_tools", "researcher.mcp_server",
    }


def test_dependency_direction_in_existing_packages():
    root = Path(cli.__file__).resolve().parent
    for name in ("search", "reading", "wiki", "extensions"):
        directory = root / name
        if name != "search" and not directory.exists():
            continue
        assert (directory / "__init__.py").is_file(), name
        paths = sorted(directory.rglob("*.py"))
        assert any(path.name != "__init__.py" for path in paths), name
        for path in paths:
            package = ".".join(path.parent.relative_to(root.parent).parts)
            violations = forbidden_imports(path.read_text(encoding="utf-8"), package)
            assert not violations, (path.relative_to(root), violations)


def _subcommands(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    return next((a.choices for a in parser._actions if isinstance(a, argparse._SubParsersAction)), {})


def test_cli_command_sets():
    commands = _subcommands(cli.build_parser())
    assert set(commands) == {"search", "config", "manage"}
    assert not _subcommands(commands["search"])
    assert set(_subcommands(commands["config"])) == {"status", "init", "migrate"}
    assert set(_subcommands(commands["manage"])) == {
        "init", "write", "query", "validate", "lint", "list", "get", "filter", "stats",
        "add", "pull", "push", "upload", "download", "summarize", "audit", "remove",
        "merge", "reparent", "detach", "backfill", "publish", "bind", "refresh", "tag",
    }


def test_mcp_tool_commands():
    pytest.importorskip("jsonschema")
    from researcher.mcp_tools import TOOLS

    assert {name: tool.command for name, tool in TOOLS.items()} == {
        "wiki_stats": ("manage", "stats"),
        "validate_wiki": ("manage", "validate"),
        "lint_wiki": ("manage", "lint"),
        "get_source": ("manage", "get"),
        "search_papers": ("search",),
        "search_wanfang_sentences": ("search", "--source=wanfang", "--vector"),
        "get_wanfang_document": ("search", "--source=wanfang"),
        "summarize_paper": ("manage", "summarize"),
        "audit_bindings": ("manage", "audit"),
        "preview_pull": ("manage", "pull", "--dry-run"),
        "preview_push": ("manage", "push", "--dry-run"),
    }


def test_explicit_search_only_contacts_authorized_source():
    cfg = {"search": {"arxiv": {"request_interval": 0}, "wanfang": {"app_key": ""}}}
    with patch("researcher.search.arxiv.open_service") as arxiv, patch("requests.Session.request") as request:
        arxiv.return_value.__enter__.return_value.read.return_value = b'<feed xmlns="http://www.w3.org/2005/Atom"/>'
        code, result = cli.execute(["search", "--source", "arxiv", "--keyword", "memory"], cfg=cfg)
        assert code == 0 and result["primary_engine"] == "arxiv"
        assert result["schema_version"] == "1.0"
        arxiv.assert_called_once()
        assert not arxiv.call_args.args[0].has_header("Authorization")
        code, result = cli.execute(["search", "--source", "wanfang", "--keyword", "memory"], cfg=cfg)
        assert code == 1 and "WFDATA_APP_KEY" in result["error"]
        arxiv.assert_called_once()
        request.assert_not_called()
