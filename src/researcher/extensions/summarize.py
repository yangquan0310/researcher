"""按 Zotero 条目生成题录、唯一来源的证据和结构化摘要。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from researcher.extensions import deepseek
from researcher.extensions.zotero.client import ZoteroClient
from researcher.extensions.zotero.items import ZoteroItems, normalize_key
from researcher.paths import wiki_files, wiki_path, wiki_root
from researcher.reading import layout, pdf, quality
from researcher.reading.abstract import pdf_text_abstract, select_pdf_page_abstract
from researcher.reading.text import text_file_abstract
from researcher.reading.xml import xml_file_abstract
from researcher.wiki.frontmatter import frontmatter


@dataclass(frozen=True)
class _BoundSource:
    """在同一次扫描中确定来源文件和 YAML，供取证和预览共用。"""

    stem: str
    metadata: dict

    @property
    def slug(self) -> str:
        source_id = str(self.metadata.get("id") or "").strip()
        return source_id.removeprefix("source.") if source_id.startswith("source.") else self.stem

    @property
    def titles(self) -> list[str]:
        aliases = self.metadata.get("aliases") or []
        candidates = [self.metadata.get("title"), *(aliases if isinstance(aliases, list) else [aliases])]
        return list(dict.fromkeys(str(title).strip() for title in candidates if str(title or "").strip()))


def _checked_source(evidence: dict, title: str | None = None) -> dict:
    """拒绝不合格的文件候选并保留文件名和原因。"""
    candidate = evidence.get("abstract")
    damage = quality.abstract_corruption(candidate)
    if not damage and evidence.get("error_code") != "source-pdf-text-mapping-corrupted":
        if candidate and not quality.usable_abstract(candidate, title):
            return {
                **evidence,
                "abstract": None,
                "error": "绑定来源文件中的摘要缺少实质内容或疑似截断，未用于生成摘要",
                "error_code": f"source-{evidence.get('source_type', 'pdf')}-abstract-not-found",
            }
        return evidence
    return {
        **evidence,
        "abstract": None,
        "error": (
            "绑定来源文件中的摘要文本存在连续孤立拉丁字母，疑似词内空格损坏，未将其用于生成摘要"
            if damage == "spacing" else "绑定来源文件中的摘要文本疑似含有 PDF 提取损坏，未将其用于生成摘要"
        ),
        "error_code": "source-abstract-ocr-corrupted",
    }


def _pdf_candidates(extracted: dict, titles: list[str], allow_unlabelled: bool) -> Iterator[str | None]:
    """按阅读层的页序、版面和标题依次尝试，命中合格候选后停止。"""
    page_texts = extracted.get("page_texts") or []
    pdfplumber_page_texts = extracted.get("pdfplumber_page_texts") or []
    layout_pages = extracted.get("layout_page_texts") or []
    yield select_pdf_page_abstract(
        page_texts,
        pdfplumber_page_texts,
        extracted.get("column_page_abstracts") or [],
        title=titles[0] if titles else None,
    )
    text_pages = pdfplumber_page_texts or page_texts
    if layout_pages and text_pages:
        yield layout.labeled_layout_abstract(text_pages[0], layout_pages[0])
    if not allow_unlabelled:
        return
    for page_index, page_text in enumerate(page_texts):
        following = page_index + 1
        for title in titles:
            yield layout.unlabelled_pdf_abstract_with_continuation(
                page_text,
                page_texts[following] if following < len(page_texts) else "",
                layout_pages[following] if following < len(layout_pages) else "",
                title,
            )
    if layout_pages:
        for title in titles:
            yield layout.unlabelled_front_page_abstract(layout_pages[0], title)


def _pdf_evidence(abstract: str, raw_path: str) -> dict:
    return {"abstract": abstract, "path": raw_path, "error": None, "source_type": "pdf"}


def _pdf_error(raw_path: str, code: str, message: str) -> dict:
    return {"abstract": None, "path": raw_path, "error": message, "error_code": code}


def _ocr_evidence(source_file: Path, raw_path: str, damage: str | None, title: str | None) -> dict:
    result = pdf.extract_pdf(str(source_file), ocr=True, max_pages=pdf.PDF_ABSTRACT_SCAN_PAGES)
    if result.get("success"):
        abstract = pdf_text_abstract([str(page.get("text") or "") for page in result.get("image_ocr") or []], title)
        note = str(result.get("image_ocr_error") or "")
    else:
        abstract = None
        note = str(result.get("error") or "PDF OCR 失败")
    ocr_damage = quality.abstract_corruption(abstract)
    if abstract and quality.usable_abstract(abstract, title):
        return _pdf_evidence(abstract, raw_path)
    if "mapping" in (damage, ocr_damage):
        code = "source-pdf-text-mapping-corrupted"
        message = "PDF 摘要文本疑似含有字体映射数字残留；未将损坏候选交给模型。"
    elif "spacing" in (damage, ocr_damage):
        code = "source-pdf-text-spacing-corrupted"
        message = "PDF 摘要文本存在连续孤立拉丁字母，疑似词内空格损坏；该候选未作为模型证据。"
    elif note:
        return _pdf_error(raw_path, "source-pdf-ocr-failed", note)
    else:
        return _pdf_error(raw_path, "source-pdf-abstract-not-found", "前几页未识别到可用摘要")
    if note:
        message = f"{message} OCR 回退不可用：{note}"
    return _pdf_error(raw_path, code, message)


class Summarizer:
    """从条目和已绑定的本地证据生成来源页预览。"""

    def __init__(self, cfg: dict):
        self.root = wiki_root(cfg)
        self.zotero = cfg.get("manage", cfg).get("zotero", {})
        self.settings = cfg.get("summarize") or cfg.get("deepseek") or {}

    @staticmethod
    def _authors(creators: list[dict]) -> list[str]:
        """将 Zotero creators 转为 source 页题录使用的稳定显示格式。"""
        authors = []
        for creator in creators:
            if not isinstance(creator, dict) or creator.get("creatorType") != "author":
                continue
            authors.extend(Summarizer._creator_author_names(creator))
        return authors

    @staticmethod
    def _creator_author_names(creator: dict) -> list[str]:
        """修复单个 Zotero creator 中显式合并的两位作者姓名。"""
        given = str(creator.get("firstName") or "").strip()
        family = str(creator.get("lastName") or "").strip()
        if family and given.count(",") == 1:
            first_given, second_given = (part.strip() for part in given.split(",", 1))
            first_parts = first_given.split()
            second_parts = second_given.split()
            if len(first_parts) >= 2 and 1 <= len(second_parts) <= 3:
                first_family = first_parts[-1]
                first_name = ", ".join((first_family, " ".join(first_parts[:-1])))
                second_name = ", ".join((family, second_given))
                return [first_name, second_name]
        name = Summarizer._creator_name(creator)
        return [name] if name else []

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
    def _source_type(item_type: str, title: str = "", abstract: str = "") -> str | None:
        mapping = {
            "journalArticle": "paper",
            "conferencePaper": "paper",
            "book": "book",
            "bookSection": "book-chapter",
            "preprint": "preprint",
            "manuscript": "preprint",
            "report": "report",
            "thesis": "thesis",
        }
        source_type = mapping.get(item_type)
        if source_type is None:
            return None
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

    @staticmethod
    def _safe_bibliography_url(value: object) -> str | None:
        """移除题录 URL 中的认证信息，避免将短期访问凭据返回给调用方。"""
        raw = str(value or "").strip()
        if not raw:
            return None
        try:
            parsed = urlsplit(raw)
        except ValueError:
            return None

        netloc = parsed.netloc.rsplit("@", 1)[-1]
        signature_keys = {
            "signature", "sig", "awsaccesskeyid", "xamzsignature", "xamzcredential",
            "xamzalgorithm", "xamzdate", "xamzexpires", "xamzsignedheaders",
            "xgoogsignature", "xgoogcredential", "xgoogdate", "xgoogexpires",
            "xgoogsignedheaders", "googleaccessid",
        }
        credential_keys = {
            "accesstoken", "auth", "authorization", "bearer", "clientsecret",
            "credential", "password", "passwd", "secret", "token", "apikey",
            "xamzsecuritytoken",
        }
        query_parts = parsed.query.split("&") if parsed.query else []
        normalized_keys = [
            re.sub(r"[^a-z0-9]", "", unquote_plus(part.partition("=")[0]).casefold())
            for part in query_parts
        ]
        if any(key in signature_keys for key in normalized_keys):
            query = ""
        else:
            query = "&".join(
                part for part, key in zip(query_parts, normalized_keys)
                if key not in credential_keys
            )

        fragment = parsed.fragment
        normalized_fragment = re.sub(r"[^a-z0-9]", "", unquote_plus(fragment).casefold())
        if any(key in normalized_fragment for key in credential_keys | signature_keys):
            fragment = ""
        return urlunsplit((parsed.scheme, netloc, parsed.path, query, fragment))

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
            "isbn": str(data.get("ISBN") or identifiers.get("isbn") or "").strip() or None,
            "arxiv": identifiers.get("arxiv") or None,
            "pmid": identifiers.get("pmid") or None,
            "url": self._safe_bibliography_url(data.get("url")),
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
        source: _BoundSource | None,
        abstract: str = "",
    ) -> dict:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        item_type = str(bibliography["zotero_item_type"] or "")
        source_type = self._source_type(item_type, bibliography.get("title") or "", abstract)
        item_key = str(item.get("key") or "")
        existing = source.metadata if source else {}
        existing_type = self._existing_source_type(existing, item_type)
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

    def _unique_source(self, item_key: str) -> _BoundSource | None:
        """仅在所有层级中恰有一项匹配时使用来源页。"""
        key = normalize_key(item_key)
        if not key:
            return None
        match = None
        for path in wiki_files(self.root, self.root / "sources"):
            if path.name.startswith("_") or path.name == "index.md":
                continue
            path = wiki_path(self.root, path, "sources", suffixes={".md"})
            metadata, _ = frontmatter(path.read_text(encoding="utf-8-sig"))
            if normalize_key(metadata.get("zotero_item_key")) != key:
                continue
            if match is not None:
                return None
            match = _BoundSource(path.stem, metadata)
        return match

    @staticmethod
    def _valid_raw_path(value: object) -> str | None:
        raw_path = str(value or "").strip()
        path = Path(raw_path.replace("\\", "/"))
        if not path.parts or path.parts[0] != "raw" or ".." in path.parts or ":" in raw_path:
            return None
        return path.as_posix()

    @staticmethod
    def _existing_source_type(existing: dict, item_type: str) -> str | None:
        allowed = {
            "journalArticle": {"paper", "review", "meta-analysis"},
            "report": {"report", "lecture-notes"},
            "manuscript": {"paper", "review", "meta-analysis", "preprint", "lecture-notes", "report", "thesis"},
        }.get(item_type, set())
        if not allowed:
            return None
        value = str(existing.get("zotero_type") or "").strip()
        return value if value in allowed else None

    def _companion_source_text_abstract(
        self, slug: str, titles: list[str], allow_unlabelled: bool,
    ) -> dict | None:
        if not slug or "/" in slug or "\\" in slug or ":" in slug:
            return None
        rejected = None
        for folder in ("raw", "raw/papers"):
            raw_path = f"{folder}/{slug}-zotero-fulltext.txt"
            path = wiki_path(self.root, raw_path, "raw", suffixes={".txt"})
            if not path.is_file():
                continue
            result = text_file_abstract(path, raw_path, titles, allow_unlabelled=allow_unlabelled)
            if result.get("error_code") == "source-text-abstract-not-found":
                continue
            checked = _checked_source(result, titles[0] if titles else None)
            if checked["abstract"]:
                return checked
            rejected = rejected or checked
        return rejected

    def _bound_source_abstract(
        self, source: _BoundSource | None, allow_unlabelled: bool = True,
    ) -> dict | None:
        if not source or not source.metadata.get("id"):
            return None
        raw_path = self._valid_raw_path(source.metadata.get("raw_path"))
        if not raw_path:
            return None
        suffix = Path(raw_path).suffix.lower()
        if suffix not in {".pdf", ".txt", ".xml", ".nxml", ".jats"}:
            return None
        source_file = wiki_path(self.root, raw_path, "raw")
        if not source_file.is_file():
            return None

        if suffix == ".txt":
            candidate = text_file_abstract(
                source_file, raw_path, source.titles, allow_unlabelled=allow_unlabelled,
            )
        elif suffix == ".pdf":
            return self._pdf_abstract(source_file, raw_path, source, allow_unlabelled)
        else:
            candidate = xml_file_abstract(source_file, raw_path)
        return _checked_source(candidate, source.metadata.get("title"))

    def _pdf_abstract(
        self, source_file: Path, raw_path: str, source: _BoundSource, allow_unlabelled: bool,
    ) -> dict:
        extracted = pdf.extract_pdf(str(source_file), max_pages=pdf.PDF_ABSTRACT_SCAN_PAGES)
        titles = source.titles
        title = titles[0] if titles else None
        damage = None
        if extracted.get("success"):
            candidate = quality.preferred_abstract_candidate(_pdf_candidates(extracted, titles, allow_unlabelled), title)
            if candidate and quality.usable_abstract(candidate, title):
                return _pdf_evidence(candidate, raw_path)
            damage = quality.abstract_corruption(candidate)

        companion = self._companion_source_text_abstract(source.slug, titles, allow_unlabelled)
        if companion and companion.get("abstract"):
            return companion
        if not extracted.get("success"):
            return companion or _pdf_error(
                raw_path, "source-pdf-extraction-failed", str(extracted.get("error") or "PDF 文本提取失败"),
            )
        # 伴随文本损坏本身不触发 OCR。只有 PDF 文本损坏或没有可读文字层才识别图像。
        if damage or not pdf.has_readable_text_layer(extracted):
            ocr = _ocr_evidence(source_file, raw_path, damage, title)
            if ocr.get("abstract") or damage or not companion:
                return ocr
        return companion or _pdf_error(raw_path, "source-pdf-abstract-not-found", "前几页未识别到可用摘要")

    @staticmethod
    def _missing_evidence(result: dict, raw_abstract: object, source_evidence: dict) -> None:
        truncated = result["zotero_abstract_truncated"]
        corrupted = result["zotero_abstract_ocr_corrupted"]
        non_substantive = result["zotero_abstract_non_substantive"]
        if truncated:
            result["error"] = (
                "Zotero abstract appears truncated and no complete abstract was found in the uniquely bound source PDF, TXT, or XML; provide a verified --abstract"
            )
        elif corrupted:
            result["error"] = (
                "Zotero abstract appears OCR-corrupted and no clean abstract was found in the uniquely bound source PDF, TXT, or XML; provide a verified --abstract"
            )
        elif non_substantive:
            result["error"] = (
                "Zotero abstract is bibliographic or otherwise non-substantive and no substantive abstract was found in the uniquely bound source PDF, TXT, or XML; provide a verified --abstract"
            )
        else:
            result["error"] = "No abstract found in Zotero or the uniquely bound source PDF/TXT/XML; provide --abstract to summarize"
        result["errors"].append(result["error"])
        if truncated:
            result["errors"].append({
                "code": "zotero-abstract-truncated",
                "message": "Zotero abstract appears truncated; it was not used as complete evidence.",
            })
        if corrupted:
            result["errors"].append({
                "code": "zotero-abstract-ocr-corrupted",
                "message": "Zotero abstract appears OCR-corrupted; it was not used as complete evidence.",
            })
        if non_substantive:
            result["errors"].append({
                "code": "zotero-abstract-non-substantive",
                "message": "Zotero abstract is a section listing, publisher blurb, or otherwise non-substantive text rather than summary evidence.",
            })
        if quality.is_abstract_sentinel(raw_abstract):
            result["errors"].append({
                "code": "zotero-abstract-missing-sentinel",
                "message": "Zotero abstract contains a null-like sentinel rather than summary text.",
            })
        if source_evidence.get("error"):
            result["errors"].append({
                "code": source_evidence.get("error_code") or "source-file-abstract-not-found",
                "message": source_evidence["error"],
            })

    def _evidence(
        self, abstract: str | None, raw_abstract: object, title: str | None, source: _BoundSource | None,
    ) -> dict:
        argument = quality.normalize_abstract(abstract)
        zotero = quality.normalize_abstract(raw_abstract)
        truncated = quality.abstract_appears_truncated(zotero)
        corrupted = quality.abstract_corruption(zotero) is not None
        non_substantive = quality.is_non_substantive_abstract(zotero, title=title)
        usable = "" if truncated or corrupted or non_substantive else zotero

        source_evidence = {}
        if not argument and (not usable or quality.is_brief_abstract(usable)):
            candidate = self._bound_source_abstract(source, allow_unlabelled=True)
            source_evidence = _checked_source(candidate or {}, title)
        bound = source_evidence.get("abstract")
        source_corrupted = source_evidence.get("error_code") in {
            "source-abstract-ocr-corrupted", "source-pdf-text-spacing-corrupted",
        }
        richer = bool(usable and bound and quality.source_abstract_is_materially_richer(bound, usable))

        evidence = argument or usable
        origin = "argument_abstract" if argument else "zotero_abstract" if usable else None
        path = None
        if bound and (not usable or richer):
            evidence = bound
            origin = f"source_{source_evidence.get('source_type', 'pdf')}_abstract"
            path = source_evidence.get("path")
        elif not evidence:
            path = source_evidence.get("path")

        result = {
            "abstract_source": origin,
            "zotero_abstract": zotero or None,
            "zotero_abstract_truncated": truncated,
            "zotero_abstract_ocr_corrupted": corrupted,
            "source_abstract_ocr_corrupted": source_corrupted,
            "zotero_abstract_non_substantive": non_substantive,
            "zotero_abstract_incomplete_vs_source": richer,
            "abstract_evidence_path": path,
            "abstract": evidence or None,
            "errors": [],
        }
        if not evidence:
            self._missing_evidence(result, raw_abstract, source_evidence)
        return result

    def summarize(
        self,
        item_key: str,
        abstract: str | None = None,
    ) -> dict:
        requested_key = str(item_key or "").strip().upper()
        if not requested_key:
            return {"success": False, "action": "summarize", "error": "Zotero item key is required"}

        items = ZoteroItems(self.root, ZoteroClient(self.zotero))
        item = items.zotero_item(requested_key)
        if not item:
            return {
                "success": False,
                "action": "summarize",
                "item_key": requested_key,
                "error": f"Zotero item not found or unavailable: {requested_key}",
            }

        bibliography = self._bibliography(item)
        item_type = bibliography.get("zotero_item_type") or "unknown"
        if self._source_type(str(item_type), bibliography.get("title") or "") is None:
            return {
                "success": False,
                "action": "summarize",
                "item_key": item["key"],
                "bibliography": bibliography,
                "error": f"unsupported Zotero item type for academic source summary: {item_type}",
                "errors": [{"code": "unsupported-zotero-item-type", "message": "该 Zotero 原生类型不支持生成学术 source 摘要"}],
            }
        attachment = items.pdf(item["key"])
        source = self._unique_source(item["key"])
        evidence = self._evidence(
            abstract, (item.get("data") or {}).get("abstractNote"), bibliography.get("title"), source,
        )
        result = {
            "success": False,
            "action": "summarize",
            "item_key": item["key"],
            "input_priority": ["argument_abstract", "zotero_abstract", "bound_source_pdf_text_or_xml_abstract"],
            **evidence,
            "yaml": self._yaml(item, bibliography, attachment, source, evidence["abstract"] or ""),
            "bibliography": bibliography,
            "zotero_attachment": attachment,
            "deepseek": {"model": self.settings.get("model"), "success": False},
            "one_sentence_summary": None,
            "key_points": [],
        }
        if not evidence["abstract"]:
            return result

        try:
            generated = deepseek.generate(evidence["abstract"], self.settings)
        except RuntimeError as exc:
            result["error"] = str(exc)
            result["errors"].append(str(exc))
            return result

        result.update(generated)
        result["deepseek"]["success"] = True
        result["success"] = True
        return result
