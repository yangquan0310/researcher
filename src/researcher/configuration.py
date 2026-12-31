"""Researcher 环境选择、只读状态与受控迁移。"""

from __future__ import annotations

import os
from pathlib import Path

from ._private_files import absolute_path, check_home, create_private_file, home_path, read_text
from ._settings import DEFAULTS, SETTING_NAMES, build_settings

PRIVATE_NAMES = (
    "WFDATA_APP_KEY", "SEMANTIC_SCHOLAR_API_KEY", "SUMMARIZE_API_KEY",
    "ZOTERO_USER_ID", "ZOTERO_API_KEY",
    "RESEARCHER_WEBDAV_URL", "RESEARCHER_WEBDAV_USER", "RESEARCHER_WEBDAV_PASSWORD",
)
_KNOWN = set(PRIVATE_NAMES) | SETTING_NAMES
_TARGET = "~/.researcher/.env"


def _parse_env(content: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.removeprefix("export ").partition("=")
        key = key.strip()
        if key not in _KNOWN:
            # 旧宿主环境中可能有其他工具的私有值。
            continue
        if not sep:
            raise ValueError(f"{key} 缺少等号")
        value = value.strip()
        if value.startswith(("'", '"')):
            if len(value) < 2 or value[-1] != value[0]:
                raise ValueError(f"{key} 的引号未闭合")
            value = value[1:-1]
        if key in fields and fields[key] != value:
            raise ValueError(f"{key} 在同一文件中存在不同值")
        fields[key] = value
    return fields


def _sources(path: str | Path | None = None, *, migrate: bool = False) -> dict[str, dict]:
    explicit = str(path) if path is not None else os.environ.get("RESEARCHER_ENV")
    if explicit is not None:
        selected = absolute_path(explicit, "RESEARCHER_ENV")
        return {"RESEARCHER_ENV": _parse_env(read_text(selected, required=True))}
    if not migrate:
        private = read_text(home_path() / ".env")
        if private is not None:
            return {_TARGET: _parse_env(private)}
    sources = {}
    for name in ("~/.agents/skills/researcher/.env", "~/.codex/.env"):
        text = read_text(Path.home() / name[2:])
        if text is not None:
            sources[name] = _parse_env(text)
    return sources


def _combine(sources: dict[str, dict]) -> tuple[dict, dict]:
    values, origins = {}, {}
    for source, fields in sources.items():
        for key, value in fields.items():
            if key not in values:
                values[key], origins[key] = value, source
    return values, origins


def load_local_env(path: str | Path | None = None) -> dict[str, str]:
    """兼容旧导入名，返回进程尚未提供的 Researcher 字段，不修改进程。"""
    values, _ = _combine(_sources(path))
    return {key: value for key, value in values.items() if key not in os.environ}


def _effective(
    path: str | Path | None = None, *, services: set[str] | None = None, remote_url: str | None = None,
):
    files = _sources(path)
    process = {key: os.environ[key] for key in _KNOWN if key in os.environ}
    values, origins = _combine({"process": process, **files})
    if remote_url and services is not None:
        from .download import within_directory

        # 同一快照内先判定目录，再核验该目录的凭据及来源。
        base_url = values.get("RESEARCHER_WEBDAV_URL") or DEFAULTS["manage"]["webdav"]["url"]
        if within_directory(remote_url, base_url):
            services = services | {"webdav"}
    return build_settings(values, origins, services=services), values, origins, list(files)


def config(
    path: str | Path | None = None, *, services: set[str] | None = None, remote_url: str | None = None,
) -> dict:
    """读取一次配置快照。基础命令保留全部私有值用于输出脱敏。"""
    settings, _, _, _ = _effective(path, services=services, remote_url=remote_url)
    return settings


def _migrate(write: bool) -> dict:
    sources = _sources(migrate=True)
    target = read_text(home_path() / ".env")
    existing = _parse_env(target) if target is not None else {}
    conflicts, items, selected = [], [], {}
    for key in PRIVATE_NAMES:
        present = {label: data[key] for label, data in sources.items() if key in data}
        if not any(present.values()):
            continue
        value = next(iter(present.values()))
        if len(set(present.values())) > 1:
            reason = "source-conflict"
        elif target is not None and existing.get(key) != value:
            reason = "target-conflict"
        else:
            reason = None
        if reason:
            conflicts.append({"name": key, "code": reason})
        items.append({"name": key, "sources": list(present), "present": key in existing})
        selected[key] = value

    written = 0
    if not conflicts:
        # 即使只迁移部分字段，也要先确认原目的地址及凭据组合，再检查目标快照。
        values, origins = _combine(sources)
        original = build_settings(values, origins)
        pending = existing if target is not None else selected
        candidate = build_settings(pending, dict.fromkeys(pending, _TARGET))
        if ("SUMMARIZE_API_KEY" in selected
                and original["summarize"]["api_base"] != candidate["summarize"]["api_base"]):
            raise ValueError("迁移将改变摘要服务地址，请保留显式 RESEARCHER_ENV")
        if selected and original["manage"]["zotero"]["library_type"] != candidate["manage"]["zotero"]["library_type"]:
            raise ValueError("迁移将改变 Zotero 库类型，请先在 config.json 中保留 manage.zotero.library_type")
        if selected and Path(original["manage"]["wiki_root"]) != Path(candidate["manage"]["wiki_root"]):
            raise ValueError("迁移将改变 wiki 目录，请先在 config.json 中保留 manage.wiki_root")
        if write and selected and target is None:
            content = "".join(f'{key}="{value}"\n' for key, value in selected.items())
            if _parse_env(content) != selected:
                raise ValueError("迁移值不能无损保存")
            create_private_file(".env", content)
            written = len(selected)
    return {
        "success": not conflicts,
        "sources": list(sources),
        "target": _TARGET,
        "items": items,
        "conflicts": conflicts,
        "stats": {"selected": len(selected), "written": written, "conflicts": len(conflicts)},
        "errors": [{"code": "migration-conflict", "message": "迁移存在冲突，未写入配置"}] if conflicts else [],
    }


def configure(action: str, *, write: bool = False) -> dict:
    exists = check_home()
    if action == "migrate":
        return _migrate(write)
    _, values, origins, files = _effective()
    has_config = read_text(home_path() / "config.json") is not None
    if action == "status":
        items = [{"name": key, "configured": bool(values.get(key)), "source": origins.get(key)}
                 for key in PRIVATE_NAMES]
        return {
            "success": True, "sources": files, "items": items,
            "stats": {
                "home_exists": exists, "config_exists": has_config,
                "configured": sum(item["configured"] for item in items),
            },
        }
    if action != "init":
        raise ValueError("未知配置操作")
    if write and not has_config:
        create_private_file("config.json", "{}\n")
    return {
        "success": True, "target": "~/.researcher/config.json",
        "stats": {"home_exists": exists or write, "config_exists": has_config or write,
                  "created": write and not has_config},
        "items": [{"name": "config.json", "action": "keep" if has_config else "create"}],
    }
