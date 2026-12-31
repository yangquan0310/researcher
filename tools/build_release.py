"""用已提交的白名单文件离线生成 wheel、插件 ZIP 和散列清单。"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile

if __package__:
    from .check_public import ROOT, index_files
    from .release_common import (MARKET, PACKAGE_DATA, PLUGIN_DIR, PLUGIN_FILES, PY_FILES,
                                 check_market, check_plugin, check_wheel, checksums, filenames,
                                 local_path, plugin_source, plugin_zip, require, versions)
else:
    from check_public import ROOT, index_files
    from release_common import (MARKET, PACKAGE_DATA, PLUGIN_DIR, PLUGIN_FILES, PY_FILES,
                                check_market, check_plugin, check_wheel, checksums, filenames,
                                local_path, plugin_source, plugin_zip, require, versions)


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT).decode().strip()


def source_files() -> dict[str, bytes]:
    require(not git("status", "--porcelain=v1", "--untracked-files=normal"), "构建前请提交并核对工作树")
    files, problems = index_files()
    require(not problems, "\n".join(problems))
    baseline = json.loads(files["src/VERSION.json"])["source_commit"]
    versions(files["src/VERSION.json"])
    require(git("merge-base", baseline, "HEAD") == baseline, "版本基线不属于当前提交历史")
    changed = set(git("diff", "--name-only", baseline, "HEAD", "--", "src", "plugins", "pyproject.toml",
                      "tools", ".agents", "uv.lock", "LICENSE").splitlines())
    require(changed <= {"src/VERSION.json"}, "版本基线之后的源码或构建输入发生变化")
    expected = PY_FILES | set(PACKAGE_DATA) | {MARKET} | {
        f"{PLUGIN_DIR}/{name}" for name in PLUGIN_FILES
    }
    inputs = {name for name in files if name.startswith(("src/", "plugins/", ".agents/plugins/"))}
    require(expected == inputs, "源码文件与发布清单不同")
    require(files.get("LICENSE") == files[f"{PLUGIN_DIR}/LICENSE"], "插件许可与仓库不一致")
    check_market(files[MARKET])
    return files


def archive(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name, content in sorted(files.items()):
            info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return buffer.getvalue()


def wheel_from(files: dict[str, bytes], wheel: str) -> bytes:
    with TemporaryDirectory(prefix="researcher-build-") as work:
        temp = Path(work)
        for name in PY_FILES | set(PACKAGE_DATA) | {"pyproject.toml", "LICENSE"}:
            dest = temp / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(files[name])
        # 只使用开发环境中锁定的构建后端，构建不联网，不读取用户的服务变量。
        env = {k: v for k, v in os.environ.items()
               if k.upper() in {"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT",
                                "TEMP", "TMP", "TMPDIR", "LOCALAPPDATA", "UV_CACHE_DIR"}}
        env.update(SOURCE_DATE_EPOCH="1577836800", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
                   HOME=work, USERPROFILE=work, VIRTUAL_ENV=sys.prefix)
        subprocess.run(["uv", "build", "--no-config", "--offline", "--wheel", "--no-sources",
                        "--no-build-isolation", "--python", sys.executable, "--out-dir", "out"],
                       cwd=temp, env=env, check=True)
        result = (temp / "out" / wheel).read_bytes()
        check_wheel(result, files["src/VERSION.json"], files)
        return result


def same_artifact(path: Path, expected: bytes) -> bool:
    checked = local_path(path)
    info = checked.stat()
    return (checked.is_file() and info.st_nlink == 1 and info.st_size == len(expected)
            and checked.read_bytes() == expected)


def main() -> None:
    files = source_files()
    version_file = files["src/VERSION.json"]
    version, _ = versions(version_file)
    wheel, plugin = filenames(version_file)
    source = plugin_source(files)
    check_plugin(source, version)
    artifact = archive(source)
    require(plugin_zip(artifact, version) == source, "插件包与提交内容不一致")
    output = {wheel: wheel_from(files, wheel), plugin: artifact}
    output["SHA256SUMS"] = checksums(output)
    dist = ROOT / "dist"
    target = local_path(dist / version)
    dist.mkdir(exist_ok=True)
    if target.exists():
        require({p.name for p in target.iterdir()} == set(output)
                and all(same_artifact(target / k, v) for k, v in output.items()),
                "同版本目录已存在且内容不同，禁止覆盖")
    else:
        with TemporaryDirectory(prefix=".stage-", dir=dist) as stage:
            pending = Path(stage) / version
            pending.mkdir()
            for name, content in output.items():
                (pending / name).write_bytes(content)
            pending.rename(target)
    print(f"发布物已核验：dist/{version}/")
    print(output["SHA256SUMS"].decode(), end="")


if __name__ == "__main__":
    main()
