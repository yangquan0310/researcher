"""定位摘要标题与段落边界，按页序和文本质量选择候选。"""

from __future__ import annotations

import re

from researcher.reading.quality import (
    abstract_appears_ocr_corrupted,
    abstract_text_quality,
    isolated_latin_letter_count,
    repair_pdf_glyph_artifacts,
)

NON_ABSTRACT_HEADING = re.compile(
    r"(?i)^\s*(?:glossary|contents|table\s+of\s+contents|further\s+reading|"
    r"references?|reference\s+list|bibliography)\s*:?\s*$"
)


def title_line_matches(lines: list[str], title: str) -> list[tuple[int, int]]:
    """返回题名候选的起止行，调用方限定文本或版面的查找范围。"""
    def normalize(value: str) -> str:
        return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", value.casefold())

    normalized_title = normalize(title)
    if not normalized_title:
        return []
    matches = []
    for start in range(len(lines)):
        parts = []
        for end in range(start, min(start + 12, len(lines))):
            if lines[end].strip():
                parts.append(lines[end].strip())
            candidate = normalize(" ".join(parts))
            if normalized_title in candidate:
                matches.append((start, end))
                break
            if len(candidate) > len(normalized_title) + 40:
                break
    return matches


def is_future_plan_introduction(text: str) -> bool:
    future_plan = re.search(
        r"\b(?:in this paper|in the following pages)\s+we\s+shall\s+"
        r"(?:present|develop|discuss|examine|outline)\b",
        text,
        re.I,
    )
    outcome = re.search(
        r"\b(?:results?|findings?|we\s+(?:show|find|found)|"
        r"(?:experiments?|studies)\s+(?:show|indicate|demonstrate)|"
        r"the\s+authors?\s+(?:found|showed|demonstrated))\b",
        text,
        re.I,
    )
    return bool(future_plan and not outcome)


def _has_abstract_heading(text: str) -> bool:
    repaired = repair_pdf_glyph_artifacts(text or "")
    return bool(re.search(
        r"(?im)^[ \t]*(?:abstract|[\[［【(（]?[ \t]*摘[ \t\u3000]*要[\]］】)）]?)[ \t]*:?[ \t]*$",
        repaired,
    ))


def abstract_section(text: str) -> str | None:
    text = repair_pdf_glyph_artifacts(text)
    text = re.sub(
        r"(?m)^[ \t]*摘[ \t]*\r?\n(?:[ \t]*\r?\n)?[ \t]*要[^\r\n]{0,24}\r?$",
        "摘要",
        text,
        count=1,
    )
    lines = text.splitlines()
    for index, line in enumerate(lines):
        label = line.strip().split()
        if len(label) >= 6 and all(len(part) == 1 for part in label):
            if "".join(label).casefold() == "abstract":
                lines[index] = line[:len(line) - len(line.lstrip())] + "Abstract"
    text = "\n".join(lines)
    published_as_abstract = re.search(
        r"(?im)^[ \t]*Published as:[^\r\n]*\b(?:19|20)\d{2}\b[^\r\n]*"
        r"\b\d{1,4}\s*[–—-]\s*\d{1,4}\.[ \t]+Abstract\b[ \t]*",
        text,
    )
    annual_reviews_start = re.search(r"(?im)^[^\r\n]{0,240}\bAbstract[ \t]*$", text)
    annual_reviews_context = (
        text[max(0, annual_reviews_start.start() - 500):annual_reviews_start.start()]
        if annual_reviews_start
        else ""
    )
    if published_as_abstract:
        body = text[published_as_abstract.end():]
    elif annual_reviews_start and re.search(
        r"(?:\bdoi\b|10\.\d{4,9}/)",
        annual_reviews_context + annual_reviews_start.group(0),
        re.I,
    ):
        body = text[annual_reviews_start.end():]
        body = re.sub(
            r"(?im)^[ \t]*Copyright\s*©?\s*\d{4}\s+by\s+Annual Reviews\.\s*",
            "",
            body,
        )
        body = re.sub(r"(?im)^[ \t]*All rights reserved\.?[ \t]*$", "", body)
    else:
        inline_start = re.search(
            r"^[ \t]*(?:(?-i:Abstract)[—–-][ \t]*|"
            r"(?:(?-i:Abstract)[ \t]+(?=(?-i:[A-Z])\S)|abstract[ \t]*[:：][ \t]*))"
            r"(?P<english_inline>\S.*)$|"
            r"^[ \t]*[\[［【(（]?[ \t]*摘[ \t\u3000]*要[\]］】)）]?[ \t]*"
            r"(?::|：|[ \t\u3000]+)(?P<chinese_inline>\S.*)$",
            text,
            re.I | re.M,
        )
        if inline_start:
            body = (inline_start.group("english_inline") or inline_start.group("chinese_inline")) + "\n" + text[inline_start.end():]
        else:
            start = re.search(r"(?im)^[ \t]*(?:abstract|[\[［【(（]?[ \t]*摘[ \t\u3000]*要[\]］】)）]?)[ \t]*:?\s*$", text)
            if not start:
                return structured_abstract_section(text)
            body = text[start.end():]
    end_pattern = re.compile(
        r"(?im)(?P<label>^\s*(?:keywords?|key\s+words?|key\s+points?)\b\s*:?.*$|"
        r"^\s*[\[［【(（]?\s*(?:关键词|关键字)\s*[\]］】)）]?\s*:?.*$|"
        r"(?<=[。！？.!?])[ \t\u3000]*[\[［【(（]?\s*(?:关键词|关键字)\s*[\]］】)）]?\s*(?::|：)?[^\r\n]*|"
        r"^\s*/?C?\d{4,8}\s+[^\r\n]{1,160}\bPublished by\b[^\r\n]*$|"
        r"^\s*Review\s+in\s+Advance\s+first\s+posted\s+on\b.*$|"
        r"^\s*Review\s+in\s+Advance\s+first\s+posted\s+on\b.*$|"
        r"^\s*(?:(?:[©Ó]|\(C\)|\(c\)|\(cid:\d+\)|\x01)\s*)?(?:19|20)\d{2}\s+"
        r"The Authors?\.\s+Published by\b.*$|"
        r"^\s*(?:/?C?\d{4,8}|(?:[©Ó]|\(C\)|\(c\)|\(cid:\d+\)|\x01)?\s*(?:19|20)\d{2})\s+"
        r"[^\r\n]{1,120}\ball rights reserved\.?\s*$|"
        r"^\s*(?:\d+(?:\.\d+)*[.)]?\s+)?introduction\b.*$|"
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
        # 若未识别出关键词、版权或章节标题，检查独立段落的边界。
        paragraph_end = re.search(r"\n\s*\n", body)
        if not paragraph_end:
            candidate = body.strip()
            if not published_as_abstract or len(candidate) > 4000:
                return None
        else:
            candidate = body[:paragraph_end.start()].strip()
        words = re.findall(r"\b[A-Za-z]+\b", candidate)
        cjk = re.findall(r"[\u4e00-\u9fff]", candidate)
        sentences = re.findall(r"[.!?。！？](?:\s|$)", candidate)
        if len(words) < 40 and len(cjk) < 40 or len(sentences) < 2:
            return None
        abstract = candidate
    else:
        abstract = body[:end.start()]
    if end and re.match(r"(?i)^\s*Review\s+in\s+Advance\b", end.group(0)):
        abstract = re.sub(r"(?m)(?:^|\n)[ \t]*\d+(?:\.\d+)?[ \t]*$", "", abstract)
    if end and re.match(r"(?i)^\s*Review\s+in\s+Advance\b", end.group(0)):
        abstract = re.sub(r"(?m)(?:^|\n)[ \t]*\d+(?:\.\d+)?[ \t]*$", "", abstract)
    abstract = re.sub(r"/?C?\d{4,8}\s+Elsevier Inc\.\s*All rights reserved\.?", "", abstract, flags=re.I)
    abstract = re.sub(
        r"(?im)^[ \t]*(?:硕士|博士)学位论文[ \t]*\n[ \t]*[IVXLCDM]+[ \t]*$",
        "",
        abstract,
    )
    abstract = re.sub(r"(?<=\w)-\s+(?=\w)", "", abstract)
    abstract = re.sub(r"(?<=[,;:])(?=[A-Za-z])", " ", abstract)
    abstract = abstract.translate(str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}))
    abstract = re.sub(r"\s+", " ", abstract).strip()
    return abstract or None


def structured_abstract_section(text: str) -> str | None:
    """用分节标签识别没有摘要标题的结构式摘要。"""
    headings = re.compile(
        r"(?im)(?:^|(?<=[.!?])\s+)[ \t]*(?P<label>Introduction|Background|Objectives?|Purpose|Aims?|"
        r"Materials\s+and\s+Methods?|Methods?|Methodology|Design|Participants?|"
        r"Results?|Findings?|Discussion|Conclusions?|Implications?|Clinical\s+Relevance|"
        r"研究背景|背景|研究目的|目的|研究方法|材料与方法|对象与方法|方法|"
        r"研究结果|结果|讨论|研究结论|结论)[ \t]*[:：][ \t]*"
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


def _pdf_text_abstract_candidate(page_texts: list[str]) -> tuple[int, str] | None:
    """返回最早能在单页内识别的摘要及其页序。"""
    for page_index, page_text in enumerate(page_texts):
        candidate = abstract_section(page_text)
        if candidate:
            return page_index, candidate
    return None


def pdf_text_abstract(page_texts: list[str]) -> str | None:
    candidate = _pdf_text_abstract_candidate(page_texts)
    return candidate[1] if candidate else None


def select_pdf_abstract_candidate_pair(
    text_candidate: str | None,
    layout_candidate: str | None,
) -> str | None:
    if not text_candidate:
        return layout_candidate
    if not layout_candidate:
        return text_candidate
    text_corrupted = abstract_appears_ocr_corrupted(text_candidate)
    layout_corrupted = abstract_appears_ocr_corrupted(layout_candidate)
    if text_corrupted != layout_corrupted:
        return layout_candidate if text_corrupted else text_candidate
    shorter_length = min(len(text_candidate), len(layout_candidate))
    longer_length = max(len(text_candidate), len(layout_candidate))
    text_isolated = isolated_latin_letter_count(text_candidate)
    layout_isolated = isolated_latin_letter_count(layout_candidate)
    if longer_length and shorter_length / longer_length >= 0.75:
        noise_gap = abs(text_isolated - layout_isolated)
        noise_threshold = max(8, int(shorter_length * 0.01))
        if noise_gap >= noise_threshold:
            return text_candidate if text_isolated < layout_isolated else layout_candidate

    text_quality = abstract_text_quality(text_candidate)
    layout_quality = abstract_text_quality(layout_candidate)
    score_gap = text_quality[0] - layout_quality[0]
    close_margin = max(4, int(abs(text_quality[0]) * 0.05))
    if 0 <= score_gap <= close_margin:
        return layout_candidate
    return max(
        (text_candidate, layout_candidate),
        key=abstract_text_quality,
    )


def select_pdf_text_abstract(
    text_pages: list[str],
    layout_pages: list[str],
) -> str | None:
    text_result = _pdf_text_abstract_candidate(text_pages)
    layout_result = _pdf_text_abstract_candidate(layout_pages)
    if not text_result:
        return layout_result[1] if layout_result else None
    if not layout_result:
        return text_result[1]
    if text_result[0] < layout_result[0]:
        return text_result[1]
    if layout_result[0] < text_result[0]:
        return layout_result[1]
    return select_pdf_abstract_candidate_pair(text_result[1], layout_result[1])


def select_pdf_page_abstract(
    text_pages: list[str],
    layout_pages: list[str],
    column_abstracts: list[str | None],
) -> str | None:
    """按页比较两种文本层与分栏候选，第二组使用 pdfplumber 的普通文本。"""
    page_count = max(len(text_pages), len(layout_pages), len(column_abstracts))
    for page_index in range(page_count):
        text = abstract_section(text_pages[page_index]) if page_index < len(text_pages) else None
        layout = abstract_section(layout_pages[page_index]) if page_index < len(layout_pages) else None
        column = column_abstracts[page_index] if page_index < len(column_abstracts) else None
        page_abstract = select_pdf_abstract_candidate_pair(text, layout)
        if page_abstract and column:
            page_abstract = select_pdf_abstract_candidate_pair(page_abstract, column)
        page_abstract = page_abstract or column

        page_variants = (text_pages, layout_pages)
        has_heading = any(
            page_index < len(pages) and _has_abstract_heading(pages[page_index])
            for pages in page_variants
        )
        if has_heading:
            cross_page_abstract = None
            for last_page in range(page_index + 1, min(page_count, page_index + 3)):
                for pages in page_variants:
                    if page_index >= len(pages) or last_page >= len(pages):
                        continue
                    combined = "\n".join(pages[page_index:last_page + 1])
                    candidate = abstract_section(combined)
                    cross_page_abstract = select_pdf_abstract_candidate_pair(
                        cross_page_abstract, candidate
                    )
            if cross_page_abstract:
                return select_pdf_abstract_candidate_pair(page_abstract, cross_page_abstract)
        if page_abstract:
            return page_abstract
    return None
