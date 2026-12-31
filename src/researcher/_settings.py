"""非敏感设置的合并、类型约束和凭据目的地址校验。"""

from __future__ import annotations

from copy import deepcopy
import json
import math
import re
from pathlib import PureWindowsPath
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from . import DATA_DIR
from ._private_files import absolute_path, home_path, read_text

# 只允许用户覆盖这些叶子字段。地址、密钥及内部控制项不接受用户 JSON 覆盖。
_FIELDS = {
    "search.arxiv.request_interval": "ARXIV_REQUEST_INTERVAL",
    "search.wanfang.collections": None,
    "search.wanfang.vector_collections": None,
    "search.wanfang.timeout": None,
    "search.wanfang.rows": None,
    "search.semantic_scholar.fields": "SEMANTIC_SCHOLAR_FIELDS",
    "search.semantic_scholar.request_interval": "SEMANTIC_SCHOLAR_REQUEST_INTERVAL",
    "summarize.model": None,
    "summarize.max_tokens": None,
    "summarize.thinking_enabled": None,
    "summarize.timeout": "SUMMARIZE_TIMEOUT",
    "manage.wiki_root": "WIKI_ROOT",
    "manage.validation.forbidden_root_items": "VALIDATION_FORBIDDEN_ROOT_ITEMS",
    "manage.zotero.library_type": "ZOTERO_LIBRARY_TYPE",
    "manage.zotero.pull_excluded_parent_titles": "ZOTERO_PULL_EXCLUDED_PARENT_TITLES",
}
SETTING_NAMES = {name for name in _FIELDS.values() if name} | {"SUMMARIZE_API_BASE", "ZOTERO_WEB_API_URL"}


def _unique_keys(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("config.json 不允许重复字段")
    return result


# 只保留包内公开配置。每次读取用户设置时创建独立副本，凭据不进入默认值。
DEFAULTS = json.loads((DATA_DIR / "config.json").read_text(encoding="utf-8"), object_pairs_hook=_unique_keys)


def _merge(target: dict, user: dict, prefix: str = "", *, skip: tuple[str, ...] = ()) -> None:
    if not isinstance(user, dict):
        raise ValueError("config.json 须使用 JSON 对象")
    for key, value in user.items():
        path = prefix + key
        if key not in target or "." in key:
            raise ValueError("config.json 含不支持的字段")
        if path in _FIELDS:
            # 未启用的偏好可以暂缺有效取值，仍须保留标量或字符串列表的结构。
            if path.startswith(skip):
                if isinstance(target[key], list):
                    if isinstance(value, list) and all(isinstance(item, str) for item in value):
                        continue
                elif not isinstance(value, (dict, list)):
                    continue
            target[key] = _checked(path, value, target[key])
        elif isinstance(target[key], dict) and any(k.startswith(path + ".") for k in _FIELDS):
            _merge(target[key], value, path + ".", skip=skip)
        else:
            raise ValueError("用户 config.json 不允许设置凭据或服务地址")


def _checked(path: str, value, default):
    valid = type(value) is type(default)
    if isinstance(default, float):
        valid = type(value) in (int, float) and 0 <= value < math.inf
        if valid:
            value = float(value)
    elif type(default) is int:
        valid = valid and value > 0 and (not path.endswith(".rows") or value <= 50)
    elif isinstance(default, str):
        valid = valid and bool(value.strip()) and not any(ord(c) < 32 for c in value)
        if path.endswith(".library_type"):
            valid = valid and value in {"users", "groups"}
    elif isinstance(default, list):
        valid = valid and all(isinstance(item, str) and item.strip() for item in value)
        if path.startswith("search."):
            valid = valid and bool(value)
        if path.endswith(".forbidden_root_items"):
            valid = valid and all(
                item not in {".", ".."} and not item.endswith((" ", "."))
                and not re.search(r"[/\\:\x00-\x1f]", item) and not PureWindowsPath(item).is_reserved()
                for item in value
            )
    if not valid:
        raise ValueError(f"config.json 的 {path} 设置无效")
    return value


def _from_env(path: str, raw: str, default):
    if isinstance(default, list):
        value = [part.strip() for part in raw.split(",") if part.strip()]
    elif type(default) in (int, float):
        try:
            value = type(default)(raw)
        except ValueError:
            raise ValueError(f"{_FIELDS[path]} 须为有效数字") from None
    else:
        value = raw
    return _checked(path, value, default)


def _endpoint(raw: str, name: str, *, folder: bool = False) -> str:
    """拒绝用户信息、查询、片段、无效端口、路径逃逸及解析歧义。"""
    try:
        address = urlsplit(raw)
        path = unquote(address.path, errors="strict").rstrip("/")
        invalid = (
            address.scheme != "https" or not address.hostname or address.username is not None
            or address.port == 0 or address.netloc.endswith(":") or "%" in address.netloc
            or "?" in raw or "#" in raw or "\\" in raw or "\\" in path
            or any(ord(c) < 32 or ord(c) == 127 for c in raw + path)
            or any(c.isspace() for c in address.netloc)
            or re.search(r"%(?![\da-fA-F]{2})|%2[fF]|%5[cC]", address.path)
            or any(part in {".", ".."} for part in path.split("/"))
            or (folder and not path.strip("/"))
        )
    except (ValueError, UnicodeError):
        invalid = True
    if invalid:
        raise ValueError(f"{name} 须为有效的 HTTPS 服务地址")
    return urlunsplit(("https", address.netloc, quote(path, safe="/"), "", ""))


def build_settings(env: dict[str, str], origins: dict[str, str], *, services: set[str] | None = None) -> dict:
    # 配置状态和迁移检查所有服务，业务命令只验证此次使用的设置。
    if services is None:
        services = {"search", "summarize", "zotero", "webdav"}
    skip = tuple(
        prefix for name, prefix in (("search", "search."), ("summarize", "summarize."), ("zotero", "manage.zotero."))
        if name not in services
    )
    values = deepcopy(DEFAULTS)
    user = read_text(home_path() / "config.json")
    if user is not None:
        try:
            _merge(values, json.loads(user, object_pairs_hook=_unique_keys), skip=skip)
        except (json.JSONDecodeError, RecursionError):
            raise ValueError("用户 config.json 的 JSON 格式无效") from None
    for field, name in _FIELDS.items():
        if field.startswith(skip):
            continue
        keys = field.split(".")
        block = values
        for key in keys[:-1]:
            block = block[key]
        default = block[keys[-1]]
        if name and name in env:
            block[keys[-1]] = _from_env(field, env[name], default)
        else:
            _checked(field, default, default)
    search, summarize, manage = values["search"], values["summarize"], values["manage"]
    search["wanfang"]["app_key"] = env.get("WFDATA_APP_KEY", "").strip()
    search["semantic_scholar"]["api_key"] = env.get("SEMANTIC_SCHOLAR_API_KEY", "").strip()
    summarize["api_key"] = env.get("SUMMARIZE_API_KEY", "").strip()
    manage["wiki_root"] = str(absolute_path(manage["wiki_root"], "manage.wiki_root"))
    zotero = manage["zotero"]
    zotero["api_key"] = env.get("ZOTERO_API_KEY", "").strip()
    zotero["library_id"] = env.get("ZOTERO_USER_ID", "").strip()
    webdav = manage["webdav"]
    fields = ("RESEARCHER_WEBDAV_URL", "RESEARCHER_WEBDAV_USER", "RESEARCHER_WEBDAV_PASSWORD")
    url, user, password = (env.get(name, "") for name in fields)
    webdav.update(username=user.strip(), password=password)
    if "summarize" in services:
        default_api = summarize["api_base"]
        summarize["api_base"] = _endpoint(env.get("SUMMARIZE_API_BASE", default_api), "SUMMARIZE_API_BASE")
        if (summarize["api_base"] != default_api and summarize["api_key"]
                and origins.get("SUMMARIZE_API_BASE") != origins.get("SUMMARIZE_API_KEY")):
            raise ValueError("SUMMARIZE_API_BASE 和 SUMMARIZE_API_KEY 须来自同一配置源")

    if "zotero" in services and env.get("ZOTERO_WEB_API_URL", zotero["web_api_url"]).rstrip("/") != zotero["web_api_url"]:
        raise ValueError("ZOTERO_WEB_API_URL 仅支持官方 Zotero API")
    if "webdav" not in services:
        # 未选用的私有值只用于输出脱敏。
        webdav["url"] = url
        return values
    if url or user or password:
        if not (url and user.strip() and password) or len({origins.get(name) for name in fields}) > 1:
            raise ValueError("RESEARCHER_WEBDAV_URL、RESEARCHER_WEBDAV_USER 和 RESEARCHER_WEBDAV_PASSWORD 须在同一配置源中提供")
        webdav["url"] = _endpoint(url, "RESEARCHER_WEBDAV_URL", folder=True)
        webdav["provider"] = "koofr" if urlsplit(webdav["url"]).hostname == "app.koofr.net" else "webdav"
    return values
