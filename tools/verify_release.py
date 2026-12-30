"""验证归档内容和安装后的命令。仅安装本次发布的 wheel 与锁定的第三方依赖。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory

from build_release import source_files
from stage_plugin import write_market
from release_common import (MARKET, ROOT, check_wheel, filenames, plugin_source, require,
                            verified_release, versions)


def install(work: Path, wheel: Path, mcp: bool, offline: bool, codex: bool = False) -> None:
    label = "mcp" if mcp else "cli"
    venv = work / label
    lock = work / (label + ".txt")
    uv = shutil.which("uv")
    require(uv, "请在构建环境中安装 uv")

    def run(*args: str) -> None:
        subprocess.run([uv, "--no-config", "--no-progress", *args], cwd=ROOT, check=True)

    extras = ["--extra", "mcp"] if mcp else []
    run("export", "--locked", "--offline", "--no-dev", "--no-emit-project", "--no-header",
        "--no-annotate", "--quiet", *extras, "--output-file", str(lock))
    run("venv", "--offline", "--quiet", "--python", sys.executable, str(venv))
    bin_dir = venv / ("Scripts" if os.name == "nt" else "bin")
    python = bin_dir / ("python.exe" if os.name == "nt" else "python")
    network = ["--offline"] if offline else []
    run("pip", "install", "--quiet", "--python", str(python), "--require-hashes",
        "--only-binary", ":all:", *network, "-r", str(lock))
    run("pip", "install", "--quiet", "--offline", "--no-deps", "--python", str(python), str(wheel))
    run("pip", "check", "--python", str(python))
    home = work / ("home-" + label)
    home.mkdir()
    # 没有 uv、用户服务变量、开发包路径或宿主私有配置。仅保留启动 Python 的系统环境。
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT",
                            "LANG", "LC_ALL", "TZ"}}
    env.update(HOME=str(home), USERPROFILE=str(home), TEMP=str(home), TMP=str(home),
               TMPDIR=str(home), PATH=str(bin_dir), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
               PYTHONNOUSERSITE="1", WIKI_ROOT=str(home / "wiki"))
    version = versions((ROOT / "src/VERSION.json").read_bytes())[0]
    subprocess.run([str(python), "-I", "-B", "-X", "utf8", str(ROOT / "tools/smoke_installed.py"),
                    label, version],
                   cwd=home, env=env, check=True, timeout=120)
    if mcp and codex:
        # 只在第二轮允许调用本机 Codex 及其启动器，优先使用隔离安装的 Python 入口。
        # 宿主可能过滤 WIKI_ROOT，使用上一步 CLI 新建的临时用户配置指定同一套样本。
        config = home / ".researcher" / "config.json"
        config.write_text(json.dumps({"manage": {"wiki_root": env.pop("WIKI_ROOT")}}), encoding="utf-8")
        temp = home / "tmp"
        temp.mkdir()
        # 使用本地验收市场，防止 Codex 后台刷新远程仓库，阻塞隔离目录回收。
        env.update(CODEX_HOME=str(home / ".codex"), TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp),
                   GIT_ALLOW_PROTOCOL="file", GIT_TERMINAL_PROMPT="0",
                   PATH=os.pathsep.join([str(bin_dir), os.environ["PATH"]]))
        subprocess.run([str(python), "-I", "-B", "-X", "utf8", str(ROOT / "tools/smoke_codex.py"),
                        version], cwd=home, env=env, check=True, timeout=150)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="仅使用已缓存的第三方依赖")
    parser.add_argument("--codex", action="store_true", help="在空白 Codex 环境试装并调用插件")
    args = parser.parse_args()
    files = source_files()
    version_file = files["src/VERSION.json"]
    version, _ = versions(version_file)
    folder = ROOT / "dist" / version
    wheel, plugin = verified_release(folder)
    check_wheel(wheel, version_file, files)
    require(plugin == plugin_source(files), "插件内容与提交不符")
    tmp = TemporaryDirectory(prefix="researcher-install-")
    try:
        work = Path(tmp.name)
        if args.codex:
            write_market(work / "market", files[MARKET], plugin)
        package = work / filenames(version_file)[0]
        package.write_bytes(wheel)
        for mcp in (False, True):
            install(work, package, mcp, args.offline, args.codex)
    finally:
        # Windows 上 Codex 退出后可能仍有进程短暂持有缓存目录的句柄。
        deadline = time.monotonic() + 20
        while True:
            try:
                tmp.cleanup()
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) != 32 or time.monotonic() >= deadline:
                    raise
                time.sleep(0.25)
    print("同版本 wheel 和插件核验通过，已验证两种隔离安装")


if __name__ == "__main__":
    main()
