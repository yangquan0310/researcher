"""用真实 MCP SDK 客户端和隔离子进程验证标准输入输出协议。"""

import asyncio
import json
import os
from pathlib import Path
import sys

import pytest

pytest.importorskip("mcp")
from jsonschema import Draft202012Validator
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


_PACKAGE = os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src"))
_LOCAL = {"wiki_stats", "validate_wiki", "lint_wiki", "get_source"}
_EXTERNAL = {
    "search_papers", "search_wanfang_sentences", "get_wanfang_document", "summarize_paper",
    "audit_bindings", "preview_pull", "preview_push",
}

# Windows 的 asyncio 会先通过本机 socketpair 创建自唤醒管道。启动业务服务前封锁所有外部连接。
_SERVER = """
import os, socket, sys
sys.path.insert(0, sys.argv[1])
from researcher import main as cli, mcp_server

serve = mcp_server._serve
original_execute = getattr(cli, "execute", None)

def offline(*args, **kwargs):
    raise AssertionError("offline")

async def start():
    socket.socket.connect = socket.socket.connect_ex = socket.create_connection = offline
    await serve()

def execute(argv):
    print("private-marker")
    print("private-marker", file=sys.stderr)
    if argv == ["manage", "lint"]:
        raise RuntimeError("private-marker")
    if argv[:2] not in (["manage", "stats"], ["manage", "validate"], ["manage", "get"]):
        raise AssertionError("unexpected command")
    cfg = {"manage": {"wiki_root": os.environ["WIKI_ROOT"]}}
    if original_execute is not None:
        return original_execute(argv, cfg=cfg)
    args = cli.build_parser().parse_args(argv)
    return 0, cli.standard_manage_result(cli.cmd_manage(args, cfg), args)

cli.execute = execute
mcp_server._serve = start
raise SystemExit(mcp_server.main([]))
"""


@pytest.fixture(scope="module")
def client_loop():
    loop = asyncio.new_event_loop()
    try:
        yield loop
    finally:
        loop.close()


def test_stdio_offline(client_loop, tmp_path):
    wiki = tmp_path / "wiki"
    sources = wiki / "sources"
    sources.mkdir(parents=True)
    source = sources / "example.md"
    source.write_text("---\nid: source.example\ntitle: 本地示例\npageType: source\n---\n正文", encoding="utf-8")
    before = source.read_bytes()
    private = tmp_path / "isolated.env"
    private.touch()
    params = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-B", "-c", _SERVER, _PACKAGE],
        cwd=tmp_path,
        env={"HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "RESEARCHER_ENV": str(private), "WIKI_ROOT": str(wiki)},
    )
    log = tmp_path / "stdio.log"
    with log.open("w", encoding="utf-8") as errlog:
        client_loop.run_until_complete(asyncio.wait_for(_check_session(params, errlog), timeout=45))
    assert "private-marker" not in log.read_text(encoding="utf-8", errors="replace")
    assert sorted(wiki.rglob("*")) == [sources, source]
    assert source.read_bytes() == before


async def _check_session(params, errlog):
    async with stdio_client(params, errlog=errlog) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            info = await client.initialize()
            assert info.serverInfo.name == "researcher" and info.capabilities.tools is not None
            available = (await client.list_tools()).tools
            assert {tool.name for tool in available} == _LOCAL | _EXTERNAL
            for tool in available:
                assert tool.annotations.readOnlyHint is True
                assert tool.annotations.destructiveHint is False
                assert tool.annotations.openWorldHint is (tool.name in _EXTERNAL)
                assert tool.inputSchema["additionalProperties"] is False
                Draft202012Validator.check_schema(tool.inputSchema)
                Draft202012Validator.check_schema(tool.outputSchema)

            stats = await client.call_tool("wiki_stats", {})
            assert not stats.isError
            assert stats.structuredContent["stats"]["total_sources"] == 1
            assert "wiki_root" not in stats.structuredContent["stats"]
            assert json.loads(stats.content[0].text) == stats.structuredContent
            source = await client.call_tool("get_source", {"source_id": "source.example"})
            assert source.structuredContent["source"]["title"] == "本地示例"
            assert "file_path" not in source.structuredContent["source"]
            validation = await client.call_tool("validate_wiki", {})
            assert validation.structuredContent["success"] and not validation.isError
            assert validation.structuredContent["consistent"] is False

            for name, values, code in (
                ("preview_push", {"item_key": "ABCD1234", "yes": True}, "invalid-arguments"),
                ("audit_bindings", {"report": "private-marker"}, "invalid-arguments"),
                ("search_papers", {"keyword": "private-marker", "source": "private-marker"}, "invalid-arguments"),
                ("search_papers", {"keyword": "paper?sig%3Dprivate-marker"}, "invalid-arguments"),
                ("search_wanfang_sentences", {"keyword": "Cookie: private-marker"}, "invalid-arguments"),
                ("get_source", {"source_id": "source.private-marker\n"}, "invalid-arguments"),
                ("get_source", {"source_id": "../private-marker"}, "invalid-arguments"),
                ("private-marker", {"argv": ["--yes"]}, "unknown-tool"),
                ("lint_wiki", {}, "operation-failed"),
            ):
                error = await client.call_tool(name, values)
                assert error.isError and not error.structuredContent["success"]
                assert error.structuredContent["errors"][0]["code"] == code
                assert "private-marker" not in error.model_dump_json()
            assert not (await client.call_tool("wiki_stats", {})).isError
