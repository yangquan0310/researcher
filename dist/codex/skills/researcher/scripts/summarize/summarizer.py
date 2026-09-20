"""summarizer.py - 单篇文献模板化提取器。"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from scripts.utils import WIKI_REPORTS, WIKI_SOURCES, config, frontmatter


class Summarizer:
    """生成一次性审阅报告，不替代 sources/ 中的单一来源摘要。"""

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or config()
        wiki_root = self.cfg.get("wiki_root")
        if not wiki_root or str(wiki_root).startswith("${"):
            self.sources_dir = WIKI_SOURCES
            self.reports_dir = WIKI_REPORTS
        else:
            root = Path(wiki_root).expanduser()
            self.sources_dir = root / "sources"
            self.reports_dir = root / "reports"
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    def _find_source(self, source_id: str) -> Path | None:
        if not self.sources_dir.exists():
            return None
        for f in self.sources_dir.glob("*.md"):
            if f.name.startswith("_"):
                continue
            content = f.read_text(encoding="utf-8")
            meta, _ = frontmatter(content)
            if meta.get("id") == source_id:
                return f
        return None

    def _classify(self, content: str) -> str:
        c = content.lower()
        review_markers = (
            "综述",
            "系统综述",
            "文献综述",
            "meta-analysis",
            "systematic review",
            "scoping review",
            "literature review",
            "review article",
            "narrative review",
        )
        theory_markers = (
            "theorem",
            "conjecture",
            "lemma",
            "proposition",
            "corollary",
            "理论",
            "观点",
            "评论",
            "方法论",
            "推论",
        )
        empirical_markers = (
            "participants",
            "sample",
            "experiment",
            "study",
            "anova",
            "regression",
            "questionnaire",
            "survey",
            "interview",
            "trial",
            "cohort",
            "randomized",
            "method",
            "results",
            "discussion",
            "研究",
            "实验",
            "样本",
            "被试",
            "参与者",
            "问卷",
            "访谈",
            "回归",
            "结果",
            "讨论",
        )
        if any(k in c for k in review_markers):
            return "review"
        if any(k in c for k in theory_markers) and not any(k in c for k in empirical_markers):
            return "theory"
        if any(k in c for k in ("book chapter", "edited volume", "handbook", "monograph", "专著", "章节", "手册")):
            return "book"
        if any(k in c for k in ("preprint", "arxiv")):
            return "preprint"
        return "paper"

    def _rate(self, content: str) -> str:
        c = content.lower()
        if "meta-analysis" in c or "元分析" in c:
            return "5星"
        if "preregistered" in c or "预注册" in c:
            return "4星"
        return "3星"

    def _safe(self, value: object, fallback: str = "未提取") -> str:
        text = str(value).strip() if value is not None else ""
        return text if text else fallback

    def _extract_pdf(self, pdf_path: str, ocr: bool = False) -> dict:
        p = Path(pdf_path)
        if not p.exists():
            return {"success": False, "error": f"PDF not found: {pdf_path}"}
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(p))
            page_texts = [page.extract_text() or "" for page in reader.pages]
            result = {
                "success": True,
                "page_count": len(page_texts),
                "file_size_kb": p.stat().st_size / 1024,
                "page_texts": page_texts,
                "image_ocr": [],
            }
            if ocr and page_texts:
                try:
                    import subprocess
                    import tempfile

                    import pypdfium2 as pdfium

                    pdf = pdfium.PdfDocument(str(p))
                    for page_idx in range(len(pdf)):
                        page = pdf[page_idx]
                        bitmap = page.render(scale=1.5)
                        img = bitmap.to_pil()
                        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
                            img.save(tmp.name)
                            proc = subprocess.run(
                                ["tesseract", tmp.name, "-", "-l", "eng"],
                                capture_output=True,
                                text=True,
                                timeout=30,
                            )
                            if proc.stdout.strip():
                                result["image_ocr"].append(
                                    {"page": page_idx + 1, "text": proc.stdout.strip()[:2000]}
                                )
                except Exception as e:
                    result["image_ocr_error"] = str(e)
            return result
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _basic_info_rows(self, meta: dict, source_id: str, title: str, paper_type: str, importance: str) -> list[str]:
        authors = meta.get("author") or meta.get("authors")
        year = meta.get("year") or meta.get("date")
        venue = meta.get("journal") or meta.get("container_title") or meta.get("book_title") or meta.get("publisher")
        doi = meta.get("doi") or meta.get("DOI")
        pmid = meta.get("pmid") or meta.get("PMID")
        url = meta.get("url") or meta.get("URL")
        keywords = meta.get("keywords") or meta.get("tags")
        zk = meta.get("zotero_item_key") or ""
        return [
            f"| 题名 | {self._safe(title, source_id)} |",
            f"| 作者 | {self._safe(authors)} |",
            f"| 年份 | {self._safe(year)} |",
            f"| 来源 | {self._safe(venue)} |",
            f"| DOI | {self._safe(doi)} |",
            f"| PMID | {self._safe(pmid)} |",
            f"| URL | {self._safe(url)} |",
            f"| Zotero item key | `{zk or '未提取'}` |",
            f"| 自动类型线索 | **{paper_type}** |",
            f"| 自动优先级线索 | **{importance}** |",
            f"| 关键词 | {self._safe(keywords)} |",
        ]

    def _sections_for_type(self, paper_type: str) -> list[str]:
        if paper_type == "review":
            return ["科学问题", "主要发现", "结果解释"]
        if paper_type in {"theory", "book"}:
            return ["科学问题", "主要观点"]
        return ["科学问题", "研究方法", "主要发现", "结果解释"]

    def summarize(
        self,
        source_id: str,
        output_path: str | None = None,
        pdf_path: str | None = None,
        ocr: bool = False,
        overwrite: bool = False,
        dry_run: bool = False,
    ) -> dict:
        source_file = self._find_source(source_id)
        if not source_file:
            return {"success": False, "error": f"source not found: {source_id}"}

        content = source_file.read_text(encoding="utf-8")
        meta, body = frontmatter(content)

        title = meta.get("title", "") or source_id
        zk = meta.get("zotero_item_key") or ""
        paper_type = self._classify(body or title)
        importance = self._rate(body or title)

        if not output_path:
            slug = source_id.replace("source.", "").replace(".", "-")
            output_path = self.reports_dir / f"summarize-{slug}.md"
        else:
            output_path = Path(output_path)
        if output_path.exists() and not overwrite:
            return {
                "success": False,
                "error": "summary report already exists; use --overwrite or --output-path",
                "output_path": str(output_path),
            }

        rows = self._basic_info_rows(meta, source_id, title, paper_type, importance)
        sections = self._sections_for_type(paper_type)
        section_md = "\n\n".join(f"## {name}\n\n" for name in sections)

        md = f"""---
pageType: report
id: report.summarize.{source_id.replace('source.', '')}
title: Summarize - {title}
created: {datetime.now().strftime('%Y-%m-%d')}
scope: single-source template extraction
zotero_refs:
  - key: {zk or 'PENDING'}
    role: primary
---

# {title} - 模板化总结

> 来源：[[sources/{source_file.stem}]]
> 提取时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}
> 说明：这是一次性审阅报告，不替代 `sources/` 中的单一来源摘要；自动类型与优先级仅为文本线索，不能替代学术判断。

## 基本信息

| 字段 | 值 |
|---|---|
{chr(10).join(rows)}

## 结构模板

{section_md}

## 备注

- 本页只完成提取与模板搭建。
- 后续总结应基于原文证据补写，不要把推断写成事实。
"""

        pdf_data = None
        if pdf_path:
            pdf_data = self._extract_pdf(pdf_path, ocr=ocr)
            if pdf_data.get("success"):
                md += (
                    "\n## PDF提取摘要\n\n"
                    f"- PDF路径：`{pdf_path}`\n"
                    f"- 页数：{pdf_data['page_count']}\n"
                    f"- 文件大小：{pdf_data['file_size_kb']:.1f} KB\n"
                )
            else:
                md += f"\n## PDF提取摘要\n\n- 失败：{pdf_data.get('error')}\n"

        if not dry_run:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(md, encoding="utf-8")

        return {
            "success": True,
            "output_path": str(output_path),
            "dry_run": dry_run,
            "zotero_key": zk,
            "paper_type": paper_type,
            "importance": importance,
            "pdf_data": pdf_data,
        }


def _first(content: str, key: str) -> str | None:
    meta, _ = frontmatter(content)
    return meta.get(key)
