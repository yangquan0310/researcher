"""从安装环境运行。禁用开发目录、私有配置和外部服务。"""

from __future__ import annotations

import asyncio
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

TOOLS = {
    "search_papers", "search_wanfang_sentences", "get_wanfang_document", "summarize_paper",
    "get_source", "wiki_stats", "validate_wiki", "lint_wiki", "audit_bindings", "preview_pull", "preview_push",
}


def require(ok: object, description: str) -> None:
    if not ok:
        raise RuntimeError(description)


def run(*args: str, status: int = 0) -> str:
    result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=30)
    require(result.returncode == status, f"{args[0]} 退出码错误")
    return result.stdout


async def protocol(stats: dict, source: dict) -> None:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(command="researcher-mcp", args=[], env=dict(os.environ))
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            hello = await client.initialize()
            require(hello.serverInfo.name == "researcher", "服务未就绪")
            tools = (await client.list_tools()).tools
            require({t.name for t in tools} == TOOLS and len(tools) == 11, "工具集不符")
            require(all(t.annotations.readOnlyHint and not t.annotations.destructiveHint for t in tools),
                    "工具权限异常")
            data = await client.call_tool("wiki_stats", {})
            require(not data.isError and data.structuredContent["stats"]["total_sources"]
                    == stats["stats"]["total_sources"] == 1, "统计结果与 CLI 不同")
            data = await client.call_tool("get_source", {"source_id": "source.example"})
            require(not data.isError and data.structuredContent["source"]["title"]
                    == source["source"]["title"] == "本地示例", "来源页与 CLI 不同")
            data = await client.call_tool("preview_push", {"item_key": "ABCD1234", "yes": True})
            require(data.isError and data.structuredContent["errors"][0]["code"] == "invalid-arguments",
                    "工具未拒绝额外授权字段")
            data = await client.call_tool("get_source", {"source_id": "../example"})
            require(data.isError, "工具未拒绝路径参数")


def main(label: str, version: str) -> None:
    require(Path.home() == Path.cwd() and shutil.which("uv") is None, "运行环境未隔离")
    require(Path(find_spec("researcher").origin).is_relative_to(Path(sys.prefix)), "安装来源错误")
    require((find_spec("mcp") is not None) == (label == "mcp"), "可选依赖隔离失败")
    require(run("researcher", "--version").strip() == f"researcher {version}", "CLI 版本不符")
    require(run(sys.executable, "-I", "-m", "researcher", "--version").strip().endswith(version),
            "模块入口不可用")
    conf = Path.home() / ".researcher"
    require(json.loads(run("researcher", "config", "init"))["dry_run"] and not conf.exists(), "初始化预览写入")
    require(json.loads(run("researcher", "config", "init", "--yes"))["success"], "初始化错误")
    status = json.loads(run("researcher", "config", "status"))
    require(status["stats"]["configured"] == 0 and (conf / "config.json").is_file(), "配置隔离失败")
    wiki = Path(os.environ["WIKI_ROOT"])
    for folder in ("raw", "sources", "syntheses", "concepts", "entities", "reports"):
        (wiki / folder).mkdir(parents=True)
    page = wiki / "sources/example.md"
    page.write_text("---\nid: source.example\ntitle: 本地示例\npageType: source\n---\n正文", encoding="utf-8")
    before = {p: p.read_bytes() for p in wiki.rglob("*") if p.is_file()}
    stats = json.loads(run("researcher", "manage", "stats"))
    require(stats["success"] and stats["stats"]["total_sources"] == 1, "本机统计不符")
    source = json.loads(run("researcher", "manage", "get", "--source-id", "source.example"))
    require(source["success"], "读取示例来源页失败")
    if label == "mcp":
        asyncio.run(asyncio.wait_for(protocol(stats, source), timeout=60))
    else:
        result = subprocess.run(["researcher-mcp"], capture_output=True, text=True, encoding="utf-8", timeout=15)
        require(result.returncode == 2 and "[mcp]" in result.stderr and not result.stdout, "缺少依赖时的提示错误")
    require(before == {p: p.read_bytes() for p in wiki.rglob("*") if p.is_file()}, "只读操作改动了示例数据")
    print("已在无 uv 的运行环境验证 " + ("CLI 和 MCP 的 11 个工具及只读调用" if label == "mcp" else "基础 CLI"))


if __name__ == "__main__":
    main(*sys.argv[1:])
