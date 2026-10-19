"""common.py - 跨模块共享工具

- config(path)           加载 .env 并生成模块配置
- frontmatter(content)   拆 (metadata, body)
- field(content, key)    提取单字段

WIKI_* 路径常量：所有模块共享 wiki 后端路径。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import yaml


# ─── 路径常量 ────────────────────────────────────────

WIKI_ROOT = Path(os.environ.get("WIKI_ROOT", str(Path.home() / ".agents" / "wiki"))).expanduser()
WIKI_SOURCES = WIKI_ROOT / "sources"
WIKI_SYNTHESES = WIKI_ROOT / "syntheses"
WIKI_CONCEPTS = WIKI_ROOT / "concepts"
WIKI_REPORTS = WIKI_ROOT / "reports"
WIKI_RAW_PAPERS = WIKI_ROOT / "raw" / "papers"
_SKILL_ROOT = Path(__file__).resolve().parent.parent


def ensure_wiki_dirs():
    """确保 wiki 所有目录存在"""
    raw_root = WIKI_ROOT / "raw"
    for d in [
        WIKI_SOURCES, WIKI_SYNTHESES, WIKI_CONCEPTS, WIKI_REPORTS,
        WIKI_RAW_PAPERS, raw_root / "articles", raw_root / "books",
        raw_root / "notes", raw_root / "assets",
    ]:
        d.mkdir(parents=True, exist_ok=True)


# ─── config ──────────────────────────────────────────

def load_local_env(path: str | None = None) -> dict[str, str]:
    """加载本地配置且不输出敏感值，进程环境变量始终优先。"""
    loaded: dict[str, str] = {}
    configured = os.environ.get("RESEARCHER_ENV")
    explicit = bool(path or configured)
    if path:
        paths = [Path(path).expanduser()]
    else:
        paths = [Path(configured).expanduser()] if configured else [
            _SKILL_ROOT / ".env",
            Path.home() / ".codex" / ".env",
        ]
    for env_path in paths:
        if not env_path.exists():
            if explicit:
                raise FileNotFoundError(f"researcher env not found: {env_path}")
            continue
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            raw = line.strip()
            if not raw or raw.startswith("#") or "=" not in raw:
                continue
            key, value = raw.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and value and key not in os.environ:
                os.environ[key] = value
                loaded[key] = value
    return loaded


def _number(name: str, default: float | int, cast):
    value = os.environ.get(name)
    return cast(value) if value else default


def _list(name: str, default: list[str]) -> list[str]:
    value = os.environ.get(name)
    return [part.strip() for part in value.split(",") if part.strip()] if value is not None else default


def _boolean(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    if value.lower() in {"true", "1", "yes", "on"}:
        return True
    if value.lower() in {"false", "0", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false")


def config(path: str | Path | None = None) -> dict:
    """从进程环境与本地 .env 生成业务模块使用的嵌套配置。"""
    load_local_env(str(path) if path else None)
    home = Path.home()
    wiki_root = os.environ.get("WIKI_ROOT") or str(home / ".agents" / "wiki")
    return {
        "wiki_root": wiki_root,
        "semantic_scholar": {
            "request_interval": _number("SEMANTIC_SCHOLAR_REQUEST_INTERVAL", 0.5, float),
            "fields": os.environ.get("SEMANTIC_SCHOLAR_FIELDS", "paperId,authors,year,title,venue,citationCount,journal,externalIds,url,abstract"),
            "api_key": os.environ.get("SEMANTIC_SCHOLAR_API_KEY", ""),
        },
        "arxiv": {"request_interval": _number("ARXIV_REQUEST_INTERVAL", 3.0, float)},
        "google_scholar": {
            "request_interval": _number("GOOGLE_SCHOLAR_REQUEST_INTERVAL", 3.0, float),
            "hl": os.environ.get("GOOGLE_SCHOLAR_HL", "zh-CN"),
        },
        "validation": {"forbidden_root_items": _list("VALIDATION_FORBIDDEN_ROOT_ITEMS", [])},
        "backup": {
            "enabled": _boolean("BACKUP_ENABLED", True),
            "path": os.environ.get("BACKUP_PATH", "reports/researcher-wiki-backup-latest.zip"),
            "exclude": _list("BACKUP_EXCLUDE", ["raw/assets"]),
        },
        "webdav": {
            "provider": os.environ.get("WEBDAV_PROVIDER", "jianguoyun"),
            "url": os.environ.get("WEBDAV_URL", "https://dav.jianguoyun.com/dav/"),
            "username": os.environ.get("JIANGUOYUN_USER", ""),
            "password": os.environ.get("JIANGUOYUN_PASSWORD", ""),
            "zotero_path": os.environ.get("WEBDAV_ZOTERO_PATH", "zotero"),
        },
        "deepseek": {
            "api_base": os.environ.get("DEEPSEEK_API_BASE", "https://api.deepseek.com"),
            "model": os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
            "api_key": os.environ.get("DEEPSEEK_API_KEY", ""),
            "timeout": _number("DEEPSEEK_TIMEOUT", 60, int),
        },
        "zotero": {
            "web_api_url": os.environ.get("ZOTERO_WEB_API_URL", "https://api.zotero.org"),
            "library_type": os.environ.get("ZOTERO_LIBRARY_TYPE", "users"),
            "library_id": os.environ.get("ZOTERO_USER_ID", ""),
            "api_key": os.environ.get("ZOTERO_API_KEY", ""),
            "pull_excluded_parent_titles": _list("ZOTERO_PULL_EXCLUDED_PARENT_TITLES", ["Addon Item"]),
        },
    }


# ─── frontmatter ─────────────────────────────────────

_FRONT_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)", re.DOTALL)


def frontmatter(content: str) -> tuple[dict, str]:
    """解析 wiki 文件的 YAML frontmatter。

    Args:
        content: 文件全文（含 --- 包裹的 frontmatter + body）

    Returns:
        (metadata dict, body markdown 字符串)

    Note:
        - 使用安全 YAML 解析，支持嵌套列表与对象
        - YAML 格式错误时返回空元数据，避免把不完整字段当作可信信息
        - 没有 frontmatter 时返回 ({}, content)
    """
    m = _FRONT_RE.match(content)
    if not m:
        return {}, content
    yaml_text = m.group(1)
    body = m.group(2)
    try:
        metadata = yaml.safe_load(yaml_text) or {}
    except yaml.YAMLError:
        metadata = {}
    return metadata if isinstance(metadata, dict) else {}, body


def field(content: str, key: str) -> str | None:
    """便捷函数：从 frontmatter 提取单字段。

    Args:
        content: 文件全文
        key: 字段名（如 "id" / "zotero_item_key"）

    Returns:
        字段值（字符串），未找到返回 None
    """
    metadata, _ = frontmatter(content)
    return metadata.get(key)
