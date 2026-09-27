"""summarizer.py - 从 Zotero 条目生成可追溯的结构化单篇摘要。"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from scripts.utils import WIKI_REPORTS, WIKI_SOURCES, config, frontmatter
from scripts.manage import WikiSourceManager


class Summarizer:
    """读取 Zotero 条目，并以 DeepSeek 生成 source 页面所需的结构化摘要。"""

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

    @staticmethod
    def _authors(creators: list[dict]) -> list[str]:
        """将 Zotero creators 转为 source 页题录使用的稳定显示格式。"""
        authors = []
        for creator in creators:
            if not isinstance(creator, dict):
                continue
            name = str(creator.get("name") or "").strip()
            if not name:
                family = str(creator.get("lastName") or "").strip()
                given = str(creator.get("firstName") or "").strip()
                name = ", ".join(part for part in (family, given) if part)
            if name:
                authors.append(name)
        return authors

    @staticmethod
    def _year(value: object) -> str | None:
        match = re.search(r"(?:18|19|20)\d{2}", str(value or ""))
        return match.group(0) if match else None

    @staticmethod
    def _source_type(item_type: str) -> str:
        mapping = {
            "journalArticle": "paper",
            "conferencePaper": "paper",
            "book": "book",
            "bookSection": "book",
            "preprint": "preprint",
            "report": "paper",
        }
        return mapping.get(item_type, "paper")

    @staticmethod
    def _source_id(item_key: str, title: str) -> str:
        """生成无需写盘即可预览的 source ID；非拉丁题名回退到 item key。"""
        title_slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48]
        suffix = title_slug or item_key.lower()
        return f"source.zotero-{item_key.lower()}-{suffix}" if title_slug else f"source.zotero-{suffix}"

    @staticmethod
    def _source_ids(identifiers: dict) -> list[str]:
        return [
            f"{kind}/{value}"
            for kind in ("doi", "arxiv", "pmid", "isbn")
            if (value := str(identifiers.get(kind) or "").strip())
        ]

    def _bibliography(self, item: dict) -> dict:
        data = item.get("data") or {}
        identifiers = item.get("identifiers") or {}
        venue = (
            data.get("publicationTitle")
            or data.get("conferenceName")
            or data.get("bookTitle")
            or data.get("publisher")
            or None
        )
        return {
            "title": str(data.get("title") or item.get("title") or "").strip() or None,
            "authors": self._authors(data.get("creators") or []),
            "year": self._year(data.get("date")),
            "venue": str(venue).strip() if venue else None,
            "volume": str(data.get("volume") or "").strip() or None,
            "issue": str(data.get("issue") or "").strip() or None,
            "pages": str(data.get("pages") or "").strip() or None,
            "doi": identifiers.get("doi") or None,
            "isbn": identifiers.get("isbn") or None,
            "arxiv": identifiers.get("arxiv") or None,
            "pmid": identifiers.get("pmid") or None,
            "url": str(data.get("url") or "").strip() or None,
            "zotero_item_key": item.get("key") or None,
            "zotero_citekey": item.get("citekey") or None,
            "zotero_item_type": data.get("itemType") or None,
        }

    def _yaml(self, item: dict, bibliography: dict, attachment: dict | None) -> dict:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        source_ids = self._source_ids(item.get("identifiers") or {})
        yaml_data = {
            "pageType": "source",
            "id": self._source_id(str(item["key"]), bibliography["title"] or ""),
            "title": bibliography["title"],
            "createdAt": now,
            "updatedAt": now,
            "zotero_item_key": item["key"],
            "zotero_type": self._source_type(str(bibliography["zotero_item_type"] or "")),
            "sourceIds": source_ids,
            "aliases": [bibliography["title"]] if bibliography["title"] else [],
        }
        if bibliography["zotero_citekey"]:
            yaml_data["zotero_citekey"] = bibliography["zotero_citekey"]
        if attachment:
            yaml_data["zotero_attachment_key"] = attachment.get("key")
        return yaml_data

    def _call_deepseek(self, abstract: str) -> dict:
        settings = self.cfg.get("deepseek") or {}
        api_key = str(settings.get("api_key") or os.environ.get("DEEPSEEK_API_KEY") or "").strip()
        if not api_key or api_key.startswith("${"):
            raise RuntimeError("DeepSeek API key is not configured; set DEEPSEEK_API_KEY in ~/.codex/.env")

        base_url = str(settings.get("api_base") or "https://api.deepseek.com").rstrip("/")
        payload = {
            "model": settings.get("model") or "deepseek-chat",
            "temperature": 0.2,
            "max_tokens": 800,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "你是严谨的科研助手。只能依据用户给出的摘要，不得补充摘要中没有的事实。"
                        "必须返回 JSON 对象，且仅含 one_sentence_summary 和 key_points。"
                        "one_sentence_summary 为中文 1-2 句；key_points 为 3-7 条中文字符串。"
                    ),
                },
                {"role": "user", "content": f"请处理以下摘要并返回 JSON：\n\n{abstract}"},
            ],
        }
        request = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        timeout = int(settings.get("timeout") or 60)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"DeepSeek request failed: HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"DeepSeek request failed: {exc.reason}") from exc

        content = (((raw.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        if not content:
            raise RuntimeError("DeepSeek returned empty JSON content")
        try:
            result = json.loads(content)
        except json.JSONDecodeError as exc:
            raise RuntimeError("DeepSeek returned invalid JSON") from exc
        summary = str(result.get("one_sentence_summary") or "").strip()
        points = result.get("key_points")
        if not summary or not isinstance(points, list) or not all(isinstance(point, str) and point.strip() for point in points):
            raise RuntimeError("DeepSeek JSON does not match the required summary structure")
        return {"one_sentence_summary": summary, "key_points": [point.strip() for point in points][:7]}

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
        item_key: str,
        abstract: str | None = None,
    ) -> dict:
        requested_key = str(item_key or "").strip().upper()
        if not requested_key:
            return {"success": False, "action": "summarize", "error": "Zotero item key is required"}

        manager = WikiSourceManager(self.cfg)
        item = manager.zotero_item(requested_key)
        if not item:
            return {
                "success": False,
                "action": "summarize",
                "item_key": requested_key,
                "error": f"Zotero item not found or unavailable: {requested_key}",
            }

        bibliography = self._bibliography(item)
        attachment = manager.pdf(item["key"])
        evidence = str(abstract or (item.get("data") or {}).get("abstractNote") or "").strip()
        abstract_source = "argument_abstract" if abstract and abstract.strip() else "zotero_abstract" if evidence else None
        result = {
            "success": False,
            "action": "summarize",
            "item_key": item["key"],
            "input_priority": ["argument_abstract", "zotero_abstract"],
            "abstract_source": abstract_source,
            "yaml": self._yaml(item, bibliography, attachment),
            "bibliography": bibliography,
            "abstract": evidence or None,
            "zotero_attachment": attachment,
            "deepseek": {"model": (self.cfg.get("deepseek") or {}).get("model") or "deepseek-chat", "success": False},
            "one_sentence_summary": None,
            "key_points": [],
            "errors": [],
        }
        if not evidence:
            result["error"] = "Zotero item has no abstract; provide --abstract to summarize"
            result["errors"].append(result["error"])
            return result

        try:
            generated = self._call_deepseek(evidence)
        except RuntimeError as exc:
            result["error"] = str(exc)
            result["errors"].append(str(exc))
            return result

        result.update(generated)
        result["deepseek"]["success"] = True
        result["success"] = True
        return result


def _first(content: str, key: str) -> str | None:
    meta, _ = frontmatter(content)
    return meta.get(key)
