#!/usr/bin/env python3
"""researcher CLI."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime

from researcher import __version__
from researcher._redaction import redact
from researcher._settings import DEFAULTS
from researcher.configuration import config, configure
from researcher.paths import checked_wiki_root, wiki_root


_LOCAL_COMMANDS = {"init", "write", "query", "validate", "lint", "list", "get", "filter", "stats"}


class _UsageError(Exception):
    pass


class _HelpText(Exception):
    pass


class JsonArgumentParser(argparse.ArgumentParser):
    """参数解析不操作进程输出，也不终止调用方。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message: str) -> None:
        # argparse 的默认错误可能包含用户误粘贴的密钥和完整路径。
        options = [opt for opt in self._option_string_actions if opt.startswith("--") and opt in message]
        hint = "、".join(options)
        raise _UsageError(f"命令参数无效，请检查 {hint}" if hint else "命令参数无效，请使用 --help 查看用法")

    def _print_message(self, message, file=None):
        raise _HelpText(message)

    def exit(self, status=0, message=None):
        if not status:
            raise _HelpText(message or "")
        raise _UsageError("命令参数无效")


def _envelope(action: str, scope: str, *, dry_run=False) -> dict:
    return {
        "schema_version": "1.0", "success": True, "action": action,
        "dry_run": dry_run, "snapshot_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "scope": scope, "consistent": None, "stats": {}, "items": [], "conflicts": [],
        "errors": [], "report_path": None,
    }


def cmd_search(args, cfg):
    from researcher.search import SearchManager
    mgr = SearchManager(cfg)
    kwargs = {
        "keyword": args.keyword,
        "year_min": args.year_min,
        "year_max": args.year_max,
    }
    if args.source is not None:
        kwargs["source"] = args.source
    elif args.sources is not None:
        kwargs["sources"] = [name.strip() for name in args.sources.split(",")]
    if args.limit is not None:
        if args.limit < 1:
            raise ValueError("结果数须为正整数")
        kwargs["limit"] = args.limit
    if args.year_min is not None and args.year_max is not None and args.year_min > args.year_max:
        raise ValueError("起始年份不能晚于结束年份")
    if args.keyword is not None and not args.keyword.strip():
        raise ValueError("关键词不能为空")
    if args.source != "wanfang":
        if args.vector or any(v is not None for v in (args.doc_id, args.collection, args.collections, args.start)):
            raise ValueError("万方专用参数需要 --source wanfang")
    elif args.doc_id is not None:
        if not args.doc_id.strip() or not args.collection or args.vector or any(
            v is not None for v in (args.collections, args.start, args.year_min, args.year_max)
        ):
            raise ValueError("万方详情请同时指定 --collection 和 --doc-id，不可与检索条件混用")
        kwargs.update(doc_id=args.doc_id.strip(), collection=args.collection.strip())
    else:
        if args.collection is not None:
            raise ValueError("--collection 仅用于详情，检索请用 --collections")
        if args.vector and any(v is not None for v in (args.start, args.year_min, args.year_max)):
            raise ValueError("万方语义检索不支持起始位置和年份筛选")
        if args.collections is not None:
            kwargs["collections"] = [name.strip() for name in args.collections.split(",")]
        if args.start is not None:
            kwargs["start"] = args.start
        kwargs["vector"] = args.vector
    return mgr.search(**kwargs)


def _services(args) -> set[str]:
    if args.module == "search":
        return {"search"}
    if args.manage_cmd in _LOCAL_COMMANDS:
        return set()
    if args.manage_cmd in {"upload", "download"}:
        if args.attachment_key is not None:
            return {"zotero", "webdav"}
        # URL 下载按配置快照中的 WebDAV 目录判定是否启用认证。
        return {"webdav"} if args.manage_cmd == "upload" else set()
    if args.manage_cmd == "summarize":
        return {"zotero", "summarize"}
    return {"zotero"}


def _transfer(args, cfg):
    manage = cfg.get("manage", cfg)
    dav_cfg = manage.get("webdav", DEFAULTS["manage"]["webdav"])
    if args.manage_cmd == "download" and args.attachment_key is None:
        from researcher.download import download_url, public_opener, within_directory

        base_url = dav_cfg.get("url") or DEFAULTS["manage"]["webdav"]["url"]
        if within_directory(args.remote_url, base_url):
            from researcher.extensions.webdav import WebDAV

            opener = WebDAV(dav_cfg).auth_opener(args.remote_url)
            if opener is None:
                raise ValueError("WebDAV 下载地址与配置目录不符")
        else:
            opener = public_opener(base_url)
        return download_url(
            wiki_root(cfg), args.remote_url, args.target_path, timeout=DEFAULTS["manage"]["transfer_timeout"],
            opener=opener, referer=args.referer, expected_title=args.expected_title,
        )

    from researcher.extensions.webdav import WebDAV

    dav = WebDAV(dav_cfg)
    if args.attachment_key is None:
        if args.attachment_filename:
            return {"success": False, "error": "attachment_filename requires attachment_key"}
        return dav.upload(args.file_path, args.remote_path, dry_run=args.dry_run)

    from researcher.extensions.zotero.attachments import ZoteroAttachments
    from researcher.extensions.zotero.client import ZoteroClient

    attachments = ZoteroAttachments(wiki_root(cfg), ZoteroClient(manage.get("zotero", {})), dav)
    if args.manage_cmd == "upload":
        if args.remote_path:
            return {"success": False, "error": "remote_path cannot be combined with attachment_key"}
        return attachments.upload(
            args.file_path, args.attachment_key, attachment_filename=args.attachment_filename,
            yes=args.yes, dry_run=args.dry_run,
        )
    if args.referer is not None:
        return {"success": False, "error": "referer can only be used with remote_url"}
    return attachments.download(args.attachment_key, args.target_path, expected_title=args.expected_title)


def cmd_manage(args, cfg):
    if args.manage_cmd in _LOCAL_COMMANDS:
        from researcher.wiki import initialize, notes, query, validation

        root = wiki_root(cfg)
        if args.manage_cmd in {"init", "validate"}:
            settings = cfg.get("manage", cfg).get("validation", {})
            forbidden = tuple(settings.get(
                "forbidden_root_items", DEFAULTS["manage"]["validation"]["forbidden_root_items"],
            ))
            if args.manage_cmd == "init":
                if args.path is not None:
                    root = checked_wiki_root(args.path)
                return initialize.init(root, yes=args.yes, forbidden=forbidden)
            return validation.validate(root, args.source_wiki, forbidden=forbidden)
        if args.manage_cmd == "write":
            return notes.write(root, args.path, args.content, yes=args.yes)
        if args.manage_cmd == "query":
            return query.query_notes(root, path=args.path, keyword=args.keyword, limit=args.limit)
        if args.manage_cmd == "lint":
            return validation.lint(root, args.path)
        if args.manage_cmd == "get":
            return query.get(root, args.source_id)
        if args.manage_cmd == "stats":
            return {"success": True, "stats": query.stats(root)}
        if args.manage_cmd == "list":
            sources = query.list_sources(root)
        else:
            conditions = {}
            if args.has_zotero_key is not None:
                conditions["has_zotero_key"] = args.has_zotero_key
            if args.has_doi is not None:
                conditions["has_doi"] = args.has_doi
            if args.page_type:
                conditions["pageType"] = args.page_type
            sources = query.filter_sources(root, conditions)
        return {"success": True, "count": len(sources), "sources": sources}

    if args.manage_cmd in {"upload", "download"}:
        return _transfer(args, cfg)
    if args.manage_cmd == "summarize":
        from researcher.extensions.summarize import Summarizer
        return Summarizer(cfg).summarize(args.item_key, abstract=args.abstract)

    from researcher.extensions.zotero.client import ZoteroClient
    from researcher.extensions.zotero.items import ZoteroItems

    client = ZoteroClient(cfg.get("manage", cfg).get("zotero", {}))
    items = ZoteroItems(wiki_root(cfg), client)
    if args.manage_cmd == "add":
        return items.add(
            item_key=args.item_key,
            slug=args.slug,
            title=args.title,
            note_title=args.note_title,
            fulltext=not args.no_fulltext,
            overwrite=args.overwrite,
            dry_run=args.dry_run,
        )
    if args.manage_cmd == "reparent":
        return items.reparent(
            args.attachment_key,
            args.from_parent_item_key,
            args.parent_item_key,
            dry_run=args.dry_run or not args.yes,
            yes=args.yes,
        )
    if args.manage_cmd == "detach":
        return items.detach(
            args.attachment_key,
            args.from_parent_item_key,
            dry_run=args.dry_run or not args.yes,
            yes=args.yes,
        )

    from researcher.extensions.zotero.bindings import Bindings

    bindings = Bindings(items)
    if args.manage_cmd in {"pull", "push"}:
        from researcher.extensions.zotero.property_sync import ItemPropertySync

        sync = ItemPropertySync(bindings)
        if args.manage_cmd == "pull":
            return sync.pull(
                source_file=args.source_file,
                item_key=args.item_key,
                dry_run=args.dry_run or not args.yes,
                yes=args.yes,
            )
        return sync.push(
            source_file=args.source_file,
            item_key=args.item_key,
            yes=args.yes,
            dry_run=args.dry_run or not args.yes,
            clear_fields=args.clear_field,
            replace_issn=args.replace_issn,
        )
    if args.manage_cmd == "audit":
        return bindings.audit(args.scope, args.collection_key, args.report, paths=args.path, item_keys=args.item_key, detailed=args.details)
    if args.manage_cmd == "remove":
        return items.remove(
            args.keep_item_key, args.remove_item_key, dry_run=args.dry_run or not args.yes,
            yes=args.yes, bindings=bindings,
        )
    if args.manage_cmd == "merge":
        return items.merge(
            args.keep_item_key,
            args.remove_item_key,
            prefer_keep_fields=args.prefer_keep_field,
            prefer_remove_fields=args.prefer_remove_field,
            dry_run=args.dry_run or not args.yes,
            yes=args.yes,
            bindings=bindings,
        )
    if args.manage_cmd == "backfill":
        return bindings.backfill(args.scope, args.collection_key, args.from_report, args.dry_run or not args.yes, args.yes)
    if args.manage_cmd == "publish":
        return items.publish(
            args.source_file, args.ris, args.bibtex, args.dry_run or not args.yes, args.yes,
            bindings=bindings,
        )
    if args.manage_cmd == "bind":
        return bindings.bind(args.source_file, args.item_key, args.dry_run or not args.yes, args.yes)
    if args.manage_cmd == "refresh":
        return bindings.refresh(args.source_file, args.item_key, args.from_report, args.dry_run or not args.yes, args.yes)
    if args.manage_cmd == "tag":
        return bindings.tag(args.from_report, args.dry_run or not args.yes, args.yes)
    return {"success": False, "error": f"unknown manage command: {args.manage_cmd}"}


def build_parser() -> argparse.ArgumentParser:
    parser = JsonArgumentParser(prog="researcher", description="researcher CLI")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="module", required=True, parser_class=JsonArgumentParser)

    p = sub.add_parser("config", help="配置状态、初始化和迁移")
    commands = p.add_subparsers(dest="config_cmd", required=True, parser_class=JsonArgumentParser)
    commands.add_parser("status", help="只显示字段名和配置来源")
    for name, help_text in (("init", "初始化用户配置"), ("migrate", "复制旧配置中的 Researcher 凭据")):
        command = commands.add_parser(name, help=help_text)
        mode = command.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true", help="仅预览（默认）")
        mode.add_argument("--yes", action="store_true", help="明确确认写入")

    p = sub.add_parser("search", help="文献检索")
    query = p.add_mutually_exclusive_group(required=True)
    query.add_argument("--keyword", help="检索关键词或自然语言问题")
    query.add_argument("--doc-id", help="万方文献 ID，配合 --collection 查询详情")
    source = p.add_mutually_exclusive_group()
    source.add_argument("--source", choices=("wanfang", "semantic_scholar", "arxiv"))
    source.add_argument("--sources", help="多个来源，逗号分隔")
    p.add_argument("--collection", help="万方详情的单个资源库名")
    p.add_argument("--collections", help="万方检索的资源库名，逗号分隔")
    p.add_argument("--vector", action="store_true", help="万方全文语义检索")
    p.add_argument("--start", type=int, help="万方关键词检索偏移量，从 0 开始")
    p.add_argument("--limit", type=int, help="每个来源的结果数上限")
    p.add_argument("--year-min", type=int)
    p.add_argument("--year-max", type=int)
    p.set_defaults(handler=cmd_search)

    p = sub.add_parser("manage", help="wiki 工作台")
    sp = p.add_subparsers(dest="manage_cmd", required=True, parser_class=JsonArgumentParser)
    sp_init = sp.add_parser("init", help="预览或补齐 wiki 目录和操作指南")
    sp_init.add_argument("--path", help="仅为此次初始化指定本地目录")
    sp_write = sp.add_parser("write", help="预览或新建本地 Markdown 笔记")
    sp_write.add_argument("--path", required=True, help="wiki 中的相对路径，例如 raw/notes/记录.md")
    sp_write.add_argument("--content", required=True, help="完整 Markdown，raw/notes/ 下也可直接提供正文")
    for command in (sp_init, sp_write):
        mode = command.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true", help="仅预览（默认）")
        mode.add_argument("--yes", action="store_true", help="确认创建缺失项，保留已有文件")
    sp_query = sp.add_parser("query", help="查询本地笔记的标题和正文，或读取指定页面")
    query = sp_query.add_mutually_exclusive_group(required=True)
    query.add_argument("--keyword", help="要查找的文本")
    query.add_argument("--path", help="要读取的 wiki 相对路径")
    sp_query.add_argument("--limit", type=int, help="关键词查询返回的最大页数")
    sp_validate = sp.add_parser("validate")
    sp_validate.add_argument("--source-wiki")
    sp_lint = sp.add_parser("lint")
    sp_lint.add_argument("--path", action="append", help="wiki 相对目录或 Markdown 文件；可重复，默认全量")
    sp.add_parser("list")
    sp_get = sp.add_parser("get")
    sp_get.add_argument("--source-id", required=True)
    sp_filter = sp.add_parser("filter")
    sp_filter.add_argument("--has-zotero-key", type=lambda v: v.lower() == "true")
    sp_filter.add_argument("--has-doi", type=lambda v: v.lower() == "true")
    sp_filter.add_argument("--page-type")
    sp.add_parser("stats")
    sp_add = sp.add_parser("add")
    sp_add.add_argument("--item-key", required=True)
    sp_add.add_argument("--slug")
    sp_add.add_argument("--title")
    sp_add.add_argument("--note-title")
    sp_add.add_argument("--no-fulltext", action="store_true")
    sp_add.add_argument("--overwrite", action="store_true")
    sp_add.add_argument("--dry-run", action="store_true")
    sp_pull = sp.add_parser("pull", help="从 Zotero 顶层 item 拉取属性到已绑定 source")
    sp_pull.add_argument("--source-file", help="sources/ 中已有的页面")
    sp_pull.add_argument("--item-key", help="已唯一绑定的 Zotero item key")
    sp_pull.add_argument("--dry-run", action="store_true")
    sp_pull.add_argument("--yes", action="store_true", help="确认将预览字段写入 source YAML")
    sp_push = sp.add_parser("push", help="从已绑定 source 更新 Zotero 顶层 item 属性")
    sp_push.add_argument("--source-file", help="sources/ 中已有的页面")
    sp_push.add_argument("--item-key", help="已唯一绑定的 Zotero item key")
    sp_push.add_argument("--clear-field", action="append", default=[], help="显式清除映射字段；填写 source YAML 字段名，可重复指定")
    sp_push.add_argument("--replace-issn", action="store_true", help="确认以 source 中完整 ISSN 列表替换 Zotero 多值 ISSN；先预览，再与 --yes 一起使用")
    sp_push.add_argument("--yes", action="store_true")
    sp_push.add_argument("--dry-run", action="store_true")
    sp_upload = sp.add_parser("upload", help="上传 PDF 等 WebDAV 附件")
    sp_upload.add_argument("--file-path", required=True)
    sp_upload.add_argument("--remote-path")
    sp_upload.add_argument("--attachment-key", help="已有 Zotero 存储型附件 key")
    sp_upload.add_argument("--attachment-filename", help="附件 key 模式下要写入 Zotero 与 WebDAV 的文件名")
    sp_upload.add_argument("--yes", action="store_true", help="确认覆盖已有 Zotero WebDAV 附件")
    sp_upload.add_argument("--dry-run", action="store_true")
    sp_download = sp.add_parser("download", help="下载 WebDAV 附件")
    download_source = sp_download.add_mutually_exclusive_group(required=True)
    download_source.add_argument("--remote-url")
    download_source.add_argument("--attachment-key", help="已有 Zotero 存储型附件 key")
    sp_download.add_argument("--target-path", required=True)
    sp_download.add_argument("--referer", help="远程 URL 模式下同源的 HTTPS 来源页 URL")
    sp_download.add_argument("--expected-title", help="写入前核对 PDF 前两页包含该题名")
    sp_summarize = sp.add_parser("summarize", help="读取 Zotero 条目并返回 DeepSeek 结构化摘要 JSON")
    sp_summarize.add_argument("--item-key", required=True, help="Zotero 顶层文献条目 key")
    sp_summarize.add_argument("--abstract", help="可选；覆盖 Zotero 中的 abstractNote")
    sp_audit = sp.add_parser("audit", help="审计 Zotero 条目与 source 页的双向绑定")
    sp_audit.add_argument("--scope", default="all")
    sp_audit.add_argument("--collection-key")
    sp_audit.add_argument("--report")
    sp_audit.add_argument("--path", action="append", help="sources/ 相对目录或文件；可重复")
    sp_audit.add_argument("--item-key", action="append", help="Zotero 顶层 item key；可重复")
    sp_audit.add_argument("--details", action="store_true", help="展开全库逐 source 绑定结果和可选 tag 提示")
    sp_audit.add_argument("--json", action="store_true", help="兼容选项；manage 默认输出 JSON")
    sp_remove = sp.add_parser("remove", help="安全删除与保留项完全重复的 Zotero 条目")
    sp_remove.add_argument("--keep-item-key", required=True)
    sp_remove.add_argument("--remove-item-key", required=True)
    sp_remove.add_argument("--dry-run", action="store_true")
    sp_remove.add_argument("--yes", action="store_true", help="确认删除待移除条目")
    sp_merge = sp.add_parser("merge", help="合并经强标识符确认的重复 Zotero 条目")
    sp_merge.add_argument("--keep-item-key", required=True)
    sp_merge.add_argument("--remove-item-key", required=True)
    sp_merge.add_argument("--prefer-keep-field", action="append", default=[], help="冲突字段采用保留项值；可重复指定")
    sp_merge.add_argument("--prefer-remove-field", action="append", default=[], help="冲突字段采用移除项值；可重复指定")
    sp_merge.add_argument("--dry-run", action="store_true")
    sp_merge.add_argument("--yes", action="store_true", help="确认合并保留项并删除重复项")
    sp_reparent = sp.add_parser("reparent", help="安全更改 Zotero 附件的父书目项")
    sp_reparent.add_argument("--attachment-key", required=True)
    sp_reparent.add_argument("--from-parent-item-key", required=True, help="附件当前父项 key，用于防止误改挂")
    sp_reparent.add_argument("--parent-item-key", required=True, help="目标顶层书目项 key")
    sp_reparent.add_argument("--dry-run", action="store_true")
    sp_reparent.add_argument("--yes", action="store_true", help="确认改挂附件")
    sp_detach = sp.add_parser("detach", help="将 Zotero 文件附件解除书目父项关系")
    sp_detach.add_argument("--attachment-key", required=True)
    sp_detach.add_argument("--from-parent-item-key", required=True, help="附件当前父项 key，用于防止误解绑")
    sp_detach.add_argument("--dry-run", action="store_true")
    sp_detach.add_argument("--yes", action="store_true", help="确认解除附件父项关系")
    sp_backfill = sp.add_parser("backfill", help="从 Zotero 批量补建缺失 source")
    sp_backfill.add_argument("--scope", default="all")
    sp_backfill.add_argument("--collection-key")
    sp_backfill.add_argument("--from-report")
    sp_backfill.add_argument("--dry-run", action="store_true")
    sp_backfill.add_argument("--yes", action="store_true")
    sp_publish = sp.add_parser("publish", help="受控创建缺失 Zotero 顶层条目")
    sp_publish.add_argument("--source-file", required=True)
    sp_publish.add_argument("--ris")
    sp_publish.add_argument("--bibtex")
    sp_publish.add_argument("--dry-run", action="store_true")
    sp_publish.add_argument("--yes", action="store_true")
    sp_bind = sp.add_parser("bind", help="将 source 绑定到已核验 Zotero 条目")
    sp_bind.add_argument("--source-file", required=True)
    sp_bind.add_argument("--item-key", required=True)
    sp_bind.add_argument("--dry-run", action="store_true")
    sp_bind.add_argument("--yes", action="store_true")
    sp_refresh = sp.add_parser("refresh", help="从 Zotero 刷新 source 的允许字段")
    sp_refresh.add_argument("--source-file")
    sp_refresh.add_argument("--item-key")
    sp_refresh.add_argument("--from-report")
    sp_refresh.add_argument("--dry-run", action="store_true")
    sp_refresh.add_argument("--yes", action="store_true")
    sp_tag = sp.add_parser("tag", help="补充 Zotero 的 wiki 反向 tag")
    sp_tag.add_argument("--from-report")
    sp_tag.add_argument("--dry-run", action="store_true")
    sp_tag.add_argument("--yes", action="store_true")
    for command in sp.choices.values():
        command.add_argument("--strict", action="store_true", help="一致性问题返回非零退出码")
    p.set_defaults(handler=cmd_manage)

    return parser


def json_default(value: object) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def execute(argv: list[str], cfg=None) -> tuple[int, dict]:
    """共享的进程内调度。只返回退出码和结果，不打印、不退出。"""
    try:
        args = build_parser().parse_args(argv)
    except _UsageError as exc:
        return 2, _envelope("parse", "cli") | {
            "success": False, "errors": [{"code": "invalid-arguments", "message": str(exc)}],
        }
    except _HelpText as exc:
        action = "version" if "--version" in argv else "help"
        return 0, _envelope(action, "cli") | {"text": str(exc)}

    write = getattr(args, "yes", False)
    try:
        if args.module == "config":
            result = configure(args.config_cmd, write=write)
        else:
            basic = cfg is None and (args.module == "search" or args.manage_cmd in _LOCAL_COMMANDS)
            if cfg is None:
                cfg = config(services=_services(args), remote_url=getattr(args, "remote_url", None))
            active = cfg
            if basic:
                section = cfg.get(args.module, {})
                active = {args.module: {k: v for k, v in section.items() if k not in {"zotero", "webdav"}}}
            result = args.handler(args, active)
    except (Exception, SystemExit) as exc:
        if isinstance(exc, OSError) and exc.filename is not None:
            message = "文件或目录访问失败"
        elif isinstance(exc, SystemExit):
            message = "业务操作提前结束"
        else:
            message = str(exc)
        result = {"success": False, "error": message}
    if args.module == "manage":
        result = standard_manage_result(result, args)
    elif args.module == "search":
        result = standard_search_result(result, args)
    else:
        result = _envelope(args.config_cmd, "config", dry_run=not write) | result
        if result.get("error"):
            result["errors"].append({"code": "configuration-failed", "message": result["error"]})
    failed = not result.get("success", True) or (getattr(args, "strict", False) and result.get("consistent") is False)
    return int(failed), redact(result, cfg)


def main(argv: list[str] | None = None) -> int:
    """只有 CLI 入口负责编码、显示帮助、打印 JSON 和参数错误退出。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    code, result = execute(sys.argv[1:] if argv is None else argv)
    if result["action"] in {"help", "version"}:
        print(result["text"], end="")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=json_default))
    if code == 2:
        raise SystemExit(code)
    return code


def standard_manage_result(result: dict, args) -> dict:
    """为所有 manage 命令提供稳定 JSON 信封，同时保留旧字段。"""
    raw = result if isinstance(result, dict) else {"success": False, "error": "invalid manager result"}
    if raw.get("action") and raw["action"] != args.manage_cmd:
        raw = raw | {"operation": raw["action"]}
    operational_error = raw.get("error")
    consistency = raw.get("consistent")
    if consistency is None and args.manage_cmd in {"lint", "validate"} and not operational_error:
        consistency = bool(raw.get("success"))
    errors = list(raw.get("errors") or [])
    if operational_error:
        errors.append({"code": "operation-failed", "message": operational_error})
    items = raw.get("items") or raw.get("issues") or raw.get("sources") or raw.get("results") or []
    envelope = {
        "schema_version": "1.0",
        "success": bool(raw.get("success", True)),
        "action": args.manage_cmd,
        "dry_run": bool(raw.get("dry_run", getattr(args, "dry_run", False) or (args.manage_cmd in {"init", "write", "pull", "push", "backfill", "bind", "refresh", "publish", "tag", "reparent", "detach"} and not getattr(args, "yes", False)))),
        "snapshot_at": raw.get("snapshot_at"),
        "scope": raw.get("scope", getattr(args, "scope", "wiki")),
        "consistent": consistency,
        "stats": raw.get("stats") or {},
        "items": items,
        "conflicts": raw.get("conflicts") or [],
        "errors": errors,
        "report_path": raw.get("report_path"),
    }
    return raw | envelope


def standard_search_result(result: dict, args) -> dict:
    """将文献检索结果装入与 manage 相同的 JSON 信封。"""
    raw = result if isinstance(result, dict) else {"success": False, "error": "invalid search result"}
    papers = raw.get("papers") or []
    errors = list(raw.get("errors") or [])
    if raw.get("error"):
        errors.append({"code": "operation-failed", "message": raw["error"]})
    envelope = {
        "schema_version": "1.0",
        "success": bool(raw.get("success", True)),
        "action": "search",
        "dry_run": False,
        "snapshot_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "scope": "literature-search",
        "consistent": None,
        "stats": {
            "papers_count": len(papers),
            "deduplicated_count": raw.get("deduplicated_count", 0),
        },
        "items": papers,
        "conflicts": [],
        "errors": errors,
        "report_path": raw.get("report_path"),
    }
    return raw | envelope


if __name__ == "__main__":
    sys.exit(main())
