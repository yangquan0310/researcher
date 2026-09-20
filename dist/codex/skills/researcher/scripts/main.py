#!/usr/bin/env python3
"""researcher CLI."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from scripts.utils import config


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
    m = WikiSourceManager(cfg)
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
            note_key=args.note_key,
            parent_key=args.parent_key,
            overwrite=args.overwrite,
            dry_run=args.dry_run,
            as_synthesis=args.as_synthesis,
        )
    if args.manage_cmd == "push":
        return m.push(
            file=args.file,
            parent_key=args.parent_key,
            yes=args.yes,
            dry_run=args.dry_run,
            allow_lossy=args.allow_lossy,
        )
    if args.manage_cmd == "upload":
        from scripts.manage.attachments import AttachmentManager
        return AttachmentManager(cfg).upload(args.file_path, remote_path=args.remote_path)
    if args.manage_cmd == "download":
        from scripts.manage.attachments import AttachmentManager
        return AttachmentManager(cfg).download(args.remote_url, args.target_path)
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
    sp_pull = sp.add_parser("pull")
    sp_pull.add_argument("--note-key")
    sp_pull.add_argument("--parent-key")
    sp_pull.add_argument("--overwrite", action="store_true")
    sp_pull.add_argument("--dry-run", action="store_true")
    sp_pull.add_argument("--as-synthesis", action="store_true", help="仅在确认是多来源综合笔记时使用")
    sp_push = sp.add_parser("push")
    sp_push.add_argument("--file", required=True)
    sp_push.add_argument("--parent-key")
    sp_push.add_argument("--yes", action="store_true")
    sp_push.add_argument("--dry-run", action="store_true")
    sp_push.add_argument("--allow-lossy", action="store_true", help="确认接受不支持 Markdown 的有损转换")
    sp_upload = sp.add_parser("upload", help="上传 PDF 等 WebDAV 附件")
    sp_upload.add_argument("--file-path", required=True)
    sp_upload.add_argument("--remote-path")
    sp_download = sp.add_parser("download", help="下载 WebDAV 附件")
    sp_download.add_argument("--remote-url", required=True)
    sp_download.add_argument("--target-path", required=True)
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
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("success", True) else 1


if __name__ == "__main__":
    sys.exit(main())
