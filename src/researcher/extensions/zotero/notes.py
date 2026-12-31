"""Zotero 笔记与本地 Markdown 的转换及受控读写。"""

from __future__ import annotations

from datetime import datetime
from html import escape
from html.parser import HTMLParser
from pathlib import Path
import re
import urllib.parse

from researcher.extensions.zotero.client import ZoteroClient
from researcher.extensions.zotero.items import item_kind, quote
from researcher.paths import wiki_files, wiki_path
from researcher.wiki.frontmatter import clean, frontmatter
from researcher.wiki.notes import atomic_write, slug as note_slug
from researcher.wiki.query import list_sources


_SOURCE_HEADING = re.compile(r"^ {0,3}##(?=[ \t]|$)", re.M)


def note_title(path: Path) -> str:
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="ignore").splitlines()[:80]
    except Exception:
        return path.stem
    for line in lines:
        m = re.match(r'\s*title:\s*"?(.+?)"?\s*$', line)
        if m:
            return m.group(1).strip('"')
    for line in lines:
        m = re.match(r"#\s+(.+?)\s*$", line)
        if m:
            return m.group(1)
    return path.stem


class ZoteroNotes:
    def __init__(self, root: Path, client: ZoteroClient):
        self.root = root
        self.client = client
        self.syntheses_dir = root / "syntheses"
        self.excluded_parent_titles = {
            str(title).strip()
            for title in client.pull_excluded_parent_titles
            if str(title).strip()
        }

    def pull_note(
        self,
        note_key: str | None = None,
        parent_key: str | None = None,
        overwrite: bool = False,
        dry_run: bool = False,
        as_synthesis: bool = False,
    ) -> dict:
        """默认导入父条目的来源页，显式选择时才生成综合页。"""
        if not note_key and not parent_key:
            return {"success": False, "error": "note_key or parent_key is required"}
        notes = []
        if note_key:
            item = self.client.zotero_web_get(f"/items/{urllib.parse.quote(note_key)}")
            data = item.get("data", item)
            if data.get("itemType") != "note":
                return {"success": False, "error": f"not a Zotero note: {note_key}"}
            notes.append(item)
        if parent_key:
            for child in self.client.zotero_web_get(f"/items/{urllib.parse.quote(parent_key)}/children"):
                data = child.get("data", child)
                if data.get("itemType") == "note":
                    notes.append(child)

        written = []
        skipped = []
        for note in notes:
            data = note.get("data", note)
            key = note.get("key") or data.get("key")
            parent = data.get("parentItem") or parent_key
            parent_item = self.client.zotero_web_get(f"/items/{urllib.parse.quote(parent)}") if parent else {}
            parent_data = parent_item.get("data", parent_item)
            parent_title = clean(parent_data.get("title"))
            if self.excluded_zotero_pull_parent(parent_title):
                skipped.append({
                    "note_key": key,
                    "parent_key": parent,
                    "parent_title": parent_title,
                    "reason": "excluded parent title",
                })
                continue
            title = self.html_title(data.get("note", "")) or f"Zotero Note {key}"
            if as_synthesis:
                slug = note_slug(f"{title}-{key}")
                existing = self.find_synthesis_by_note(key)
                path = wiki_path(self.root, existing or (self.syntheses_dir / f"{slug}.md"), "syntheses")
                if path.exists() and not overwrite:
                    skipped.append({"note_key": key, "file": path.relative_to(self.root).as_posix(), "reason": "file exists"})
                    continue
                content = self.zotero_note_synthesis(note, parent_item, title)
                if not dry_run:
                    self.syntheses_dir.mkdir(parents=True, exist_ok=True)
                    with path.open("w" if overwrite else "x", encoding="utf-8") as page:
                        page.write(content)
            else:
                path = self.find_source_by_zotero_item(parent)
                if not path:
                    skipped.append({"note_key": key, "parent_key": parent, "reason": "parent source page not found"})
                    continue
                current = path.read_text(encoding="utf-8-sig", errors="ignore")
                marker = f"<!-- researcher:zotero-note:{key} -->"
                marker_count = current.count(marker)
                if marker_count and not overwrite:
                    skipped.append({"note_key": key, "file": path.relative_to(self.root).as_posix(), "reason": "note already imported"})
                    continue
                note_body = self.html_to_markdown(data.get("note", "")).strip()
                section = f"## Zotero 笔记：{title}\n\n{marker}"
                if note_body:
                    # 仅在嵌入来源页时把内部二级标题降为三级，避免刷新时误判为下一节。
                    section += "\n\n" + _SOURCE_HEADING.sub(r"\g<0>#", note_body)
                if marker_count:
                    # 只允许覆盖紧邻唯一标记的笔记标题，遇到下一二级标题即停止。
                    header = re.search(
                        rf"^## Zotero 笔记：[^\n]+\n(?:[ \t]*\n)*{re.escape(marker)}[ \t]*$",
                        current, re.M,
                    )
                    if marker_count != 1 or not header:
                        skipped.append({
                            "note_key": key, "file": path.relative_to(self.root).as_posix(),
                            "reason": "note section not uniquely identified",
                        })
                        continue
                    tail = current[header.end():]
                    following = _SOURCE_HEADING.search(tail)
                    old_body = tail[:following.start()] if following else tail
                    # 保留下一节前原有的换行，单换行也能分隔标题。
                    suffix = tail[len(old_body.rstrip("\n")):]
                    updated = current[:header.start()] + section + suffix
                else:
                    updated = current.rstrip() + "\n\n" + section + "\n"
                if not dry_run:
                    atomic_write(self.root, path, updated)
            written.append({
                "note_key": key,
                "parent_key": parent,
                "file": path.relative_to(self.root).as_posix(),
                "title": title,
                "dry_run": dry_run,
            })
        return {"success": True, "written": written, "skipped": skipped}

    def find_source_by_zotero_item(self, item_key: str | None) -> Path | None:
        if not item_key:
            return None
        for source in list_sources(self.root):
            if source.get("zotero_item_key") == item_key:
                return wiki_path(self.root, self.root / "sources" / source["file"], "sources", suffixes={".md"})
        return None

    def push_note(
        self,
        file: str,
        parent_key: str | None = None,
        yes: bool = False,
        dry_run: bool = False,
        allow_lossy: bool = False,
    ) -> dict:
        """将本地综合页推送至 Zotero 笔记。"""
        path = wiki_path(self.root, file, "syntheses", suffixes={".md"})
        if not path.exists():
            return {"success": False, "error": f"file not found: {file}"}
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
        meta, body = frontmatter(text)
        title = clean(meta.get("title")) or note_title(path)
        note_key = clean(meta.get("zotero_note_key"))
        parent = parent_key or clean(meta.get("zotero_parent_key"))
        if not note_key and not parent:
            return {"success": False, "error": "zotero_parent_key or --parent-key is required for new Zotero note"}
        unsupported = self.unsupported_markdown(body)
        if unsupported and not allow_lossy:
            return {
                "success": False,
                "error": "unsupported Markdown requires --allow-lossy before Zotero push",
                "file": path.relative_to(self.root).as_posix(),
                "unsupported_markdown": unsupported,
            }
        note_html = self.markdown_note_html(title, body)
        if note_key:
            current = self.client.zotero_web_get(f"/items/{urllib.parse.quote(note_key)}")
            data = current.get("data", current)
            if data.get("itemType") != "note":
                return {"success": False, "error": f"not a Zotero note: {note_key}"}
            updated = dict(data)
            updated["note"] = note_html
            if parent and not updated.get("parentItem"):
                updated["parentItem"] = parent
            action = "update"
            payload = updated
            target = note_key
        else:
            payload = {"itemType": "note", "parentItem": parent, "note": note_html}
            action = "create"
            target = parent
        planned = {
            "action": action,
            "target": target,
            "file": path.relative_to(self.root).as_posix(),
            "title": title,
            "html_preview": note_html,
            "unsupported_markdown": unsupported,
        }
        if dry_run or not yes:
            planned["requires_yes"] = not yes
            return {"success": True, "planned": planned}
        if action == "create":
            response = self.client.zotero_web_post("/items", [payload])
            created = response.get("successful", {}).get("0") or {}
            new_key = created.get("key")
            if not new_key:
                return {"success": False, "planned": planned, "response": response, "error": "Zotero note creation returned no item key"}
            data = created.get("data", {})
            self.update_frontmatter(path, {
                "origin": clean(meta.get("origin")) or "local-wiki-note",
                "zotero_note_key": new_key,
                "zotero_note_version": data.get("version") or created.get("version"),
                "zotero_parent_key": parent,
                "updatedAt": datetime.now().isoformat(timespec="seconds"),
            })
            return {
                "success": True,
                "action": action,
                "file": path.relative_to(self.root).as_posix(),
                "zotero_note_key": new_key,
                "zotero_parent_key": parent,
                "zotero_note_version": data.get("version") or created.get("version"),
            }

        current = self.client.zotero_web_get(f"/items/{urllib.parse.quote(note_key)}")
        data = current.get("data", current)
        if data.get("itemType") != "note":
            return {"success": False, "error": f"not a Zotero note: {note_key}"}
        data["note"] = note_html
        if parent and not data.get("parentItem"):
            data["parentItem"] = parent
        version = data.get("version") or current.get("version")
        response = self.client.zotero_web_put(f"/items/{urllib.parse.quote(note_key)}", data, version=version)
        updated = self.client.zotero_web_get(f"/items/{urllib.parse.quote(note_key)}")
        updated_data = updated.get("data", updated)
        self.update_frontmatter(path, {
            "zotero_note_key": note_key,
            "zotero_note_version": updated_data.get("version") or updated.get("version"),
            "updatedAt": datetime.now().isoformat(timespec="seconds"),
        })
        return {
            "success": True,
            "action": action,
            "file": path.relative_to(self.root).as_posix(),
            "zotero_note_key": note_key,
            "zotero_note_version": updated_data.get("version") or updated.get("version"),
            "response": response,
        }

    def find_synthesis_by_note(self, note_key: str) -> Path | None:
        if not note_key:
            return None
        for path in wiki_files(self.root, self.syntheses_dir, recursive=False):
            meta, _ = frontmatter(path.read_text(encoding="utf-8-sig", errors="ignore"))
            if clean(meta.get("zotero_note_key")) == note_key:
                return path
        return None

    def html_title(self, html: str) -> str | None:
        match = re.search(r"<h1[^>]*>(.*?)</h1>", html or "", re.I | re.S)
        if not match:
            return None
        text = re.sub(r"<[^>]+>", "", match.group(1))
        return re.sub(r"\s+", " ", text).strip() or None

    def excluded_zotero_pull_parent(self, parent_title: str | None) -> bool:
        return bool(parent_title and parent_title in self.excluded_parent_titles)

    def zotero_note_synthesis(self, note: dict, parent_item: dict, title: str) -> str:
        data = note.get("data", note)
        parent = parent_item.get("data", parent_item)
        note_key = note.get("key") or data.get("key")
        parent_key = parent_item.get("key") or parent.get("key") or data.get("parentItem")
        lines = [
            "---",
            "pageType: synthesis",
            f"id: synthesis.{note_slug(title + '-' + note_key)}",
            f"title: {quote(title)}",
            f'createdAt: "{data.get("dateAdded", "")}"',
            f'updatedAt: "{data.get("dateModified", "")}"',
            "origin: zotero-note",
            f"zotero_note_key: {note_key}",
            f"zotero_note_version: {data.get('version') or note.get('version')}",
        ]
        if parent_key:
            lines.append(f"zotero_parent_key: {parent_key}")
        if parent.get("title"):
            lines.append(f"zotero_parent_title: {quote(parent.get('title'))}")
        if parent.get("itemType"):
            lines.append(f"zotero_parent_type: {item_kind(parent.get('itemType'))}")
        if parent_key:
            lines.extend(["zotero_refs:", f"  - key: {parent_key}", "    role: primary"])
        lines.extend(["---", "", f"# {title}", ""])
        lines.append(self.html_to_markdown(data.get("note", "")).strip())
        lines.append("")
        return "\n".join(lines)

    def html_to_markdown(self, html: str) -> str:
        parser = ZoteroNoteMarkdownParser()
        parser.feed(html or "")
        return parser.markdown()

    def markdown_note_html(self, title: str, markdown: str) -> str:
        lines = [f'<div data-schema-version="9"><h1>{escape(title)}</h1>']
        in_list = False
        for raw in markdown.splitlines():
            line = raw.rstrip()
            if not line:
                if in_list:
                    lines.append("</ul>")
                    in_list = False
                continue
            if line.startswith("# "):
                if in_list:
                    lines.append("</ul>")
                    in_list = False
                lines.append(f"<h1>{escape(line[2:].strip())}</h1>")
            elif line.startswith("## "):
                if in_list:
                    lines.append("</ul>")
                    in_list = False
                lines.append(f"<h2>{escape(line[3:].strip())}</h2>")
            elif line.startswith("### "):
                if in_list:
                    lines.append("</ul>")
                    in_list = False
                lines.append(f"<h3>{escape(line[4:].strip())}</h3>")
            elif line.startswith(("- ", "* ")):
                if not in_list:
                    lines.append("<ul>")
                    in_list = True
                lines.append(f"<li>{self.inline_markdown_html(line[2:].strip())}</li>")
            elif line.strip() in {"---", "***"}:
                if in_list:
                    lines.append("</ul>")
                    in_list = False
                lines.append("<hr>")
            else:
                if in_list:
                    lines.append("</ul>")
                    in_list = False
                lines.append(f"<p>{self.inline_markdown_html(line)}</p>")
        if in_list:
            lines.append("</ul>")
        lines.append("</div>")
        return "\n".join(lines)

    def unsupported_markdown(self, markdown: str) -> list[str]:
        """列出当前 Zotero HTML 转换器不能无损表达的 Markdown 结构。"""
        patterns = {
            "table": r"^\s*\|.*\|\s*$",
            "blockquote": r"^\s*>\s+",
            "ordered-list": r"^\s*\d+[.)]\s+",
            "task-list": r"^\s*[-*]\s+\[[ xX]\]\s+",
            "image": r"!\[[^\]]*\]\([^)]*\)",
            "wikilink": r"!?\[\[[^\]]+\]\]",
        }
        return [name for name, pattern in patterns.items() if re.search(pattern, markdown, re.M)]

    def inline_markdown_html(self, text: str) -> str:
        safe = escape(text)
        safe = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", safe)
        safe = re.sub(r"`(.+?)`", r"<code>\1</code>", safe)
        return safe

    def update_frontmatter(self, path: Path, fields: dict[str, object]) -> None:
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
        if not text.startswith("---"):
            return
        end = text.find("\n---", 3)
        if end < 0:
            return
        front = text[3:end].strip("\n").splitlines()
        keys = set(fields)
        kept = [line for line in front if line.split(":", 1)[0].strip() not in keys]
        for key, value in fields.items():
            kept.append(f"{key}: {quote(value) if isinstance(value, str) else value}")
        path.write_text("---\n" + "\n".join(kept) + text[end:], encoding="utf-8")


class ZoteroNoteMarkdownParser(HTMLParser):
    """解析 Zotero 笔记的标题、段落、列表和加粗标记。"""

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.bold = False
        self.in_li = False

    def handle_starttag(self, tag: str, attrs):
        if tag in {"h1", "h2", "h3"}:
            self.breaks(2)
            self.parts.append({"h1": "# ", "h2": "## ", "h3": "### "}[tag])
        elif tag == "p":
            self.breaks(2)
        elif tag == "br":
            self.parts.append("\\\n")
        elif tag == "hr":
            self.breaks(2)
            self.parts.append("---")
            self.breaks(2)
        elif tag in {"strong", "b"}:
            self.parts.append("**")
            self.bold = True
        elif tag == "li":
            self.breaks(1)
            self.parts.append("- ")
            self.in_li = True

    def handle_endtag(self, tag: str):
        if tag in {"strong", "b"} and self.bold:
            self.parts.append("**")
            self.bold = False
        elif tag in {"h1", "h2", "h3", "p", "li", "ul", "ol"}:
            self.breaks(1 if tag == "li" else 2)
            if tag == "li":
                self.in_li = False

    def handle_data(self, data: str):
        text = re.sub(r"\s+", " ", data)
        if text.strip():
            self.parts.append(text)

    def breaks(self, count: int):
        current = "".join(self.parts)
        existing = len(current) - len(current.rstrip("\n"))
        self.parts.append("\n" * max(0, count - existing))

    def markdown(self) -> str:
        text = "".join(self.parts)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip() + "\n"
