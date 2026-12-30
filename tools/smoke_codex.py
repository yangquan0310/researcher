"""只在发布验收的临时用户目录中试装 Codex 插件，启动本地会话，不请求模型。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


def check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def check_session(codex: str, root: Path) -> None:
    # 由外层验收命令限制总时长。只读取本次请求的回复，跳过通知。
    with subprocess.Popen([codex, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as proc:
        request_id = 0

        def call(method: str, **params) -> dict:
            nonlocal request_id
            request_id += 1
            request = {"method": method, "params": params}
            if method != "initialized":
                request["id"] = request_id
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.flush()
            if "id" not in request:
                return {}
            for line in proc.stdout:
                message = json.loads(line)
                if message.get("id") == request_id:
                    check("result" in message, f"Codex 调用失败：{method}")
                    return message["result"]
            raise RuntimeError(f"Codex 提前退出：{method}")

        try:
            call("initialize", clientInfo={"name": "researcher_check", "version": "1"},
                 capabilities={"experimentalApi": True})
            call("initialized")
            thread = call("thread/start", cwd=str(root), sandbox="read-only",
                          approvalPolicy="never", ephemeral=True)["thread"]["id"]
            skills = call("skills/list", cwds=[str(root)], forceReload=True)["data"][0]["skills"]
            enabled = {s["name"] for s in skills if s["enabled"]}
            check({"researcher:researcher", "researcher:researcher-setup"} <= enabled,
                  "Codex 会话未启用 Researcher 技能或首次设置")
            # MCP 进程在会话创建后异步启动。
            deadline = time.monotonic() + 30
            while True:
                servers = call("mcpServerStatus/list", threadId=thread)["data"]
                tools = next((s["tools"] for s in servers if s["name"] == "researcher"), {})
                if tools or time.monotonic() >= deadline:
                    break
                time.sleep(0.5)
            check(len(tools) == 11 and "wiki_stats" in tools, "Codex 会话的工具集不符")
            result = call("mcpServer/tool/call", threadId=thread, server="researcher",
                          tool="wiki_stats", arguments={})
            check(not result.get("isError"), "Codex 只读调用失败")
            data = json.loads(result["content"][0]["text"])
            check(data["success"] and data["stats"]["total_sources"] == 1, "未读到隔离测试库")
        finally:
            proc.stdin.close()


def main(version: str) -> None:
    home = Path.cwd()
    check(Path(os.environ["CODEX_HOME"]) == home / ".codex" and not (home / ".codex").exists()
          and home == Path.home() and (home / "wiki" / "AGENTS.md").is_file(), "需要全新的隔离验收目录")
    (home / ".codex").mkdir()
    codex = shutil.which("codex")
    check(bool(codex), "未找到 Codex CLI")

    def plugin(*args: str) -> dict:
        return json.loads(subprocess.check_output([codex, "plugin", *args, "--json"], timeout=45))

    market = home.parent / "market"
    marketplace = plugin("marketplace", "add", str(market))
    check(marketplace["marketplaceName"] == "researcher-plugins", "市场名称不符")
    installed = plugin("add", "researcher@researcher-plugins")
    check(installed["version"] == version, "宿主安装的版本与 wheel 不符")
    entries = plugin("list", "--marketplace", "researcher-plugins")["installed"]
    check(len(entries) == 1 and entries[0]["pluginId"] == installed["pluginId"]
          and entries[0]["enabled"] and Path(entries[0]["source"]["path"]).samefile(market / "plugins/researcher"),
          "Codex 插件来源或启用状态不符")
    check_session(codex, home / "wiki")
    plugin("remove", "researcher@researcher-plugins")
    plugin("marketplace", "remove", "researcher-plugins")
    print("Codex 安装、会话技能、11 个工具和 wiki_stats 调用通过")


if __name__ == "__main__":
    main(*sys.argv[1:])
