"""提取本地文本和无标签首页中的摘要。"""

from __future__ import annotations

from pathlib import Path
import re

from researcher.reading.abstract import (
    NON_ABSTRACT_HEADING,
    abstract_section,
    is_future_plan_introduction,
    title_line_matches,
)
from researcher.reading.quality import ENGLISH_NAME_PARTICLES, abstract_meets_minimum

TEXT_ABSTRACT_SCAN_BYTES = 1_000_000

_POST_ABSTRACT_HEADING = re.compile(
    r"(?i)^\s*(?:public\s+signi(?:fi|ﬁ)cance\s+statement|impact\s+statement|"
    r"plain\s+language\s+summary)\b"
)
_FRONT_BOUNDARY = re.compile(
    r"(?i)^\s*(?:(?:keywords?|key\s+words?|key\s+points?)\b.*|关键词.*|关键字.*|"
    r"(?:public\s+signi(?:fi|ﬁ)cance\s+statement|impact\s+statement|plain\s+language\s+summary)\b.*|"
    r"(?:\d{1,2}(?:\.\d+)*[.)]?\s*)?"
    r"(?:introduction|background|literature\s+review|method(?:s|ology)?|results?|discussion|conclusions?)\s*:?\s*$)"
)
_KEYWORD_LINE = re.compile(
    r"(?i)^\s*(?:(?:keywords?|key\s+words?|key\s+points?)\b|关键词|关键字)\s*[:：]?.*$|"
    r"^\s*[^|\r\n]{1,60}(?:\s*\|\s*[^|\r\n]{1,60}){2,8}\s*$"
)
_AFFILIATION = re.compile(
    r"\b(?:university|department|school|institute|college|faculty|laboratory|ministry|"
    r"research\s+cent(?:er|re)|email|orcid)\b|大学|学院|研究所|电子邮箱|通讯地址",
    re.I,
)
_LOCATION_LINE = re.compile(r"^[A-Z][A-Za-z.'’ -]{1,40},\s*[A-Z][A-Za-z.'’ -]{1,40}$")
_AUTHOR_LINE = re.compile(r"\b[A-Z][A-Za-z]+(?:[-'][A-Z][A-Za-z]+)*\d*\b")
_INDIVIDUAL_AUTHOR = re.compile(
    r"^[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+(?:\s+(?:[A-Z]\.?|[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+)){1,4}$"
)
_FRONT_MATTER = re.compile(
    r"(?i)^\s*(?:doi\b|received\b|accepted\b|published\b|copyright\b|issn\b|"
    r"volume\b|issue\b|corresponding\s+author\b|keywords?\b)",
)
_BODY_HEADING = re.compile(
    r"(?i)^\s*(?:(?:[ivxlcdm]+|\d+(?:\.\d+)*)[.)]?\s+)?"
    r"(?:introduction|background|literature\s+review|method(?:s|ology)?|"
    r"materials\s+and\s+methods?|results?|discussion|conclusions?|"
    r"引言|绪论|研究背景|研究方法|方法|研究结果|结果|讨论|结论)\s*\.?\s*$"
)


def _front_page_bounds(lines: list[str], title: str) -> tuple[int, int, int] | None:
    """选择题名起止行及首段的扫描上限。"""
    front_page_end = min(len(lines), 100)
    first_front_boundary = next(
        (index for index, line in enumerate(lines[:front_page_end]) if _FRONT_BOUNDARY.match(line)),
        None,
    )
    title_matches = title_line_matches(lines[:front_page_end], title)
    title_ends = [end for _, end in title_matches]
    if not title_ends:
        return None
    if first_front_boundary is None:
        title_end = max(title_ends)
    elif min(title_ends) < first_front_boundary:
        # 部分 APA 全文在题录与版权信息之后重复题名。
        title_end = max(index for index in title_ends if index < first_front_boundary)
        front_page_end = first_front_boundary + 1
    else:
        # 部分 APA 全文的引言标记出现在题名之前。
        titles_after_boundary = [index for index in title_ends if index > first_front_boundary]
        if not titles_after_boundary:
            return None
        title_end = min(titles_after_boundary)
        front_page_end = next(
            (
                index + 1
                for index in range(title_end + 1, front_page_end)
                if _FRONT_BOUNDARY.match(lines[index])
            ),
            front_page_end,
        )
    if any(
        NON_ABSTRACT_HEADING.fullmatch(lines[index].strip())
        for index in range(title_end + 1, front_page_end)
    ):
        return None
    title_start = max(start for start, end in title_matches if end == title_end)
    return title_start, title_end, front_page_end


def _looks_like_author_line(value: str) -> bool:
    cleaned = re.sub(r"[\u2000-\u200f\u202a-\u202e\u2060\ufeff]", "", value)
    particles = "|".join(sorted(ENGLISH_NAME_PARTICLES, key=len, reverse=True))
    family_name = rf"(?:(?:{particles})\s+)*[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+"
    person_name = (
        r"[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+"
        r"(?:\s+[A-Z]\.?)?"
        rf"(?:\s+{family_name})?"
    )
    multiple_author_line = re.fullmatch(
        rf"{person_name}(?:\s+(?:and|&)\s+|,\s*(?:and\s+)?){person_name}"
        rf"(?:(?:,\s*(?:and\s+)?|\s+(?:and|&)\s+){person_name})*",
        cleaned,
    )
    author_name = re.sub(r"\s+\d{1,2}\s*$", "", cleaned)
    author_name = re.sub(r"[*†‡∗]", "", author_name)
    author_name = re.sub(r"\band\b", " ", author_name, flags=re.I)
    author_name = re.sub(r"\s+", " ", author_name).strip()
    compact_cjk = re.sub(r"\s+", "", cleaned)
    author_tokens = _AUTHOR_LINE.findall(cleaned)
    word_tokens = re.findall(r"\b[A-Za-z]+\b", cleaned)
    spaced_cjk_name = (
        2 <= len(compact_cjk) <= 4
        and re.fullmatch(r"[\u4e00-\u9fff]+", compact_cjk)
        and re.search(r"[\u4e00-\u9fff]\s+[\u4e00-\u9fff]", cleaned)
    )
    return bool(
        len(cleaned) <= 300
        and not re.search(r"[.!?。！？]$", cleaned)
        and not _AFFILIATION.search(cleaned)
        and (
            spaced_cjk_name
            or multiple_author_line
            or (
                len(author_tokens) >= 4
                and len(author_tokens) / max(1, len(word_tokens)) >= 0.6
                and ("," in cleaned or "&" in cleaned or re.search(r"\band\b", cleaned, re.I))
            )
            or _INDIVIDUAL_AUTHOR.fullmatch(author_name)
        )
    )


def _byline_or_metadata(line: str) -> bool:
    return bool(
        _looks_like_author_line(line)
        or _AFFILIATION.search(line)
        or _LOCATION_LINE.fullmatch(line)
        or _FRONT_MATTER.match(line)
    )


def _pre_title_abstract(
    text: str, lines: list[str], title_start: int, title_end: int
) -> str | None:
    """部分 JSTOR 全文在换页后先列作者和摘要，再重复题名。"""
    if "\f" not in text:
        return None
    raw_lines = text.splitlines(keepends=True)
    page_breaks = [i for i, line in enumerate(raw_lines[:title_start]) if "\f" in line]
    if not page_breaks:
        return None
    pre_title_lines = lines[page_breaks[-1] + 1:title_start]
    author_seen = False
    candidate_lines = []
    for raw_line in pre_title_lines:
        line = raw_line.strip()
        if not line:
            continue
        if not author_seen:
            all_caps_author = (
                len(line) <= 300
                and len(re.findall(r"[A-Za-z]", line)) >= 5
                and line.upper() == line
                and not re.search(r"[.!?]$", line)
            )
            if _looks_like_author_line(line) or all_caps_author:
                author_seen = True
                continue
            if _FRONT_MATTER.match(line) or _AFFILIATION.search(line) or _LOCATION_LINE.fullmatch(line):
                continue
        if author_seen and not candidate_lines and _byline_or_metadata(line):
            continue
        candidate_lines.append(line)
    if not author_seen or not candidate_lines or not any(line.strip() for line in lines[title_end + 1:]):
        return None

    candidate = " ".join(candidate_lines)
    candidate = re.sub(r"(?<=\w)-\s+(?=\w)", "", candidate)
    candidate = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", candidate)
    candidate = re.sub(r"\s+", " ", candidate).strip()
    latin_words = re.findall(r"\b[A-Za-z]+\b", candidate)
    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", candidate))
    sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", candidate))
    has_scope = re.search(
        r"\b(?:participants?|sample|data|results?\s+of\s+\w+\s+experiments?|"
        r"statistical\s+tests?\s+used\s+in|this\s+(?:study|paper|article)|"
        r"the\s+authors?\s+(?:examin\w*|investigat\w*|develop\w*|propose\w*))\b|"
        r"参与者|样本|数据|本研究|本文",
        candidate,
        re.I,
    )
    has_outcome = re.search(
        r"\b(?:findings?|results?|risk\s+of|authors?\s+(?:develop\w*|apply|propose|show|find)|"
        r"we\s+(?:show|find|report|argue|propose))\b|结果|发现|表明|提出|结论",
        candidate,
        re.I,
    )
    adequate_length = 60 <= len(latin_words) <= 250 or 100 <= cjk_count <= 600
    if adequate_length and sentence_count >= 3 and has_scope and has_outcome:
        return candidate
    return None


def _split_word_boundary(line: str, first_paragraph: list[str]) -> bool:
    split_word = re.match(r"^([A-Z])\s+([a-z]{3,})\b", line)
    if not split_word or (split_word.group(1) + split_word.group(2)).casefold() not in {
        "fifteen", "however", "internet", "research", "researchers", "results", "the",
    }:
        return False
    preceding_text = " ".join(first_paragraph)
    return bool(
        len(re.findall(r"\b[A-Za-z]+\b", preceding_text)) >= 60
        and len(re.findall(r"[.!?。！？](?:\s|$)", preceding_text)) >= 3
        and re.search(r"\b(?:results?|findings?|we\s+(?:show|find|found|report)|implications?)\b|结果|发现|表明", preceding_text, re.I)
    )


def _first_paragraph(
    lines: list[str], title_end: int, front_page_end: int
) -> tuple[list[str], int] | None:
    """跳过署名、机构和编辑信息，遇到首个段落边界时停止。"""
    first_paragraph = []
    reviewer_metadata = False
    correspondence_metadata = False
    for index in range(title_end + 1, front_page_end):
        line = lines[index].strip()
        if re.match(r"(?i)^\s*edited\s+by\s*:", line):
            reviewer_metadata = True
            continue
        if reviewer_metadata:
            if re.match(r"(?i)^\s*\*?correspondence\s*:", line):
                reviewer_metadata = False
                correspondence_metadata = True
            elif not line:
                reviewer_metadata = False
            continue
        if re.match(r"(?i)^\s*reviewed\s+by\s*:", line):
            reviewer_metadata = True
            continue
        if correspondence_metadata:
            if re.match(r"(?i)^\s*e-?mail\s*:", line):
                correspondence_metadata = False
            continue
        if re.match(r"(?i)^[*∗†‡]?\s*correspondence\b", line):
            if first_paragraph:
                return first_paragraph, index
            correspondence_metadata = True
            continue
        split_body_initial = (
            bool(re.fullmatch(r"[A-Z]", line))
            and index + 1 < front_page_end
            and bool(re.match(r"^[a-z]", lines[index + 1].strip()))
        )
        if first_paragraph and (
            _FRONT_BOUNDARY.match(line) or _KEYWORD_LINE.match(line) or split_body_initial
            or _split_word_boundary(line, first_paragraph)
        ):
            return first_paragraph, index
        if not line:
            if first_paragraph:
                return first_paragraph, index
            continue
        if not first_paragraph and _byline_or_metadata(line):
            continue
        first_paragraph.append(line)
    return None


def _validated_paragraph(
    lines: list[str], first_paragraph: list[str], paragraph_end: int
) -> str | None:
    paragraph_text = " ".join(first_paragraph)
    paragraph_text = re.sub(r"(?<=\w)-\s+(?=\w)", "", paragraph_text)
    paragraph_text = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", paragraph_text)
    paragraph_text = re.sub(r"\s+", " ", paragraph_text).strip()
    latin_words = re.findall(r"\b[A-Za-z]+\b", paragraph_text)
    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", paragraph_text))
    sentences = len(re.findall(r"[.!?。！？](?:\s|$)", paragraph_text))
    scope_signal = re.search(
        r"\b(?:comprehensive\s+)?survey\s+of\s+(?:empirical\s+)?research\b|"
        r"\b(?:the\s+)?results?\s+of\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|several|multiple)\s+(?:experiments?|studies)\b|"
        r"\b(?:participants?|volunteers?|sample|dataset|data|"
        r"we\s+(?:present|use|used|train|trained|examin\w*|investigat\w*|"
        r"propose|argue|review|report|show|find)|this\s+(?:study|research|article|paper))\b|"
        r"参与者|志愿者|样本|数据|本研究|本文",
        paragraph_text,
        re.I,
    )
    outcome_signal = re.search(
        r"\b(?:results?|findings?|correlat\w*|effect\s+sizes?|accuracy|"
        r"predict\w*|demonstrat\w*|support\w*|indicat\w*|conclud\w*|"
        r"we\s+(?:show|find|found|report|argue|propose)|propos\w*)\b|"
        r"结果|发现|相关|效应|准确|预测|表明|指出|支持|提出|结论",
        paragraph_text,
        re.I,
    )
    review_signal = re.search(
        r"\b(?:we\s+(?:review|outline|discuss|examine|describe|present|introduce|"
        r"develop|propose|argue|illustrate|synthesize|organize|use)|"
        r"(?:this|the\s+present)\s+(?:article|paper|review)\s+"
        r"(?:reviews?|outlines?|discusses?|examines?|describes?|presents?|"
        r"introduces?|develops?|proposes?|argues?|illustrates?|synthesizes?|organizes?|uses?))\b",
        paragraph_text,
        re.I,
    )
    adequate_length = 60 <= len(latin_words) <= 250 or 100 <= cjk_count <= 600
    chinese_compound_abstract = (
        cjk_count >= 100
        and len(re.findall(r"[；;]", paragraph_text)) >= 2
    )
    next_body_text = any(
        line.strip()
        for line in lines[paragraph_end + 1:min(len(lines), paragraph_end + 20)]
    )
    if (
        adequate_length
        and (sentences >= 3 or chinese_compound_abstract)
        and scope_signal
        and (outcome_signal or review_signal)
        and next_body_text
    ):
        if (
            is_future_plan_introduction(paragraph_text)
            and not _KEYWORD_LINE.match(lines[paragraph_end])
        ):
            return None
        return paragraph_text
    return None


def _generic_body_heading(lines: list[str], title_end: int, front_page_end: int) -> int | None:
    heading_connectors = {
        "a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with"
    }
    prose_starters = {
        "although", "because", "however", "our", "these", "they", "this", "those", "we"
    }
    dangling_words = heading_connectors | {
        "are", "be", "been", "being", "can", "could", "has", "have", "is", "may", "might", "was", "were", "will", "would"
    }
    preceding_words = 0
    preceding_sentences = 0
    for index in range(title_end + 1, front_page_end):
        candidate_heading = lines[index].strip()
        heading_words = re.findall(r"[A-Za-z]+|[\u4e00-\u9fff]+", candidate_heading)
        title_case_heading = all(
            word[0].isupper() or word.casefold() in heading_connectors
            for word in heading_words if word
        )
        sentence_case_heading = (
            bool(heading_words)
            and heading_words[0].casefold() not in prose_starters
            and heading_words[-1].casefold() not in dangling_words
        )
        heading_case = candidate_heading.isupper() or title_case_heading or sentence_case_heading
        if (
            2 <= len(heading_words) <= 12
            and len(candidate_heading) <= 100
            and not re.search(r"[0-9,;:!?。！？@]", candidate_heading)
            and not re.search(r"[.!?。！？]$", candidate_heading)
            and re.match(r"^[A-Z\u4e00-\u9fff]", candidate_heading)
            and heading_case
            and preceding_words >= 60
            and preceding_sentences >= 2
        ):
            return index
        preceding_words += len(re.findall(r"\b[A-Za-z]+\b", lines[index]))
        preceding_sentences += len(re.findall(r"[.!?。！？](?:\s|$)", lines[index]))
    return None


def _body_boundary(lines: list[str], title_end: int, front_page_end: int) -> tuple[int, bool] | None:
    body_heading = next(
        (
            index for index in range(title_end + 1, front_page_end)
            if _BODY_HEADING.match(lines[index]) or _POST_ABSTRACT_HEADING.match(lines[index])
        ),
        None,
    )
    generic_body_heading_found = False
    if body_heading is None:
        body_heading = _generic_body_heading(lines, title_end, front_page_end)
        generic_body_heading_found = body_heading is not None
    keyword_end = next(
        (index for index in range(title_end + 1, len(lines)) if _KEYWORD_LINE.match(lines[index])),
        None,
    )
    boundaries = [index for index in (body_heading, keyword_end) if index is not None]
    if not boundaries:
        return None
    return min(boundaries), generic_body_heading_found


def _is_block_byline(first: str) -> bool:
    words = re.findall(r"[A-Za-z]+", first)
    author_tokens = [
        token.strip(",;*†‡∗") for token in first.replace("&", " and ").split()
        if token.casefold() != "and"
        and not re.fullmatch(r"[0-9¹²³⁴⁵⁶⁷⁸⁹⁰]+", token.strip(",;*"))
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
        (len(first) < 500 and len(words) <= 80)
        and (
            _AFFILIATION.search(first)
            or re.search(r"\bkey\s+laboratory\b", first, re.I)
        )
        and not re.search(r"[.!?。！？]$", first)
    )
    return bool(looks_like_author or looks_like_affiliation)


def _abstract_before_heading(
    lines: list[str], title_end: int, block_end: int, generic_body_heading_found: bool
) -> str | None:
    block = [line.strip() for line in lines[title_end + 1:block_end] if line.strip()]
    while block and _is_block_byline(block[0]):
        block.pop(0)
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
        r"we\s+(?:show|find|report|argue|propose|enumerate|discuss)|propos\w*|model|framework|results?)\b|"
        r"研究|实验|结果|发现|显示|提出|模型",
        abstract,
        re.I,
    )
    adequate_length = 60 <= len(words) <= 250 or 100 <= len(cjk_chars) <= 600
    if not (adequate_length and sentence_count >= 2 and (markers or generic_body_heading_found)):
        return None
    has_keyword_boundary = any(
        _KEYWORD_LINE.match(line) for line in lines[title_end + 1:]
    )
    if is_future_plan_introduction(abstract) and not has_keyword_boundary:
        return None
    return abstract


def unlabelled_text_front_page_abstract(text: str, title: str) -> str | None:
    """依据题名和正文起始位置识别无标签首页摘要。"""
    lines = (text or "").splitlines()
    bounds = _front_page_bounds(lines, title)
    if bounds is None:
        return None
    title_start, title_end, front_page_end = bounds
    before_title = _pre_title_abstract(text, lines, title_start, title_end)
    if before_title:
        return before_title
    paragraph = _first_paragraph(lines, title_end, front_page_end)
    if paragraph is not None:
        # 首段边界明确时，即使校验失败也不扩大候选范围。
        return _validated_paragraph(lines, *paragraph)
    boundary = _body_boundary(lines, title_end, front_page_end)
    if boundary is None:
        return None
    return _abstract_before_heading(lines, title_end, *boundary)


def text_file_abstract(
    text_path: Path, raw_path: str, titles: list[str], allow_unlabelled: bool = True
) -> dict[str, str | None]:
    try:
        with text_path.open("rb") as source_file:
            raw_text = source_file.read(TEXT_ABSTRACT_SCAN_BYTES)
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

    abstract = abstract_section(text)
    if not abstract and allow_unlabelled:
        for title in titles:
            abstract = unlabelled_text_front_page_abstract(text, title)
            if abstract:
                break
    if abstract:
        if not abstract_meets_minimum(abstract):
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
