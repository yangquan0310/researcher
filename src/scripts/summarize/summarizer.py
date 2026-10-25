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

    PDF_ABSTRACT_SCAN_PAGES = 12
    TEXT_ABSTRACT_SCAN_CHARS = 1_000_000
    SUMMARY_TARGET_CHARS = 60
    SUMMARY_MAX_CHARS = 80
    SUMMARY_COMPRESSION_RETRIES = 3
    SUMMARY_FINAL_COMPRESSION_RETRIES = 3
    LANGUAGE_REPAIR_RETRIES = 2
    ENGLISH_NAME_PARTICLES = {"al", "da", "de", "del", "den", "der", "di", "du", "la", "le", "van", "von"}

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or config()
        wiki_root = self.cfg.get("manage", self.cfg).get("wiki_root")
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
    def _source_type(item_type: str, title: str = "", abstract: str = "") -> str:
        mapping = {
            "journalArticle": "paper",
            "conferencePaper": "paper",
            "book": "book",
            "bookSection": "book-chapter",
            "preprint": "preprint",
            "report": "report",
            "thesis": "thesis",
        }
        source_type = mapping.get(item_type, "paper")
        if item_type != "journalArticle":
            return source_type

        normalize = lambda value: re.sub(r"[‐‑‒–—−]", "-", str(value or "").casefold())
        title_text = normalize(title)
        abstract_text = normalize(abstract)
        combined = f"{title_text}\n{abstract_text}"
        if re.search(r"\bmeta[- ]anal(?:ysis|yses|ytic|ytical)\b|荟萃分析|元分析", combined):
            return "meta-analysis"
        if re.search(r"\breview\b|综述", title_text) or re.search(
            r"\b(systematic|scoping|narrative|literature) review\b|\breview article\b|系统综述|范围综述|叙述性综述",
            abstract_text,
        ):
            return "review"
        return source_type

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
            or data.get("university")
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
            "thesis_type": str(data.get("thesisType") or "").strip() or None,
            "zotero_item_key": item.get("key") or None,
            "zotero_citekey": item.get("citekey") or None,
            "zotero_item_type": data.get("itemType") or None,
        }

    def _yaml(
        self,
        item: dict,
        bibliography: dict,
        attachment: dict | None,
        abstract: str = "",
    ) -> dict:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        item_type = str(bibliography["zotero_item_type"] or "")
        source_type = self._source_type(item_type, bibliography.get("title") or "", abstract)
        item_key = str(item.get("key") or "")
        existing = self._existing_source_metadata(item_key)
        existing_type = self._existing_source_type(item_key, item_type)
        if existing_type:
            source_type = existing_type
        yaml_data = {
            "title": bibliography["title"],
            "pageType": "source",
            "id": existing.get("id") or self._source_id(item_key, bibliography["title"] or ""),
            "createdAt": existing.get("createdAt") or now,
            "updatedAt": now,
            "zotero_item_key": item_key,
            "zotero_type": source_type,
        }
        reserved = {
            "title", "pageType", "id", "createdAt", "updatedAt", "zotero_item_key",
            "zotero_type", "raw_path", "zotero_citekey", "aliases",
            "zotero_attachment_key", "sourceIds",
        }
        raw_path = self._valid_raw_path(existing.get("raw_path"))
        if raw_path:
            yaml_data["raw_path"] = raw_path
        yaml_data.update({key: value for key, value in existing.items() if key not in reserved})
        citekey = bibliography["zotero_citekey"] or existing.get("zotero_citekey")
        if citekey:
            yaml_data["zotero_citekey"] = citekey
        aliases = existing.get("aliases")
        aliases = list(aliases) if isinstance(aliases, list) else ([aliases] if aliases else [])
        title = bibliography["title"]
        if title and title not in aliases:
            aliases.append(title)
        if aliases:
            yaml_data["aliases"] = aliases
        if attachment:
            yaml_data["zotero_attachment_key"] = attachment.get("key")
        return yaml_data

    def _existing_source_metadata(self, item_key: str) -> dict:
        if not item_key or not self.sources_dir.exists():
            return {}

        matches = []
        for path in self.sources_dir.rglob("*.md"):
            if path.name.startswith("_"):
                continue
            metadata, _ = frontmatter(path.read_text(encoding="utf-8"))
            if str(metadata.get("zotero_item_key") or "").upper() == item_key.upper():
                matches.append(metadata)
        return matches[0] if len(matches) == 1 else {}

    @staticmethod
    def _valid_raw_path(value: object) -> str | None:
        raw_path = str(value or "").strip()
        path = Path(raw_path)
        if not raw_path or path.is_absolute() or ".." in path.parts:
            return None
        return path.as_posix()

    def _existing_source_raw_path(self, item_key: str) -> str | None:
        return self._valid_raw_path(self._existing_source_metadata(item_key).get("raw_path"))

    def _existing_source_type(self, item_key: str, item_type: str) -> str | None:
        allowed = {
            "journalArticle": {"paper", "review", "meta-analysis"},
            "report": {"report", "lecture-notes"},
            "manuscript": {"paper", "review", "meta-analysis", "preprint", "lecture-notes", "report", "thesis"},
        }.get(item_type, set())
        if not item_key or not allowed:
            return None
        value = str(self._existing_source_metadata(item_key).get("zotero_type") or "").strip()
        return value if value in allowed else None

    def _call_deepseek(self, abstract: str) -> dict:
        settings = self.cfg.get("summarize") or self.cfg.get("deepseek") or {}
        api_key = str(settings.get("api_key") or os.environ.get("SUMMARIZE_API_KEY") or "").strip()
        if not api_key or api_key.startswith("${"):
            raise RuntimeError("Summarize API key is not configured; set SUMMARIZE_API_KEY in the environment or local .env")

        base_url = str(settings.get("api_base") or "https://api.deepseek.com").rstrip("/")
        system_prompt = (
            "你是严谨的科研助手。只能依据提供的摘要文本，不得补充文本中没有的事实。"
            "摘要文本可能来自用户参数、Zotero 条目或 source raw PDF 中明确标记的摘要段。"
            "必须返回 JSON 对象，且仅含 one_sentence_summary 和 key_points。"
            f"one_sentence_summary 为中文 1-2 句，控制在 30-{self.SUMMARY_TARGET_CHARS} 字为宜，硬上限 {self.SUMMARY_MAX_CHARS} 字；key_points 为 3-7 条中文字符串。"
            "一句话总结只保留核心结论、必要对象和限定，不要罗列背景、方法、工具、全部变量或一般倡议。"
            "一句话总结必须突出摘要中最重要的结论或发现；实证研究如摘要包含结果，应优先概括主要结果及其含义，不能只复述研究主题、目的或比较设计。"
            "理论或方法论文应概括核心主张或贡献；摘要未提供结果时，不得推断或补造。"
            "说明性内容必须使用中文；只允许保留必要的人名、专名、模型名、缩写和标识符，不得夹杂英文连接词、副词或解释性短语。"
            "必须保留原摘要的判断强度、范围、限定条件和不确定性；不得夸大结论。"
            "领域构念须按原文语境准确翻译并保持一致；在社会评价语境中，assertiveness 应译为“主张性”，不得译为“自信”。"
        )
        payload = {
            "model": settings.get("model") or "deepseek-chat",
            "temperature": 0.2,
            "max_tokens": 800,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"请依据以下摘要文本返回 JSON：\n\n{abstract}"},
            ],
        }
        timeout = int(settings.get("timeout") or 60)
        raw = self._deepseek_completion(base_url, api_key, timeout, payload)
        summary, points = self._parse_deepseek_summary(raw)
        language_repair_attempts = 0
        compression_repair_attempts = 0
        final_compression_attempts = 0
        while True:
            needs_language_repair = self._has_untranslated_english_prose([summary, *points])
            needs_compression = self._summary_character_count(summary) > self.SUMMARY_MAX_CHARS
            if not needs_language_repair and not needs_compression:
                break

            corrections = []
            if needs_language_repair and language_repair_attempts < self.LANGUAGE_REPAIR_RETRIES:
                corrections.append(
                    "只把 JSON 中夹杂的普通英文行文改为中文；保留人名、专名、模型名、缩写、数字和全部事实。"
                )
            if needs_compression and compression_repair_attempts < self.SUMMARY_COMPRESSION_RETRIES:
                corrections.append(
                    f"重新组织 one_sentence_summary，目标不超过 {self.SUMMARY_TARGET_CHARS} 个非空白字符，绝对不得超过 {self.SUMMARY_MAX_CHARS} 个；每个汉字、字母、数字和标点各计 1 个字符。优先保留核心结论和必要限定，删除背景、设计细节、工具及一般倡议；不得直接截断或加入摘要没有的内容。"
                )
            elif needs_compression and final_compression_attempts < self.SUMMARY_FINAL_COMPRESSION_RETRIES:
                corrections.append(
                    f"这是最终压缩：将 one_sentence_summary 改写为尽可能简洁的单句，目标不超过 35 个非空白字符且绝对不得超过 {self.SUMMARY_MAX_CHARS} 个。只保留核心结论、必要对象与不可省略的限定；可删除次要结论、背景、方法和一般倡议。输出前逐字检查字符数，超过目标就继续缩短。不得逐项复述摘要、直接截断或加入新事实。"
                )
            if not corrections:
                break

            repair_payload = dict(payload)
            repair_payload["messages"] = [
                {
                    "role": "system",
                    "content": system_prompt + "这次是输出修正：不得改变结论、范围或事实。",
                },
                {
                    "role": "user",
                    "content": (
                        "请按要求修正下列 JSON，仍只返回规定结构的 JSON，不要解释：\n- "
                        + "\n- ".join(corrections)
                        + "\n\n"
                        + json.dumps({"one_sentence_summary": summary, "key_points": points}, ensure_ascii=False)
                    ),
                },
            ]
            raw = self._deepseek_completion(base_url, api_key, timeout, repair_payload)
            summary, points = self._parse_deepseek_summary(raw)
            if needs_language_repair and language_repair_attempts < self.LANGUAGE_REPAIR_RETRIES:
                language_repair_attempts += 1
            if needs_compression:
                if compression_repair_attempts < self.SUMMARY_COMPRESSION_RETRIES:
                    compression_repair_attempts += 1
                elif final_compression_attempts < self.SUMMARY_FINAL_COMPRESSION_RETRIES:
                    final_compression_attempts += 1

        if self._has_untranslated_english_prose([summary, *points]):
            raise RuntimeError("DeepSeek summary still contains untranslated English prose after two language-only retries")
        if self._summary_character_count(summary) > self.SUMMARY_MAX_CHARS:
            last_count = self._summary_character_count(summary)
            raise RuntimeError(
                f"DeepSeek one_sentence_summary still exceeds {self.SUMMARY_MAX_CHARS} characters after "
                f"{self.SUMMARY_COMPRESSION_RETRIES} regular and {self.SUMMARY_FINAL_COMPRESSION_RETRIES} final "
                f"compression retries (last candidate: {last_count} characters)"
            )
        return {"one_sentence_summary": summary, "key_points": [point.strip() for point in points][:7]}

    @staticmethod
    def _summary_character_count(summary: str) -> int:
        return sum(not character.isspace() for character in summary)

    @staticmethod
    def _deepseek_completion(base_url: str, api_key: str, timeout: int, payload: dict) -> dict:
        request = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"DeepSeek request failed: HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"DeepSeek request failed: {exc.reason}") from exc

    @staticmethod
    def _parse_deepseek_summary(raw: dict) -> tuple[str, list[str]]:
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
        return summary, [point.strip() for point in points]

    @classmethod
    def _has_untranslated_english_prose(cls, values: list[str]) -> bool:
        text = "\n".join(values)
        words = re.findall(r"(?<![A-Za-z])[a-z][a-z'-]{2,}(?![A-Za-z])", text)
        return any(word.casefold() not in cls.ENGLISH_NAME_PARTICLES for word in words)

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

    @staticmethod
    def _abstract_text_quality(text: str) -> tuple[int, int, int]:
        latin_tokens = re.findall(r"[A-Za-z]+(?:['’\-][A-Za-z]+)*|\d+", text)
        long_token_penalty = sum(max(0, len(token) - 24) for token in latin_tokens)
        longest_token = max((len(token) for token in latin_tokens), default=0)
        return len(latin_tokens) - long_token_penalty, len(text.split()), -longest_token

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
                "pdfplumber_page_texts": [],
                "image_ocr": [],
            }
            try:
                import pdfplumber

                with pdfplumber.open(p) as pdf:
                    layout_pages = pdf.pages[:max_pages] if max_pages is not None else pdf.pages
                    result["pdfplumber_page_texts"] = [
                        page.extract_text(x_tolerance=1.5) or "" for page in layout_pages
                    ]
                    result["layout_page_texts"] = [
                        page.extract_text(layout=True) or "" for page in layout_pages
                    ]
            except Exception:
                result["pdfplumber_page_texts"] = []
                result["layout_page_texts"] = []
            if ocr and page_texts:
                try:
                    import shutil
                    import subprocess
                    import tempfile

                    tesseract_executable = shutil.which("tesseract")
                    if not tesseract_executable:
                        result["image_ocr_error"] = (
                            "未找到 Tesseract OCR 可执行文件；请安装 Tesseract，"
                            "或传入已核验的 --abstract。"
                        )
                        return result

                    import pypdfium2 as pdfium

                    languages_result = subprocess.run(
                        [tesseract_executable, "--list-langs"],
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
                                [tesseract_executable, str(image_path), "stdout", "-l", ocr_language],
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
                except FileNotFoundError as e:
                    missing = Path(str(e.filename or "")).name.lower()
                    if missing in {"tesseract", "tesseract.exe"}:
                        result["image_ocr_error"] = (
                            "未找到 Tesseract OCR 可执行文件；请安装 Tesseract，"
                            "或传入已核验的 --abstract。"
                        )
                    else:
                        result["image_ocr_error"] = str(e)
                except Exception as e:
                    result["image_ocr_error"] = str(e)
            return result
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def _abstract_section(text: str) -> str | None:
        inline_start = re.search(
            r"(?im)^[ \t]*(?:abstract|[\[［【(（]?[ \t]*摘[ \t\u3000]*要[\]］】)）]?)[ \t]*"
            r"(?::|：|[ \t\u3000]+)(?P<inline>\S.*)$",
            text,
        )
        if inline_start:
            body = inline_start.group("inline") + "\n" + text[inline_start.end():]
        else:
            start = re.search(r"(?im)^[ \t]*(?:abstract|[\[［【(（]?[ \t]*摘[ \t\u3000]*要[\]］】)）]?)[ \t]*:?\s*$", text)
            if not start:
                return Summarizer._structured_abstract_section(text)
            body = text[start.end():]
        end_pattern = re.compile(
            r"(?im)(?P<label>^\s*(?:keywords?|key\s+words?|key\s+points?)\b\s*:?.*$|"
            r"^\s*[\[［【(（]?\s*(?:关键词|关键字)\s*[\]］】)）]?\s*:?.*$|"
            r"(?<=[。！？.!?])[ \t\u3000]+(?:关键词|关键字)\s*(?::|：)?[^\r\n]*|"
            r"^\s*(?:/?C?\d{4,8}|(?:[©Ó]|\(C\)|\(c\))?\s*(?:19|20)\d{2})\s+"
            r"[^\r\n]{1,120}\ball rights reserved\.?\s*$|"
            r"^\s*(?:\d+(?:\.\d+)*\s+)?introduction\b.*$|"
            r"^\s*[一二三四五六七八九十]+[、.．]\s*引言.*$)|"
            r"(?P<pipe_keywords>^\s*[^|\r\n]{1,60}(?:\s*\|\s*[^|\r\n]{1,60}){2,8}\s*$)",
            re.I | re.M,
        )
        end = None
        for match in end_pattern.finditer(body):
            if match.lastgroup == "pipe_keywords":
                preceding_words = re.findall(r"\b[A-Za-z]+\b", body[:match.start()])
                preceding_cjk = re.findall(r"[\u4e00-\u9fff]", body[:match.start()])
                if len(preceding_words) < 40 and len(preceding_cjk) < 40:
                    continue
            end = match
            break
        if not end:
            return None
        abstract = body[:end.start()]
        abstract = re.sub(r"/?C?\d{4,8}\s+Elsevier Inc\.\s*All rights reserved\.?", "", abstract, flags=re.I)
        abstract = re.sub(
            r"(?im)^[ \t]*(?:硕士|博士)学位论文[ \t]*\n[ \t]*[IVXLCDM]+[ \t]*$",
            "",
            abstract,
        )
        abstract = re.sub(r"(?<=\w)-\s+(?=\w)", "", abstract)
        abstract = abstract.translate(str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}))
        abstract = re.sub(r"\s+", " ", abstract).strip()
        return abstract or None

    @staticmethod
    def _structured_abstract_section(text: str) -> str | None:
        """Extract a structured abstract whose section labels replace an Abstract heading."""
        headings = re.compile(
            r"(?im)^\s*(?P<label>Introduction|Background|Objectives?|Purpose|Aims?|"
            r"Materials\s+and\s+Methods?|Methods?|Methodology|Design|Participants?|"
            r"Results?|Findings?|Discussion|Conclusions?|Implications?|Clinical\s+Relevance|"
            r"研究背景|背景|研究目的|目的|研究方法|材料与方法|对象与方法|方法|"
            r"研究结果|结果|讨论|研究结论|结论)\s*[:：]\s*"
        )
        keywords = re.search(r"(?im)^\s*(?:keywords?|key\s+words?|关键词)\s*[:：]?.*$", text)
        body = text[:keywords.start()] if keywords else text
        matches = list(headings.finditer(body))
        if len(matches) < 3 or matches[0].start() > 3000:
            return None

        labels = [re.sub(r"[^a-z\u4e00-\u9fff]", "", match.group("label").casefold()) for match in matches]
        has_results = any(label in {"result", "results", "finding", "findings", "研究结果", "结果"} for label in labels)
        has_context_or_method = any(
            label in {
                "introduction", "background", "objective", "objectives", "purpose", "aim", "aims",
                "method", "methods", "methodology", "materialsandmethod", "materialsandmethods",
                "design", "participants", "研究背景", "背景", "研究目的", "目的", "研究方法",
                "材料与方法", "对象与方法", "方法",
            }
            for label in labels
        )
        if not has_results or not has_context_or_method:
            return None

        sections = []
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
            section_text = body[match.end():end].strip()
            if section_text:
                sections.append(f"{match.group('label').strip()}: {section_text}")
        abstract = " ".join(sections)
        abstract = re.sub(r"(?<=\w)-\s+(?=\w)", "", abstract)
        abstract = abstract.translate(str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}))
        abstract = re.sub(r"\s+", " ", abstract).strip()
        word_count = len(re.findall(r"\b[A-Za-z]+\b", abstract))
        cjk_count = len(re.findall(r"[\u4e00-\u9fff]", abstract))
        if word_count < 40 and cjk_count < 80:
            return None
        return abstract or None

    @staticmethod
    def _unlabelled_text_front_page_abstract(text: str, title: str) -> str | None:
        """Extract a front-page abstract bounded by the title and first body heading."""
        lines = (text or "").splitlines()
        normalize = lambda value: re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", value.casefold())
        normalized_title = normalize(title)
        if not normalized_title:
            return None

        title_end = None
        for start in range(len(lines)):
            parts = []
            for end in range(start, min(start + 12, len(lines))):
                if lines[end].strip():
                    parts.append(lines[end].strip())
                candidate = normalize(" ".join(parts))
                if normalized_title in candidate:
                    title_end = end
                    break
                if len(candidate) > len(normalized_title) + 40:
                    break
            if title_end is not None:
                break
        if title_end is None:
            return None

        heading = re.compile(
            r"(?i)^\s*(?:(?:[ivxlcdm]+|\d+(?:\.\d+)*)[.)]?\s+)?"
            r"(?:introduction|background|literature\s+review|method(?:s|ology)?|"
            r"materials\s+and\s+methods?|results?|discussion|conclusions?|"
            r"引言|绪论|研究背景|研究方法|方法|研究结果|结果|讨论|结论)\s*\.?\s*$"
        )
        body_heading = next(
            (index for index in range(title_end + 1, len(lines)) if heading.match(lines[index])),
            None,
        )
        keyword_line = re.compile(
            r"(?i)^\s*(?:keywords?|key\s+words?|key\s+points?|关键词|关键字)\b\s*:?.*$|"
            r"^\s*[^|\r\n]{1,60}(?:\s*\|\s*[^|\r\n]{1,60}){2,8}\s*$"
        )
        keyword_end = next(
            (index for index in range(title_end + 1, len(lines)) if keyword_line.match(lines[index])),
            None,
        )
        boundaries = [index for index in (body_heading, keyword_end) if index is not None]
        if not boundaries:
            return None

        block_end = min(boundaries)
        block = [line.strip() for line in lines[title_end + 1:block_end] if line.strip()]
        affiliation = re.compile(
            r"\b(?:university|department|school|institute|college|faculty|email|orcid)\b|"
            r"大学|学院|研究所|电子邮箱|通讯地址",
            re.I,
        )
        while block:
            first = block[0]
            words = re.findall(r"[A-Za-z]+", first)
            author_tokens = [
                token.strip(",;") for token in first.replace("&", " and ").split()
                if token.casefold() != "and"
            ]
            looks_like_author = (
                2 <= len(author_tokens) <= 14
                and not re.search(r"[.!?。！？]$", first)
                and all(
                    re.fullmatch(r"(?:[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)*\d*|[A-Z]\.\d*|[A-Z]{2,}\d*)", token)
                    for token in author_tokens
                )
            )
            looks_like_affiliation = (
                len(first) < 180
                and len(words) <= 20
                and affiliation.search(first)
                and not re.search(r"[.!?。！？]$", first)
            )
            if looks_like_author or looks_like_affiliation:
                block.pop(0)
                continue
            break
        if not block:
            return None

        abstract = " ".join(block)
        abstract = re.sub(r"(?<=\w)-\s+(?=\w)", "", abstract)
        abstract = abstract.translate(str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}))
        abstract = re.sub(r"\s+", " ", abstract).strip()
        words = re.findall(r"\b[A-Za-z]+\b", abstract)
        cjk_chars = re.findall(r"[\u4e00-\u9fff]", abstract)
        sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", abstract))
        markers = re.search(
            r"\b(?:research|study|studies|article|paper|investigat\w*|examin\w*|"
            r"we\s+(?:show|find|report|argue|propose|enumerate)|propos\w*|model|framework|results?)\b|"
            r"研究|实验|结果|发现|显示|提出|模型",
            abstract,
            re.I,
        )
        adequate_length = 60 <= len(words) <= 250 or 100 <= len(cjk_chars) <= 600
        if not (adequate_length and sentence_count >= 2 and markers):
            return None
        return abstract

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
            candidate_lines = []
            for end in range(start, min(start + 12, len(lines))):
                if lines[end].strip():
                    candidate_lines.append(lines[end].strip())
                candidate = normalize(" ".join(candidate_lines))
                if normalized_title in candidate:
                    title_end = end
                    break
                if len(candidate) > len(normalized_title) + 40:
                    break
            if title_end is not None:
                break
        if title_end is None:
            return None

        abstract_start = None
        abstract_markers = re.compile(
            r"\b(?:investigat\w*|examin\w*|stud(?:y|ies)|experiments?|participants?|results?|findings?|"
            r"we (?:show|find|report|argue|propose)|propos\w*|present\w*|develop\w*|formulat\w*|"
            r"theor\w*|model|framework|this (?:paper|article))\b|研究|实验|参与者|结果|发现|显示|提出|理论|模型",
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
        for index in range(abstract_start + 1, len(lines) - 1):
            if lines[index].strip() or lines[index + 1].strip():
                continue
            candidate = " ".join(
                line.strip() for line in lines[abstract_start:index] if line.strip()
            )
            candidate = re.sub(r"(?<=\w)-\s+(?=\w)", "", candidate)
            candidate = re.sub(r"\s+", " ", candidate).strip()
            words = re.findall(r"\b[A-Za-z]+\b", candidate)
            cjk_chars = re.findall(r"[\u4e00-\u9fff]", candidate)
            sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", candidate))
            if (60 <= len(words) <= 250 or 100 <= len(cjk_chars) <= 600) and sentence_count >= 2:
                body_start = index
                break
        if body_start is None:
            for index in range(abstract_start + 1, len(lines) - 1):
                fragment = re.sub(r"[^A-Za-z]", "", lines[index].strip())
                following = lines[index + 1].strip()
                candidate = " ".join(
                    line.strip() for line in lines[abstract_start:index] if line.strip()
                )
                candidate = re.sub(r"(?<=\w)-\s+(?=\w)", "", candidate)
                words = re.findall(r"\b[A-Za-z]+\b", candidate)
                sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", candidate))
                if (
                    len(fragment) <= 2
                    and following[:1].islower()
                    and 60 <= len(words) <= 250
                    and sentence_count >= 2
                ):
                    body_start = index
                    break
        for index in range(abstract_start + 1, len(lines)):
            if body_start is not None:
                break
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
            r"\b(?:investigat\w*|examin\w*|stud(?:y|ies)|experiments?|participants?|results?|findings?|"
            r"we (?:show|find|report|argue|propose)|propos\w*|present\w*|develop\w*|formulat\w*|"
            r"theor\w*|model|framework|this (?:paper|article))\b",
            abstract,
            re.I,
        ) or re.search(r"研究|实验|参与者|结果|发现|显示|提出|理论|模型", abstract)
        adequate_length = 60 <= len(words) <= 250 or 100 <= len(cjk_chars) <= 600
        sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", abstract))
        if not (adequate_length and sentence_count >= 2 and markers):
            return None
        return abstract

    def _bound_source_abstract(self, manager: WikiSourceManager, item_key: str) -> dict[str, str | None] | None:
        matches = [
            source for source in manager.list()
            if str(source.get("zotero_item_key") or "").upper() == item_key.upper()
        ]
        if len(matches) != 1:
            return None

        source_path = manager.sources_dir / matches[0]["file"]
        metadata, _ = frontmatter(source_path.read_text(encoding="utf-8"))
        title_candidates = [metadata.get("title"), matches[0].get("title")]
        aliases = metadata.get("aliases") or []
        title_candidates.extend(aliases if isinstance(aliases, list) else [aliases])
        titles = list(dict.fromkeys(
            str(title).strip() for title in title_candidates if str(title or "").strip()
        ))
        raw_path = str(metadata.get("raw_path") or "").strip()
        suffix = Path(raw_path).suffix.lower()
        if not raw_path or suffix not in {".pdf", ".txt"}:
            return None

        root = manager.wiki_root.resolve()
        pdf_path = (root / raw_path).resolve()
        try:
            pdf_path.relative_to(root)
        except ValueError:
            return None
        if not pdf_path.is_file():
            return None

        if suffix == ".txt":
            try:
                with pdf_path.open("rb") as source_file:
                    raw_text = source_file.read(self.TEXT_ABSTRACT_SCAN_CHARS)
                text = None
                for encoding in ("utf-8-sig", "utf-16", "gb18030"):
                    try:
                        text = raw_text.decode(encoding)
                        break
                    except (UnicodeError, LookupError):
                        continue
                if text is None:
                    text = raw_text.decode("utf-8", errors="replace")
            except OSError as exc:
                return {
                    "abstract": None,
                    "path": raw_path,
                    "error": str(exc),
                    "error_code": "source-text-extraction-failed",
                }

            abstract = self._abstract_section(text)
            if not abstract:
                for title in titles:
                    abstract = self._unlabelled_text_front_page_abstract(text, title)
                    if abstract:
                        break
            if abstract:
                word_count = len(re.findall(r"\b[A-Za-z]+\b", abstract))
                cjk_count = len(re.findall(r"[\u4e00-\u9fff]", abstract))
                sentence_count = len(re.findall(r"[.!?。！？]", abstract))
                if (word_count < 40 and cjk_count < 40) or sentence_count < 2:
                    abstract = None
            if not abstract:
                return {
                    "abstract": None,
                    "path": Path(raw_path).as_posix(),
                    "error": "全文 TXT 中没有找到满足边界与长度校验的摘要",
                    "error_code": "source-text-abstract-not-found",
                }
            return {
                "abstract": abstract,
                "path": Path(raw_path).as_posix(),
                "error": None,
                "source_type": "text",
            }

        extracted = self._extract_pdf(
            str(pdf_path), max_pages=self.PDF_ABSTRACT_SCAN_PAGES
        )
        if not extracted.get("success"):
            return {
                "abstract": None,
                "path": raw_path,
                "error": str(extracted.get("error") or "PDF 文本提取失败"),
                "error_code": "source-pdf-extraction-failed",
            }
        abstract_candidates = []
        for page_texts in (
            extracted.get("page_texts") or [],
            extracted.get("pdfplumber_page_texts") or [],
        ):
            candidate = self._abstract_section("\n".join(page_texts))
            if candidate and candidate not in abstract_candidates:
                abstract_candidates.append(candidate)
        abstract = max(abstract_candidates, key=self._abstract_text_quality) if abstract_candidates else None
        if not abstract:
            page_texts = extracted.get("page_texts") or []
            if page_texts:
                for title in titles:
                    abstract = self._unlabelled_text_front_page_abstract(page_texts[0], title)
                    if abstract:
                        break
        if not abstract:
            layout_pages = extracted.get("layout_page_texts") or []
            if layout_pages:
                for title in titles:
                    abstract = self._unlabelled_front_page_abstract(layout_pages[0], title)
                    if abstract:
                        break
        if not abstract:
            ocr_result = self._extract_pdf(
                str(pdf_path), ocr=True, max_pages=self.PDF_ABSTRACT_SCAN_PAGES
            )
            if not ocr_result.get("success"):
                return {
                    "abstract": None,
                    "path": raw_path,
                    "error": str(ocr_result.get("error") or "PDF OCR 失败"),
                    "error_code": "source-pdf-ocr-failed",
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
                "error_code": "source-pdf-ocr-failed" if ocr_result.get("image_ocr_error") else "source-pdf-abstract-not-found",
            }
        return {
            "abstract": abstract,
            "path": Path(raw_path).as_posix(),
            "error": None,
            "source_type": "pdf",
        }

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
        zotero_abstract_truncated = bool(zotero_abstract and re.search(r"(?:\.{3,}|…+|⋯+)\s*$", zotero_abstract))
        source_evidence = None
        if not argument_abstract and (not zotero_abstract or zotero_abstract_truncated):
            source_evidence = self._bound_source_abstract(manager, item["key"])
        source_abstract = source_evidence.get("abstract") if source_evidence else None
        usable_zotero_abstract = zotero_abstract if not zotero_abstract_truncated else ""
        evidence = argument_abstract or usable_zotero_abstract or source_abstract or ""
        abstract_source = (
            "argument_abstract" if argument_abstract else
            "zotero_abstract" if usable_zotero_abstract else
            f"source_{source_evidence.get('source_type', 'pdf')}_abstract" if source_abstract and source_evidence else None
        )
        result = {
            "success": False,
            "action": "summarize",
            "item_key": item["key"],
            "input_priority": ["argument_abstract", "zotero_abstract", "bound_source_pdf_or_text_abstract"],
            "abstract_source": abstract_source,
            "zotero_abstract": zotero_abstract or None,
            "zotero_abstract_truncated": zotero_abstract_truncated,
            "abstract_evidence_path": source_evidence.get("path") if source_abstract and source_evidence else None,
            "yaml": self._yaml(item, bibliography, attachment, evidence),
            "bibliography": bibliography,
            "abstract": evidence or None,
            "zotero_attachment": attachment,
            "deepseek": {"model": (self.cfg.get("summarize") or self.cfg.get("deepseek") or {}).get("model") or "deepseek-chat", "success": False},
            "one_sentence_summary": None,
            "key_points": [],
            "errors": [],
        }
        if not evidence:
            result["error"] = (
                "Zotero abstract appears truncated and no complete abstract was found in the uniquely bound source PDF or TXT; provide a verified --abstract"
                if zotero_abstract_truncated else
                "No abstract found in Zotero or the uniquely bound source PDF/TXT; provide --abstract to summarize"
            )
            result["errors"].append(result["error"])
            if zotero_abstract_truncated:
                result["errors"].append({
                    "code": "zotero-abstract-truncated",
                    "message": "Zotero abstract ends with an ellipsis; it was not used as complete evidence.",
                })
            if source_evidence and source_evidence.get("error"):
                result["errors"].append({
                    "code": source_evidence.get("error_code") or "source-file-abstract-not-found",
                    "message": source_evidence["error"],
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
