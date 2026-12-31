"""构建、核验和安装共用的发布约束。仅依赖 Python 标准库。"""

from __future__ import annotations

import base64
import configparser
import csv
from email.parser import BytesParser
import hashlib
import io
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import xml.etree.ElementTree as ET
import zipfile

if __package__:
    from .check_public import ROOT, check_bytes, wiki_sources
else:
    from check_public import ROOT, check_bytes, wiki_sources

FILES = json.loads((ROOT / "tools/release-files.json").read_bytes())
PLUGIN_FILES = frozenset(FILES["plugin"])
PY_FILES = frozenset(FILES["python"])
PACKAGE_DATA = FILES["data"]
MARKET = ".agents/plugins/marketplace.json"
PLUGIN_DIR = "plugins/researcher"
MAX_SIZE = 5 * 1024 * 1024
ICON = "assets/researcher.svg"


def require(test: object, reason: str) -> None:
    if not test:
        raise ValueError(reason)


def local_path(path: Path) -> Path:
    """在访问文件前排除共享路径、目录跳转、链接和 Windows 目录联接。"""
    raw = str(path)
    require(not raw.startswith(("\\\\", "//")) and ".." not in path.parts
            and not PureWindowsPath(raw).drive.startswith("\\\\"), "只接受本机路径")
    absolute = path.expanduser().absolute()
    require(not str(absolute).startswith(("\\\\", "//")), "只接受本机路径")
    if os.name == "nt":
        import ctypes
        require(":" not in str(absolute)[2:] and ctypes.windll.kernel32.GetDriveTypeW(absolute.anchor) != 4,
                "禁止网络驱动器或备用数据流")
    for part in [*reversed(absolute.parents), absolute]:
        try:
            info = part.lstat()
        except FileNotFoundError:
            break
        tag = getattr(info, "st_reparse_tag", 0)
        require(not stat.S_ISLNK(info.st_mode) and not (tag & 0x20000000), "禁止链接和目录联接")
    return absolute


def versions(data: bytes) -> tuple[str, str]:
    meta = json.loads(data)
    version = meta["version"]
    match = re.fullmatch(r"(0\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))(?:-(alpha|beta)\.([1-9]\d*))?", version)
    require(match and (match[2] or "stable") == meta["channel"], "版本或通道无效")
    require(re.fullmatch(r"[a-f0-9]{40}", meta["source_commit"]), "源码提交号无效")
    python = match[1] + (match[2][0] + match[3] if match[2] else "")
    return version, python


def filenames(data: bytes) -> tuple[str, str]:
    version, python = versions(data)
    return f"researcher_workbench-{python}-py3-none-any.whl", f"researcher-{version}.zip"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_files(
    archive: bytes, expected: set[str] | frozenset[str], *, wiki_files: frozenset[str] = frozenset(),
) -> dict[str, bytes]:
    """先核对全部成员与大小，再读入内存。解包时只按清单中的路径写入。"""
    require(len(archive) <= 20 * MAX_SIZE, "发布文件超限")
    result = {}
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        members = z.infolist()
        require(len(members) == len(expected) and not z.comment, "包内文件数目或注释异常")
        require(sum(m.file_size for m in members) <= 10 * MAX_SIZE, "展开体积超限")
        for m in members:
            name = m.filename
            require(name == m.orig_filename and name in expected and name not in result, "包内存在非法或重复路径")
            require(stat.S_IFMT(m.external_attr >> 16) in (0, stat.S_IFREG)
                    and not m.is_dir() and not m.flag_bits & 1 and not m.comment and not m.extra
                    and m.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    and m.file_size <= MAX_SIZE, "包内成员类型或大小异常")
            data = z.read(m)
            problems = check_bytes(name, data, wiki_files=wiki_files)
            require(not problems, "\n".join(problems))
            result[name] = data
    return result


def check_market(data: bytes) -> dict:
    """公开市场只允许仓库中的单一插件，离线市场另行命名。"""
    def unique(pairs):
        fields = dict(pairs)
        require(len(fields) == len(pairs), "市场清单含重复字段")
        return fields

    market = json.loads(data, object_pairs_hook=unique)
    require(market == {
        "name": "researcher-plugins",
        "interface": {"displayName": "Researcher"},
        "plugins": [{
            "name": "researcher",
            "source": {"source": "local", "path": "./" + PLUGIN_DIR},
            "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
            "category": "Scientific Research",
        }],
    }, "公开市场清单与插件来源不符")
    return market


def plugin_source(source: dict[str, bytes]) -> dict[str, bytes]:
    return {name: source[f"{PLUGIN_DIR}/{name}"] for name in PLUGIN_FILES}


def check_plugin(files: dict[str, bytes], version: str) -> None:
    require(set(files) == PLUGIN_FILES, "插件文件与允许清单不一致")
    require(files["LICENSE"] == (ROOT / "LICENSE").read_bytes(), "插件许可与仓库不一致")
    manifest = json.loads(files["plugin.json"])
    prefix = "https://agent-plugins.org/schemas/1.0.0/"
    require(set(manifest) == {"$schema", "name", "version", "description", "keywords", "extensions"}
            and manifest["$schema"] == prefix + "plugin.schema.json"
            and manifest["name"] == "researcher" and manifest["version"] == version, "插件身份或版本无效")
    interface = manifest["extensions"]["com.openai"]["interface"]
    onboarding = "./skills/researcher-setup/SKILL.md"
    require(manifest["extensions"] == {"com.openai": {"interface": interface, "onboardingSkill": onboarding}}
            and interface["displayName"] == "Researcher"
            and interface["category"] == "Scientific Research"
            and interface["logo"] == interface["composerIcon"] == "./" + ICON
            and 0 < len(interface["shortDescription"]) <= 30
            and isinstance(interface["defaultPrompt"], list)
            and 1 <= len(interface["defaultPrompt"]) <= 3, "插件展示信息无效")
    legacy = {k: v for k, v in manifest.items() if k not in {"$schema", "extensions"}}
    legacy.update(skills="./skills/", mcpServers="./.mcp.json", interface=interface, onboardingSkill=onboarding)
    require(json.loads(files[".codex-plugin/plugin.json"]) == legacy, "兼容清单与插件不一致")
    server = {"command": "researcher-mcp", "args": []}
    require(json.loads(files["mcp.json"]) == {
        "$schema": prefix + "mcp.schema.json", "mcpServers": {"researcher": {"type": "stdio", **server}}
    } and json.loads(files[".mcp.json"]) == {"mcpServers": {"researcher": server}}, "MCP 启动命令不符")
    for name in ("researcher", "researcher-setup"):
        skill = files[f"skills/{name}/SKILL.md"].decode("utf-8")
        require(re.match(rf"^---\nname: {name}\ndescription: [^\n]+\n---\n", skill), "Skill 元数据无效")
    raw = files[ICON]
    require(b"<!" not in raw and b"<?" not in raw, "图标不能含文档声明或外部引用")
    icon = ET.fromstring(raw)
    ns = "{http://www.w3.org/2000/svg}"
    side = icon.get("width", "")
    require(icon.tag == ns + "svg" and side.isdecimal() and 48 <= int(side) <= 4096
            and side == icon.get("height") and icon.get("viewBox") == f"0 0 {side} {side}", "图标规格错误")
    attrs = {"width", "height", "viewBox", "x", "y", "rx", "cx", "cy", "r", "fill",
             "d", "stroke", "stroke-width", "stroke-linecap"}
    for node in icon.iter():
        require(node.tag in {ns + t for t in ("svg", "title", "path", "rect", "circle")}
                and set(node.attrib) <= attrs and all(re.fullmatch(r"[#a-zA-Z0-9 ,.-]+", v)
                for v in node.attrib.values()), "图标存在未允许的元素或属性")


def plugin_zip(data: bytes, version: str) -> dict[str, bytes]:
    files = read_files(data, PLUGIN_FILES)
    check_plugin(files, version)
    return files


def check_wheel(data: bytes, version_file: bytes, source: dict[str, bytes] | None = None) -> None:
    version, ver = versions(version_file)
    dist = f"researcher_workbench-{ver}.dist-info/"
    mapping = {k: k.removeprefix("src/") for k in PY_FILES} | PACKAGE_DATA
    metadata = {dist + n for n in ("METADATA", "WHEEL", "entry_points.txt", "RECORD", "licenses/LICENSE")}
    wiki_files = frozenset(name.removeprefix("src/") for name in wiki_sources(FILES))
    files = read_files(data, set(mapping.values()) | metadata, wiki_files=wiki_files)
    require(files["researcher/VERSION.json"] == version_file, "wheel 中的版本记录不符")
    if source is not None:
        require(all(files[dest] == source[src] for src, dest in mapping.items()), "wheel 与提交内容不符")
    meta = BytesParser().parsebytes(files[dist + "METADATA"])
    require(meta.get_all("License-Expression") == ["MIT"] and meta.get_all("License-File") == ["LICENSE"]
            and files[dist + "licenses/LICENSE"] == (ROOT / "LICENSE").read_bytes(),
            "wheel 的许可声明或全文与仓库不一致")
    require(meta["Name"] == "researcher-workbench" and meta["Version"] in (version, ver)
            and meta["Provides-Extra"] == "mcp", "wheel 程序名、版本或扩展依赖不符")
    entries = configparser.ConfigParser()
    entries.read_string(files[dist + "entry_points.txt"].decode("utf-8"))
    require(entries.sections() == ["console_scripts"] and dict(entries["console_scripts"]) == {
        "researcher": "researcher.main:main", "researcher-mcp": "researcher.mcp_server:main"
    }, "控制台入口错误")
    record = dist + "RECORD"
    rows = list(csv.reader(io.StringIO(files[record].decode("utf-8"))))
    require(len(rows) == len(files) and {r[0] for r in rows} == set(files), "wheel 文件记录不完整")
    for name, checksum, size in rows:
        hashed = base64.urlsafe_b64encode(hashlib.sha256(files[name]).digest()).rstrip(b"=").decode()
        expected = ("", "") if name == record else ("sha256=" + hashed, str(len(files[name])))
        require((checksum, size) == expected, "wheel 文件散列校验失败")


def checksums(files: dict[str, bytes]) -> bytes:
    return "".join(f"{digest(files[name])}  {name}\n" for name in sorted(files)).encode("ascii")


def verified_release(folder: Path) -> tuple[bytes, dict[str, bytes]]:
    folder = local_path(folder)
    version_file = (ROOT / "src/VERSION.json").read_bytes()
    version, _ = versions(version_file)
    wheel, archive = filenames(version_file)
    for name in (wheel, archive, "SHA256SUMS"):
        path = local_path(folder / name)
        require(path.is_file() and path.stat().st_nlink == 1 and path.stat().st_size <= 20 * MAX_SIZE,
                "缺少发布文件，或发布文件类型、大小错误")
    files = {name: (folder / name).read_bytes() for name in (wheel, archive)}
    require(checksums(files) == (folder / "SHA256SUMS").read_bytes(), "发布物校验和不匹配")
    check_wheel(files[wheel], version_file)
    return files[wheel], plugin_zip(files[archive], version)
