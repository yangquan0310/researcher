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
            if not isinstance(creator, dict) or creator.get("creatorType") != "author":
                continue
            name = Summarizer._creator_name(creator)
            if name:
                authors.append(name)
        return authors

    @staticmethod
    def _creator_name(creator: dict) -> str:
        name = str(creator.get("name") or "").strip()
        if name:
            return name
        family = str(creator.get("lastName") or "").strip()
        given = str(creator.get("firstName") or "").strip()
        return ", ".join(part for part in (family, given) if part)

    @staticmethod
    def _other_contributors(creators: list[dict]) -> list[dict[str, str]]:
        result = []
        for creator in creators:
            if not isinstance(creator, dict) or creator.get("creatorType") == "author":
                continue
            name = Summarizer._creator_name(creator)
            if name:
                result.append({"role": str(creator.get("creatorType") or "contributor"), "name": name})
        return result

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
            "bookSection": "book-chapter",
            "preprint": "preprint",
            "report": "report",
            "thesis": "thesis",
        }
        return mapping.get(item_type, "paper")

    @staticmethod
    def _source_id(item_key: str, title: str) -> str:
        """生成无需写盘即可预览的 source ID；非拉丁题名回退到 item key。"""
        title_slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48]
        suffix = title_slug or item_key.lower()
        return f"source.zotero-{item_key.lower()}-{suffix}" if title_slug else f"source.zotero-{suffix}"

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
            "other_contributors": self._other_contributors(data.get("creators") or []),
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
        item_type = str(bibliography["zotero_item_type"] or "")
        source_type = self._source_type(item_type)
        existing_type = self._existing_source_type(str(item.get("key") or ""), item_type)
        if existing_type:
            source_type = existing_type
        yaml_data = {
            "pageType": "source",
            "id": self._source_id(str(item["key"]), bibliography["title"] or ""),
            "title": bibliography["title"],
            "createdAt": now,
            "updatedAt": now,
            "zotero_item_key": item["key"],
            "zotero_type": source_type,
            "aliases": [bibliography["title"]] if bibliography["title"] else [],
        }
        if bibliography["zotero_citekey"]:
            yaml_data["zotero_citekey"] = bibliography["zotero_citekey"]
        if attachment:
            yaml_data["zotero_attachment_key"] = attachment.get("key")
        return yaml_data

    def _existing_source_type(self, item_key: str, item_type: str) -> str | None:
        allowed = {
            "journalArticle": {"paper", "review", "meta-analysis"},
            "report": {"report", "lecture-notes"},
        }.get(item_type, set())
        if not item_key or not allowed or not self.sources_dir.exists():
            return None

        matches: list[str] = []
        for path in self.sources_dir.rglob("*.md"):
            if path.name.startswith("_"):
                continue
            meta, _ = frontmatter(path.read_text(encoding="utf-8"))
            if str(meta.get("zotero_item_key") or "").upper() == item_key.upper():
                value = str(meta.get("zotero_type") or "").strip()
                if value in allowed:
                    matches.append(value)
        return matches[0] if len(matches) == 1 else None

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
                        "你是严谨的科研助手。只能依据提供的摘要文本，不得补充文本中没有的事实。"
                        "摘要文本可能来自用户参数、Zotero 条目或 source raw PDF 中明确标记的摘要段。"
                        "必须返回 JSON 对象，且仅含 one_sentence_summary 和 key_points。"
                        "one_sentence_summary 为中文 1-2 句；key_points 为 3-7 条中文字符串。"
                    ),
                },
                {"role": "user", "content": f"请依据以下摘要文本返回 JSON：\n\n{abstract}"},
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

    def _extract_pdf(self, pdf_path: str, ocr: bool = False, max_pages: int | None = None) -> dict:
        p = Path(pdf_path)
        if not p.exists():
            return {"success": False, "error": f"PDF not found: {pdf_path}"}
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(p))
            pages = reader.pages[:max_pages] if max_pages is not None else reader.pages
            page_texts = [page.extract_text() or "" for page in pages]
            result = {
                "success": True,
                "page_count": len(page_texts),
                "file_size_kb": p.stat().st_size / 1024,
                "page_texts": page_texts,
                "image_ocr": [],
            }
            try:
                import pdfplumber

                with pdfplumber.open(p) as pdf:
                    layout_pages = pdf.pages[:max_pages] if max_pages is not None else pdf.pages
                    result["layout_page_texts"] = [
                        page.extract_text(layout=True) or "" for page in layout_pages
                    ]
            except Exception:
                result["layout_page_texts"] = []
            if ocr and page_texts:
                try:
                    import subprocess
                    import tempfile

                    import pypdfium2 as pdfium

                    languages_result = subprocess.run(
                        ["tesseract", "--list-langs"],
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    if languages_result.returncode != 0:
                        message = languages_result.stderr.strip() or "无法读取 Tesseract 语言包"
                        raise RuntimeError(message)
                    available_languages = {
                        line.strip()
                        for line in languages_result.stdout.splitlines()
                        if re.fullmatch(r"[A-Za-z0-9_]+", line.strip())
                    }
                    languages = [
                        language for language in ("chi_sim", "eng")
                        if language in available_languages
                    ]
                    if not languages:
                        raise RuntimeError("Tesseract 未安装 chi_sim 或 eng 语言数据")
                    ocr_language = "+".join(languages)

                    pdf = pdfium.PdfDocument(str(p))
                    page_limit = min(len(pdf), max_pages) if max_pages is not None else len(pdf)
                    for page_idx in range(page_limit):
                        page = pdf[page_idx]
                        bitmap = page.render(scale=1.5)
                        img = bitmap.to_pil()
                        with tempfile.TemporaryDirectory() as temp_dir:
                            image_path = Path(temp_dir) / "page.png"
                            img.save(image_path)
                            proc = subprocess.run(
                                ["tesseract", str(image_path), "stdout", "-l", ocr_language],
                                capture_output=True,
                                text=True,
                                timeout=30,
                            )
                            if proc.returncode != 0:
                                raise RuntimeError(proc.stderr.strip() or "Tesseract OCR 失败")
                            if proc.stdout.strip():
                                result["image_ocr"].append(
                                    {"page": page_idx + 1, "text": proc.stdout.strip()[:2000]}
                                )
                except Exception as e:
                    result["image_ocr_error"] = str(e)
            return result
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def _abstract_section(text: str) -> str | None:
        start = re.search(r"(?im)^\s*(?:abstract|[\[［【(（]?\s*摘要\s*[\]］】)）]?)\s*:?\s*$", text)
        if not start:
            return None
        body = text[start.end():]
        end = re.search(
            r"(?im)^\s*(?:keywords?|key\s+words?)\b\s*:?.*$|"
            r"^\s*[\[［【(（]?\s*关键词\s*[\]］】)）]?\s*:?.*$|"
            r"^\s*(?:\d+(?:\.\d+)?\s+)?introduction\b.*$|"
            r"^\s*[一二三四五六七八九十]+[、.．]\s*引言.*$",
            body,
        )
        if not end:
            return None
        abstract = body[:end.start()]
        abstract = re.sub(r"/?C?\d{4,8}\s+Elsevier Inc\.\s*All rights reserved\.?", "", abstract, flags=re.I)
        abstract = re.sub(r"(?<=\w)-\s+(?=\w)", "", abstract)
        abstract = abstract.translate(str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}))
        abstract = re.sub(r"\s+", " ", abstract).strip()
        return abstract or None

    @staticmethod
    def _unlabelled_front_page_abstract(layout_text: str, title: str) -> str | None:
        """Accept a long abstract block only when layout marks a clear body transition."""
        lines = (layout_text or "").splitlines()
        normalize = lambda value: re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", value.casefold())
        normalized_title = normalize(title)
        if not normalized_title:
            return None

        title_end = None
        for start in range(len(lines)):
            for width in range(1, 5):
                candidate = " ".join(lines[start : start + width])
                if normalized_title in normalize(candidate):
                    title_end = start + width - 1
                    break
            if title_end is not None:
                break
        if title_end is None:
            return None

        abstract_start = None
        abstract_markers = re.compile(
            r"\b(?:investigat\w*|examin\w*|stud(?:y|ies)|experiments?|participants?|results?|findings?|we (?:show|find|report))\b|研究|实验|参与者|结果|发现|显示",
            re.I,
        )
        for index in range(title_end + 1, len(lines)):
            line = lines[index].strip()
            words = re.findall(r"[A-Za-z]+", line)
            cjk_chars = re.findall(r"[\u4e00-\u9fff]", line)
            marker_line = next(
                (i for i in range(index, min(index + 4, len(lines))) if abstract_markers.search(lines[i])),
                None,
            )
            if marker_line is not None:
                line_indent = len(lines[index]) - len(lines[index].lstrip())
                marker_indent = len(lines[marker_line]) - len(lines[marker_line].lstrip())
                has_enough_text = len(words) >= 10 or len(cjk_chars) >= 30
                if len(line) >= 70 and has_enough_text and abs(line_indent - marker_indent) <= 2:
                    abstract_start = index
                    break
        if abstract_start is None:
            return None

        abstract_indent = len(lines[abstract_start]) - len(lines[abstract_start].lstrip())
        body_start = None
        for index in range(abstract_start + 1, len(lines)):
            line = lines[index]
            indent = len(line) - len(line.lstrip())
            columns = [part.strip() for part in re.split(r"\s{3,}", line.strip())]
            two_column_line = len([part for part in columns if len(part) >= 20]) >= 2
            if indent <= abstract_indent - 3 and (len(line.strip()) >= 80 or two_column_line):
                body_start = index
                break
        if body_start is None:
            return None

        abstract = " ".join(line.strip() for line in lines[abstract_start:body_start] if line.strip())
        abstract = re.sub(r"(?<=\w)-\s+(?=\w)", "", abstract)
        abstract = abstract.translate(str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}))
        abstract = re.sub(r"\s+", " ", abstract).strip()
        words = re.findall(r"\b[A-Za-z]+\b", abstract)
        cjk_chars = re.findall(r"[\u4e00-\u9fff]", abstract)
        markers = re.search(
            r"\b(?:investigat\w*|examin\w*|stud(?:y|ies)|experiments?|participants?|results?|findings?|we (?:show|find|report))\b",
            abstract,
            re.I,
        ) or re.search(r"研究|实验|参与者|结果|发现|显示", abstract)
        adequate_length = 60 <= len(words) <= 250 or 100 <= len(cjk_chars) <= 600
        sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", abstract))
        if not (adequate_length and sentence_count >= 2 and markers):
            return None
        return abstract

    def _bound_source_pdf_abstract(self, manager: WikiSourceManager, item_key: str) -> dict[str, str | None] | None:
        matches = [
            source for source in manager.list()
            if str(source.get("zotero_item_key") or "").upper() == item_key.upper()
        ]
        if len(matches) != 1:
            return None

        source_path = manager.sources_dir / matches[0]["file"]
        metadata, _ = frontmatter(source_path.read_text(encoding="utf-8"))
        raw_path = str(metadata.get("raw_path") or "").strip()
        if not raw_path or Path(raw_path).suffix.lower() != ".pdf":
            return None

        root = manager.wiki_root.resolve()
        pdf_path = (root / raw_path).resolve()
        try:
            pdf_path.relative_to(root)
        except ValueError:
            return None
        if not pdf_path.is_file():
            return None

        extracted = self._extract_pdf(str(pdf_path), max_pages=3)
        if not extracted.get("success"):
            return {
                "abstract": None,
                "path": raw_path,
                "error": str(extracted.get("error") or "PDF 文本提取失败"),
            }
        abstract = self._abstract_section("\n".join(extracted.get("page_texts") or []))
        if not abstract:
            layout_pages = extracted.get("layout_page_texts") or []
            if layout_pages:
                abstract = self._unlabelled_front_page_abstract(
                    layout_pages[0], str(metadata.get("title") or matches[0].get("title") or "")
                )
        if not abstract:
            ocr_result = self._extract_pdf(str(pdf_path), ocr=True, max_pages=3)
            if not ocr_result.get("success"):
                return {
                    "abstract": None,
                    "path": raw_path,
                    "error": str(ocr_result.get("error") or "PDF OCR 失败"),
                }
            ocr_text = "\n".join(
                str(page.get("text") or "") for page in ocr_result.get("image_ocr") or []
            )
            abstract = self._abstract_section(ocr_text)
        if not abstract:
            return {
                "abstract": None,
                "path": Path(raw_path).as_posix(),
                "error": str(ocr_result.get("image_ocr_error") or "前几页未识别到可用摘要"),
            }
        return {"abstract": abstract, "path": Path(raw_path).as_posix(), "error": None}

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
        argument_abstract = str(abstract or "").strip()
        zotero_abstract = str((item.get("data") or {}).get("abstractNote") or "").strip()
        pdf_evidence = None
        if not argument_abstract and not zotero_abstract:
            pdf_evidence = self._bound_source_pdf_abstract(manager, item["key"])
        pdf_abstract = pdf_evidence.get("abstract") if pdf_evidence else None
        evidence = argument_abstract or zotero_abstract or pdf_abstract or ""
        abstract_source = (
            "argument_abstract" if argument_abstract else
            "zotero_abstract" if zotero_abstract else
            "source_pdf_abstract" if pdf_abstract else None
        )
        result = {
            "success": False,
            "action": "summarize",
            "item_key": item["key"],
            "input_priority": ["argument_abstract", "zotero_abstract", "bound_source_pdf_abstract"],
            "abstract_source": abstract_source,
            "abstract_evidence_path": pdf_evidence.get("path") if pdf_abstract else None,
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
            result["error"] = "No abstract found in Zotero or the uniquely bound source PDF; provide --abstract to summarize"
            result["errors"].append(result["error"])
            if pdf_evidence and pdf_evidence.get("error"):
                result["errors"].append({
                    "code": "source-pdf-extraction-failed",
                    "message": pdf_evidence["error"],
                })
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
