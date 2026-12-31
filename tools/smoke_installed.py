"""从安装环境运行。禁用开发目录、私有配置和外部服务。"""

from __future__ import annotations

import asyncio
from importlib.metadata import distribution
from importlib.resources import files
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

AUTH_FIXTURE = "synthetic-probe"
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


def manage(*args: str) -> dict:
    result = json.loads(run("researcher", "manage", *args))
    require(result["success"] and result["action"] == args[0], f"本地 {args[0]} 执行失败")
    return result


def check_reading() -> None:
    from researcher.reading.quality import abstract_appears_ocr_corrupted

    damaged = (
        "The self2identity and char2acteristics of stu2dents were examined in this study. "
        "Results indicate meaningful differences."
    )
    require(abstract_appears_ocr_corrupted(damaged), "未识别摘要中词内插入的数字")
    require(not abstract_appears_ocr_corrupted("A valid abstract."), "将正常摘要误判为损坏")


def initialize_wiki(wiki: Path) -> None:
    require(wiki.parent == Path.home() and not wiki.exists(), "测试 wiki 未隔离")
    directories = {
        "raw", "sources", "syntheses", "concepts", "entities", "reports",
        "raw/articles", "raw/papers", "raw/books", "raw/notes", "raw/assets",
    }
    expected = directories | {"AGENTS.md"}
    preview = manage("init")
    require(preview["dry_run"] and Path(preview["wiki_root"]) == wiki and not wiki.exists(), "wiki 预览改动了目标")
    require({item["path"] for item in preview["items"] if item["action"] == "create"} == expected,
            "wiki 初始化清单不完整")
    created = manage("init", "--yes")
    require(not created["dry_run"] and created["stats"]["created"] == len(expected)
            and all((wiki / name).is_dir() for name in directories), "wiki 初始化失败")
    guide = wiki / "AGENTS.md"
    template = files("researcher").joinpath("wiki", "wiki-guide.md").read_bytes()
    require(guide.read_bytes() == template and b"manage write" in template and b"manage query" in template,
            "wiki 指南缺失或与安装包模板不符")
    again = manage("init", "--yes")
    require(again["stats"]["created"] == 0 and again["stats"]["existing"] == len(expected)
            and guide.read_bytes() == template, "重复初始化未保留已有内容")
    require(manage("validate", "--strict")["consistent"] is True, "初始化后的 wiki 未通过严格校验")


def write_notes(wiki: Path) -> None:
    # 让关键词和虚构的认证字段落在同一行，同时验证全文和命中片段的脱敏。
    content = f"核对记忆测量方法。 Authorization: Bearer {AUTH_FIXTURE}"
    args = ("write", "--path", "raw/notes/阅读记录.md", "--content", content)
    preview = manage(*args)
    require(preview["dry_run"] and preview["stats"]["created"] == 0 and not (wiki / args[2]).exists(),
            "笔记预览写入了文件")
    saved = manage(*args, "--yes")
    require(not saved["dry_run"] and saved["stats"]["created"] == 1
            and saved["items"][0]["id"] == preview["items"][0]["id"]
            and (wiki / args[2]).is_file(), "本地笔记写入失败")
    require(content in (wiki / args[2]).read_text(encoding="utf-8"), "测试笔记未保留原始示例字段")
    source = (
        "---\ntitle: 本地示例\npageType: source\nid: source.example\n"
        "createdAt: 2026-01-01T00:00:00+08:00\nupdatedAt: 2026-01-01T00:00:00+08:00\n"
        "---\n\n## 题录\n\n- 来源性质：非学术文献\n\n## 一句话总结\n\n本地笔记示例。\n"
        "\n## 关键内容\n\n- 检查本地读写。\n\n## 待确认\n\n## 相关链接\n\n### 来源\n\n"
        "- [阅读记录](../raw/notes/阅读记录.md)\n"
    )
    args = ("write", "--path", "sources/example.md", "--content=" + source)
    require(manage(*args)["dry_run"] and not (wiki / args[2]).exists(), "来源页预览改动了文件")
    require(manage(*args, "--yes")["stats"]["created"] == 1, "无 Zotero 时无法写入来源页")


def query_notes() -> None:
    name = "raw/notes/阅读记录.md"
    result = manage("query", "--path", name)
    page = result["items"][0]
    require(AUTH_FIXTURE not in json.dumps(result) and "[已隐藏]" in page["content"], "按路径查询未脱敏")
    require(page["path"] == name and "rawType: note" in page["content"] and "核对记忆测量方法。" in page["content"],
            "本地笔记正文或自动生成的属性不符")
    hits = manage("query", "--keyword", "记忆测量", "--limit", "5")
    require(AUTH_FIXTURE not in json.dumps(hits), "关键词查询返回了认证字段值")
    require(hits["stats"]["count"] == 1 and hits["items"][0]["path"] == name
            and "记忆测量" in hits["items"][0]["snippet"], "本地关键词查询结果不符")
    require("[已隐藏]" in hits["items"][0]["snippet"], "关键词命中片段未脱敏")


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
    package = distribution("researcher-workbench")
    license_file = Path(__file__).resolve().parents[1] / "LICENSE"
    require(package.metadata["License-Expression"] == "MIT"
            and package.read_text("licenses/LICENSE") == license_file.read_text(encoding="utf-8"),
            "安装后未找到完整的 MIT 许可")
    check_reading()
    require(run("researcher", "--version").strip() == f"researcher {version}", "CLI 版本不符")
    require(run(sys.executable, "-I", "-m", "researcher", "--version").strip().endswith(version),
            "模块入口不可用")
    conf = Path.home() / ".researcher"
    require(json.loads(run("researcher", "config", "init"))["dry_run"] and not conf.exists(), "初始化预览写入")
    require(json.loads(run("researcher", "config", "init", "--yes"))["success"], "初始化错误")
    status = json.loads(run("researcher", "config", "status"))
    require(status["stats"]["configured"] == 0 and (conf / "config.json").is_file(), "配置隔离失败")
    wiki = Path(os.environ["WIKI_ROOT"])
    initialize_wiki(wiki)
    write_notes(wiki)
    before = {p: p.read_bytes() for p in wiki.rglob("*") if p.is_file()}
    query_notes()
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
