#!/usr/bin/env python3
"""researcher CLI."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from scripts.utils import config

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")


def cmd_search(args, cfg):
    from scripts.search import SearchManager
    mgr = SearchManager(cfg)
    kwargs = {
        "keyword": args.keyword,
        "limit": args.limit,
        "year_min": args.year_min,
        "year_max": args.year_max,
        "write_report": not args.dry_run,
        "topic": args.topic,
    }
    if args.source:
        kwargs["source"] = args.source
    elif args.sources:
        kwargs["sources"] = args.sources.split(",")
    return mgr.search(**kwargs)


def cmd_manage(args, cfg):
    from scripts.manage import WikiSourceManager
    from scripts.manage.interoperability import InteroperabilityManager
    m = WikiSourceManager(cfg)
    interoperability = InteroperabilityManager(m)
    if args.manage_cmd == "validate":
        return m.validate(source_wiki=args.source_wiki)
    if args.manage_cmd == "lint":
        return m.lint()
    if args.manage_cmd == "list":
        return {"success": True, "count": len(m.list()), "sources": m.list()}
    if args.manage_cmd == "get":
        return m.get(args.source_id)
    if args.manage_cmd == "filter":
        conds = {}
        if args.has_zotero_key is not None:
            conds["has_zotero_key"] = args.has_zotero_key
        if args.has_doi is not None:
            conds["has_doi"] = args.has_doi
        if args.page_type:
            conds["pageType"] = args.page_type
        return {"success": True, "count": len(m.filter(conds)), "sources": m.filter(conds)}
    if args.manage_cmd == "stats":
        return {"success": True, "stats": m.stats()}
    if args.manage_cmd == "search":
        return {"success": True, "count": len(m.search(args.keyword)), "sources": m.search(args.keyword)}
    if args.manage_cmd == "add":
        return m.add(
            item_key=args.item_key,
            slug=args.slug,
            title=args.title,
            note_title=args.note_title,
            fulltext=not args.no_fulltext,
            overwrite=args.overwrite,
            dry_run=args.dry_run,
        )
    if args.manage_cmd == "pull":
        return m.pull(
            source_file=args.source_file,
            item_key=args.item_key,
            dry_run=args.dry_run or not args.yes,
            yes=args.yes,
        )
    if args.manage_cmd == "push":
        return m.push(
            source_file=args.source_file,
            item_key=args.item_key,
            yes=args.yes,
            dry_run=args.dry_run or not args.yes,
        )
    if args.manage_cmd == "upload":
        from scripts.manage.attachments import AttachmentManager
        manager = AttachmentManager(cfg)
        return manager.upload(
            args.file_path,
            remote_path=args.remote_path,
            attachment_key=args.attachment_key,
            yes=args.yes,
            dry_run=args.dry_run,
        )
    if args.manage_cmd == "download":
        from scripts.manage.attachments import AttachmentManager
        manager = AttachmentManager(cfg)
        return manager.download(args.remote_url, args.target_path, attachment_key=args.attachment_key)
    if args.manage_cmd == "summarize":
        from scripts.summarize import Summarizer
        return Summarizer(cfg).summarize(args.item_key, abstract=args.abstract)
    if args.manage_cmd == "audit":
        return interoperability.audit(args.scope, args.collection_key, args.report)
    if args.manage_cmd == "backfill":
        return interoperability.backfill(args.scope, args.collection_key, args.from_report, args.dry_run, args.yes)
    if args.manage_cmd == "publish":
        return interoperability.publish(args.source_file, args.ris, args.bibtex, args.dry_run, args.yes)
    if args.manage_cmd == "bind":
        return interoperability.bind(args.source_file, args.item_key, args.dry_run, args.yes)
    if args.manage_cmd == "refresh":
        return interoperability.refresh(args.source_file, args.item_key, args.from_report, args.dry_run, args.yes)
    if args.manage_cmd == "tag":
        return interoperability.tag(args.from_report, args.dry_run, args.yes)
    return {"success": False, "error": f"unknown manage command: {args.manage_cmd}"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="researcher", description="researcher CLI")
    sub = parser.add_subparsers(dest="module", required=True)

    p = sub.add_parser("search", help="文献检索")
    p.add_argument("--keyword", required=True)
    p.add_argument("--source", help="cnki/semantic_scholar/google_scholar/arxiv")
    p.add_argument("--sources", help="多源，逗号分隔")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--year-min", type=int)
    p.add_argument("--year-max", type=int)
    p.add_argument("--topic", default="general")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(handler=cmd_search)

    p = sub.add_parser("manage", help="wiki 工作台")
    sp = p.add_subparsers(dest="manage_cmd", required=True)
    sp_validate = sp.add_parser("validate")
    sp_validate.add_argument("--source-wiki")
    sp.add_parser("lint")
    sp.add_parser("list")
    sp_get = sp.add_parser("get")
    sp_get.add_argument("--source-id", required=True)
    sp_filter = sp.add_parser("filter")
    sp_filter.add_argument("--has-zotero-key", type=lambda v: v.lower() == "true")
    sp_filter.add_argument("--has-doi", type=lambda v: v.lower() == "true")
    sp_filter.add_argument("--page-type")
    sp.add_parser("stats")
    sp_search = sp.add_parser("search")
    sp_search.add_argument("--keyword", required=True)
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
    sp_push.add_argument("--yes", action="store_true")
    sp_push.add_argument("--dry-run", action="store_true")
    sp_upload = sp.add_parser("upload", help="上传 PDF 等 WebDAV 附件")
    sp_upload.add_argument("--file-path", required=True)
    sp_upload.add_argument("--remote-path")
    sp_upload.add_argument("--attachment-key", help="已有 Zotero 存储型附件 key")
    sp_upload.add_argument("--yes", action="store_true", help="确认覆盖已有 Zotero WebDAV 附件")
    sp_upload.add_argument("--dry-run", action="store_true")
    sp_download = sp.add_parser("download", help="下载 WebDAV 附件")
    download_source = sp_download.add_mutually_exclusive_group(required=True)
    download_source.add_argument("--remote-url")
    download_source.add_argument("--attachment-key", help="已有 Zotero 存储型附件 key")
    sp_download.add_argument("--target-path", required=True)
    sp_summarize = sp.add_parser("summarize", help="读取 Zotero 条目并返回 DeepSeek 结构化摘要 JSON")
    sp_summarize.add_argument("--item-key", required=True, help="Zotero 顶层文献条目 key")
    sp_summarize.add_argument("--abstract", help="可选；覆盖 Zotero 中的 abstractNote")
    sp_audit = sp.add_parser("audit", help="审计 Zotero、sources 与 syntheses 三方一致性")
    sp_audit.add_argument("--scope", default="all")
    sp_audit.add_argument("--collection-key")
    sp_audit.add_argument("--report")
    sp_audit.add_argument("--json", action="store_true", help="兼容选项；manage 默认输出 JSON")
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


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = config(str(Path(__file__).parent / "config.json"))
    try:
        result = args.handler(args, cfg)
    except Exception as exc:
        result = {"success": False, "error": str(exc)}
    if args.module == "manage":
        result = standard_manage_result(result, args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if not result.get("success", True) or (getattr(args, "strict", False) and result.get("consistent") is False) else 0


def standard_manage_result(result: dict, args) -> dict:
    """为所有 manage 命令提供稳定 JSON 信封，同时保留旧字段。"""
    raw = result if isinstance(result, dict) else {"success": False, "error": "invalid manager result"}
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
        "action": raw.get("action", args.manage_cmd),
        "dry_run": bool(raw.get("dry_run", getattr(args, "dry_run", False) or (args.manage_cmd in {"pull", "push"} and not getattr(args, "yes", False)))),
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


if __name__ == "__main__":
    sys.exit(main())
