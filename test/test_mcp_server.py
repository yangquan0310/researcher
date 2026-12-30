"""在隔离环境核查 MCP 参数边界、预览语义与可选安装。"""

from datetime import date
import os
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher import main as cli, mcp_server


@pytest.fixture
def dispatch(monkeypatch):
    pytest.importorskip("mcp")
    service = Mock(return_value=(0, {"success": True, "dry_run": True}))
    monkeypatch.setattr(cli, "execute", service, raising=False)
    return service


@pytest.mark.parametrize("sdk, schema", [(None, None), ("1.20.0", "4.25.0"), ("1.30.0", "4.19.1"), ("2.0.0", "4.26.0")])
def test_optional_dependencies(monkeypatch, capsys, sdk, schema):
    def installed(name):
        if not sdk:
            raise mcp_server.PackageNotFoundError("private-marker")
        return sdk if name == "mcp" else schema

    monkeypatch.setattr(mcp_server, "version", installed)
    assert mcp_server.main([]) == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "[mcp]" in captured.err and ".whl" in captured.err
    assert "private-marker" not in captured.err


def test_no_command_line_forwarding(capsys):
    assert mcp_server.main(["--host", "private-marker"]) == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "private-marker" not in captured.err


@pytest.mark.parametrize(
    "name, values, expected",
    [
        ("wiki_stats", {}, ["manage", "stats"]),
        ("validate_wiki", {}, ["manage", "validate"]),
        ("lint_wiki", {}, ["manage", "lint"]),
        ("get_source", {"source_id": "source.示例-2026"}, ["manage", "get", "--source-id=source.示例-2026"]),
        ("search_papers", {"keyword": "memory"}, ["search", "--keyword=memory"]),
        ("search_papers", {"keyword": "记忆", "source": "wanfang", "collections": ["OpenPeriodical", "OpenThesis"],
                           "start": 0, "year_min": 2020, "year_max": 2025, "limit": 2},
         ["search", "--keyword=记忆", "--source=wanfang", "--year-min=2020", "--year-max=2025",
          "--collections=OpenPeriodical,OpenThesis", "--start=0", "--limit=2"]),
        ("search_papers", {"keyword": "a paper", "sources": ["arxiv", "semantic_scholar"]},
         ["search", "--keyword=a paper", "--sources=arxiv,semantic_scholar"]),
        ("search_wanfang_sentences", {"keyword": "有何证据？", "collections": ["OpenThesisFulltext"], "limit": 5},
         ["search", "--source=wanfang", "--vector", "--keyword=有何证据？", "--collections=OpenThesisFulltext", "--limit=5"]),
        ("get_wanfang_document", {"collection": "OpenPeriodical", "doc_id": "p1"},
         ["search", "--source=wanfang", "--collection=OpenPeriodical", "--doc-id=p1"]),
        ("summarize_paper", {"item_key": "ABCD1234"}, ["manage", "summarize", "--item-key=ABCD1234"]),
        ("audit_bindings", {}, ["manage", "audit"]),
        ("audit_bindings", {"item_keys": ["ABCD1234", "ABCD5678"], "collection_key": "EFGH4321"},
         ["manage", "audit", "--item-key=ABCD1234", "--item-key=ABCD5678", "--collection-key=EFGH4321"]),
        ("preview_pull", {"item_key": "ABCD1234"}, ["manage", "pull", "--dry-run", "--item-key=ABCD1234"]),
        ("preview_push", {"item_key": "ABCD1234"}, ["manage", "push", "--dry-run", "--item-key=ABCD1234"]),
    ],
)
def test_exact_read_only_dispatch(dispatch, name, values, expected):
    assert mcp_server._invoke(name, values)["success"]
    dispatch.assert_called_once_with(expected)
    params = cli.build_parser().parse_args(expected)
    if name.startswith("preview_"):
        assert params.dry_run and not params.yes


@pytest.mark.parametrize(
    "name, values",
    [
        ("manage", {"argv": ["remove", "--yes"]}),
        ("preview_push", {"item_key": "ABCD1234", "yes": True}),
        ("preview_push", {"item_key": "ABCD1234", "dry_run": False}),
        ("preview_pull", {"source_file": "sources/private-marker.md"}),
        ("get_source", {"source_id": "../private-marker"}),
        ("get_source", {"source_id": "source.foo/../private-marker"}),
        ("get_source", {"source_id": "source.private-marker\n"}),
        ("lint_wiki", {"path": "private-marker"}),
        ("validate_wiki", {"source_wiki": "private-marker"}),
        ("wiki_stats", {"env": {"WIKI_ROOT": "private-marker"}}),
        ("wiki_stats", {"api_key": "private-marker"}),
        ("audit_bindings", {"report": "reports/private-marker.md"}),
        ("audit_bindings", {"item_keys": []}),
        ("audit_bindings", {"item_keys": ["ABCD1234", "ABCD1234"]}),
        ("audit_bindings", {"item_keys": [f"{i:08d}" for i in range(21)]}),
        ("audit_bindings", {"collection_key": "--yes"}),
        ("summarize_paper", {"item_key": "ABCD1234", "abstract": "private-marker"}),
        ("summarize_paper", {"item_key": "bad-key"}),
        ("get_wanfang_document", {"collection": "OpenThesis", "doc_id": "p1^12"}),
        ("get_wanfang_document", {"collection": "OpenThesisFulltext", "doc_id": "p1"}),
        ("search_wanfang_sentences", {"keyword": "x", "collections": ["OpenPeriodical"]}),
        ("search_wanfang_sentences", {"keyword": "x", "year_min": 2026}),
        ("search_papers", {"keyword": "x", "source": "arxiv", "sources": ["wanfang"]}),
        ("search_papers", {"keyword": "x", "sources": ["arxiv", "arxiv"]}),
        ("search_papers", {"keyword": "x", "source": "private-marker"}),
        ("search_papers", {"keyword": "x", "start": 0}),
        ("search_papers", {"keyword": "x", "source": "wanfang", "start": 10001}),
        ("search_papers", {"keyword": "x", "source": "arxiv", "collections": ["OpenPeriodical"]}),
        ("search_papers", {"keyword": "x", "year_min": 2024, "year_max": 2021}),
        ("search_papers", {"keyword": "x", "year_min": 999}),
        ("search_papers", {}),
        *[("search_papers", {"keyword": "x", "limit": limit}) for limit in (True, 1.0, 0, 51, "3", None)],
        *[("search_papers", {"keyword": query}) for query in (
            "   ", "x" * 513, "--yes", "../private-marker", "private-marker\n", "x\x00y", "https://example.org",
            "a --yes", "Authorization: private-marker", "WFDATA_APP_KEY=private-marker", "WIKI_ROOT=private-marker",
        )],
    ],
)
def test_invalid_input_never_reaches_business_code(dispatch, name, values):
    result = mcp_server._invoke(name, values)
    assert not result["success"] and "private-marker" not in str(result)
    assert result["errors"][0]["code"] in {"invalid-arguments", "unknown-tool"}
    dispatch.assert_not_called()


@pytest.mark.parametrize("name", ["search_papers", "search_wanfang_sentences"])
@pytest.mark.parametrize("keyword", [
    "Cookie: session=private-marker",
    "Set-Cookie: id=private-marker",
    "session_id=private-marker",
    'check {"token": "private-marker"}',
    "q=memory&refreshToken=private-marker",
    "access%5Ftoken%3Dprivate-marker",
    "AUTHORIZATION%253a%2520Bearer%2520private-marker",
    "token&#61;private-marker",
    "令牌 token＝private-marker",
    "https%3A%2F%2Fexample.org%2F%3Fsig%3Dprivate-marker",
    "查看 https://example.org/?doc=42&amp;X-Amz-Signature=private-marker",
    "result https://example.org/?X-Goog-Credential=private-marker",
    "resource https://example.org/?OSSAccessKeyId=private-marker",
    "AWSAccessKeyId=private-marker",
    "参考 https://account:private-marker@example.org/paper",
    "参考 https://user:pa+ss@example.org/",
    "参考 https://user:pa%2Bss@example.org/",
    "参考 https%3A%2F%2Fuser%3Apa+ss%40example.org/",
    "参考 https%253A%252F%252Fuser%253Apa%2Bss%2540example.org/",
    "参考 https%25253A%25252F%25252Fuser%25253Apa%252Bss%252540example.org/",
    "参考 https&#58;//user%3Apa+ss&#64;example.org/",
    "token+%3D+private-marker",
])
def test_private_query_never_reaches_search(dispatch, name, keyword):
    result = mcp_server._invoke(name, {"keyword": keyword})
    assert result["errors"][0]["code"] == "invalid-arguments"
    assert "private-marker" not in str(result)
    dispatch.assert_not_called()


@pytest.mark.parametrize("keyword", [
    "third-party cookie policies and user privacy",
    "Bearer token authentication in mobile apps",
    "token count = 20 in language models",
    "digital signature and tokenization",
    "含有 Cookie 的网页如何保护用户隐私？",
    "追踪收据中的签名 URL 和访问令牌",
    "DOI 10.1234/example about A+B and 50% efficiency",
    "参考 https://example.org/article/C%2B%2B?query=memory+attention",
])
def test_ordinary_queries_pass_through_unchanged(dispatch, keyword):
    assert mcp_server._invoke("search_papers", {"keyword": keyword})["success"]
    dispatch.assert_called_once_with(["search", f"--keyword={keyword}"])


def test_ambiguous_preview_result_is_rejected(dispatch):
    dispatch.return_value = (0, {"success": True, "dry_run": False})
    result = mcp_server._invoke("preview_push", {"item_key": "ABCD1234"})
    assert result["errors"][0]["code"] == "invalid-preview"
    dispatch.assert_called_once()


def test_output_keeps_public_data(dispatch):
    dispatch.return_value = (0, {
        "success": True, "wiki_root": "private-marker",
        "source": {"file_path": "private-marker", "frontmatter": {
            "createdAt": date(2026, 1, 1), "api_key": "private-marker",
        }},
    })
    result = mcp_server._invoke("get_source", {"source_id": "source.test"})
    assert result["source"]["frontmatter"]["createdAt"] == "2026-01-01"
    assert "private-marker" not in str(result)
