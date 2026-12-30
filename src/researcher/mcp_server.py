"""Researcher 本地 stdio 服务。基础 CLI 安装无需导入 MCP 依赖。"""

from __future__ import annotations

import asyncio
from contextlib import redirect_stderr, redirect_stdout
from importlib.metadata import PackageNotFoundError, version
import json
import os
import sys


_INSTALL = (
    "Researcher MCP 需要 mcp>=1.30,<2 和 jsonschema>=4.20,<5。"
    "请在当前环境安装带 [mcp] 的本地 wheel，例如 "
    'python -m pip install "./researcher_workbench-<版本>-py3-none-any.whl[mcp]"。'
)
_RESULT = {
    "type": "object",
    "properties": {
        "schema_version": {"type": "string"},
        "action": {"type": "string"},
        "success": {"type": "boolean"},
        "consistent": {"type": ["boolean", "null"]},
        "dry_run": {"type": "boolean"},
        "stats": {"type": "object"},
        "items": {"type": "array"},
        "errors": {"type": "array"},
    },
    "required": ["schema_version", "action", "success", "consistent", "dry_run", "stats", "items", "errors"],
}
_PRIVATE_SUFFIXES = (
    "file_path", "wiki_root", "api_key", "app_key", "authorization", "password",
    "secret", "token", "cookie", "credentials",
)


def _error(code: str, message: str) -> dict:
    return {
        "schema_version": "1.0",
        "action": "mcp",
        "success": False,
        "dry_run": False,
        "snapshot_at": None,
        "scope": "mcp",
        "consistent": None,
        "stats": {},
        "items": [],
        "conflicts": [],
        "errors": [{"code": code, "message": message}],
        "report_path": None,
    }


def _public(value):
    """在 CLI 共用的脱敏处理之外，移除宿主不需要的本机路径和私有字段。"""
    if isinstance(value, dict):
        return {
            key: _public(item) for key, item in value.items()
            if not str(key).lower().replace("-", "_").endswith(_PRIVATE_SUFFIXES)
        }
    if isinstance(value, list):
        return [_public(item) for item in value]
    return value


def _invoke(name: str, arguments: dict) -> dict:
    from researcher.mcp_tools import TOOLS

    spec = TOOLS.get(name)
    if spec is None:
        return _error("unknown-tool", "没有此工具。请查询当前工具清单。")
    try:
        argv = spec.arguments(arguments)
    except (ValueError, TypeError):
        return _error("invalid-arguments", "参数不符合工具定义。请核对字段、类型、取值和组合。")

    from researcher.main import execute, json_default

    _, result = execute(argv)
    if "--dry-run" in spec.command and result.get("dry_run") is not True:
        return _error("invalid-preview", "未取得有效预览。")
    # 统一日期等 Python 类型，确保结构化结果与兼容文本内容相同。
    return json.loads(json.dumps(_public(result), default=json_default, allow_nan=False))


def create_server():
    from jsonschema import Draft202012Validator
    from mcp import types
    from mcp.server.lowlevel import Server

    from researcher.mcp_tools import TOOLS

    try:
        release = version("researcher-workbench")
    except PackageNotFoundError:
        release = "development"
    server = Server("researcher", version=release)
    validator = Draft202012Validator(_RESULT)
    lock = asyncio.Lock()

    @server.list_tools()
    async def list_tools():
        return [
            types.Tool(
                name=name,
                description=spec.description,
                inputSchema=spec.validator.schema,
                outputSchema=_RESULT,
                annotations=types.ToolAnnotations(
                    readOnlyHint=True, destructiveHint=False, openWorldHint=spec.external,
                ),
            )
            for name, spec in TOOLS.items()
        ]

    # SDK 的默认校验错误会拼接输入值，改由 _invoke 使用同一份 schema 校验。
    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict):
        try:
            async with lock:
                data = await asyncio.to_thread(_invoke, name, arguments)
            validator.validate(data)
        except (Exception, SystemExit):
            data = _error("operation-failed", "操作未完成。请检查本机配置和服务可用性。")
        return types.CallToolResult(
            structuredContent=data,
            content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
            isError=not data["success"],
        )

    return server


async def _serve():
    from mcp.server.stdio import stdio_server

    server = create_server()
    async with stdio_server() as (reader, writer):
        # SDK 已取得协议流。隔离依赖库的打印和包含请求值的原始日志。
        with open(os.devnull, "w", encoding="utf-8") as sink, redirect_stdout(sink), redirect_stderr(sink):
            await server.run(reader, writer, server.create_initialization_options())


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv:
        print("researcher-mcp 仅支持本地 stdio，无需命令行参数。", file=sys.stderr)
        return 2
    try:
        for package, major, minor in (("mcp", "1", 30), ("jsonschema", "4", 20)):
            installed_major, installed_minor, *_ = version(package).split(".")
            if installed_major != major or int(installed_minor) < minor:
                raise ImportError
        asyncio.run(_serve())
    except (ImportError, PackageNotFoundError):
        print(_INSTALL, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0
    except Exception:
        print("Researcher MCP 服务异常。请检查安装和标准输入输出连接。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
