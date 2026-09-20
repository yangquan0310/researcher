"""summarizer.py - 单篇文献模板化提取器。"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from scripts.utils import WIKI_REPORTS, WIKI_SOURCES, config, frontmatter


class Summarizer:
    """将可核验摘要和 PDF 提取信息整理进单一 source 页面。"""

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

    def _find_source(self, source_id: str) -> Path | None:
        if not self.sources_dir.exists():
            return None
        for f in self.sources_dir.rglob("*.md"):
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
        pdf_path: str | None = None,
        abstract: str | None = None,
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

        pdf_data = None
        if pdf_path:
            pdf_data = self._extract_pdf(pdf_path, ocr=ocr)
            if pdf_data.get("success"):
                pdf_excerpt = " ".join(pdf_data["page_texts"]).strip()[:1200]
            else:
                pdf_excerpt = ""
        else:
            pdf_excerpt = ""

        summary_source = "abstract" if abstract else "source_frontmatter" if (meta.get("abstract") or meta.get("abstractNote")) else "pdf" if pdf_excerpt else "none"
        evidence = (abstract or meta.get("abstract") or meta.get("abstractNote") or pdf_excerpt).strip()
        one_line = re.sub(r"\s+", " ", evidence)[:140] or "尚未提取可核验摘要；请依据原始文献补充。"
        points = [item.strip() for item in re.split(r"(?<=[。！？.!?])\s+", evidence) if item.strip()][:7]
        if not points:
            points = ["尚未提取；需要提供摘要或 PDF。"]
        authors = meta.get("authors") or meta.get("author") or "待补充"
        year = meta.get("year") or meta.get("date") or "待补充"
        venue = meta.get("journal") or meta.get("container_title") or meta.get("publication") or "待补充"
        doi = meta.get("zotero_doi") or meta.get("doi") or "待补充"
        related = "- 暂无；确认关联页面后再补充 wikilink。"
        existing_related = re.search(r"## 相关链接\s*\n(.*)\Z", body, re.S)
        if existing_related and existing_related.group(1).strip():
            related = existing_related.group(1).strip()
        md = f"""---
{source_file.read_text(encoding='utf-8').split('---', 2)[1].strip()}
---
# {title}

## 题录

- 标题：{title}
- 作者：{authors}
- 年份：{year}
- 出处：{venue}
- DOI：{doi}
- Zotero item key：`{zk or '待补充'}`

## 一句话总结
{one_line}

## 关键内容
{chr(10).join(f'- {item}' for item in points)}
{f'- PDF：`{pdf_path}`；页数：{pdf_data["page_count"]}。' if pdf_data and pdf_data.get('success') else ''}

## 相关链接

{related}

## 待确认

- [ ] 研究问题与理论背景
- [ ] 样本、材料与方法
- [ ] 主要发现与统计证据
- [ ] 局限与可迁移边界
- [ ] 与本 wiki 既有概念、综合页的链接
"""

        if not dry_run:
            source_file.write_text(md, encoding="utf-8")

        return {
            "success": True,
            "action": "summarize",
            "output_path": str(source_file),
            "dry_run": dry_run,
            "input_priority": ["abstract", "source_frontmatter", "pdf"],
            "summary_source": summary_source,
            "bibliography": {
                "title": title,
                "authors": authors,
                "year": year,
                "venue": venue,
                "doi": doi,
                "zotero_item_key": zk or None,
            },
            "source": {
                "id": source_id,
                "file": str(source_file),
                "title": title,
                "zotero_item_key": zk,
                "zotero_citekey": meta.get("zotero_citekey"),
                "source_ids": meta.get("sourceIds") or [],
                "raw_path": meta.get("raw_path"),
            },
            "zotero_key": zk,
            "paper_type": paper_type,
            "importance": importance,
            "pdf": ({key: value for key, value in pdf_data.items() if key not in {"page_texts", "image_ocr"}} if pdf_data else None),
        }


def _first(content: str, key: str) -> str | None:
    meta, _ = frontmatter(content)
    return meta.get(key)
