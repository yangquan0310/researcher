"""从 PDF 的分栏、段落和换页位置判断摘要边界。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
import re

from researcher.reading.abstract import (
    NON_ABSTRACT_HEADING,
    abstract_section,
    is_future_plan_introduction,
    title_line_matches,
)
from researcher.reading.quality import preferred_abstract_candidate
from researcher.reading.text import unlabelled_text_front_page_abstract

_ABSTRACT_MARKERS = re.compile(
    r"\b(?:investigat\w*|examin\w*|stud(?:y|ies)|experiments?|participants?|results?|findings?|"
    r"we (?:show|find|report|argue|propose)|propos\w*|present\w*|develop\w*|formulat\w*|"
    r"theor\w*|model|framework|this (?:paper|article))\b|研究|实验|参与者|结果|发现|显示|提出|理论|模型",
    re.I,
)


def _column_labels(words: list[dict], height: float) -> list[dict]:
    """查找页面上部的摘要标签，包括字母间距很大的标签。"""
    labels = [
        word for word in words
        if re.match(r"(?i)^abstract(?:[—–-].*)?$", str(word.get("text", "")).strip())
        and float(word.get("top", height)) < float(height) * 0.55
    ]
    spaced_letters = [
        word for word in words
        if len(str(word.get("text", "")).strip()) == 1
        and str(word.get("text", "")).strip().isalpha()
        and float(word.get("top", height)) < float(height) * 0.55
    ]
    rows: list[dict] = []
    for word in sorted(spaced_letters, key=lambda item: (float(item.get("top", 0)), float(item.get("x0", 0)))):
        word_top = float(word.get("top", 0))
        row = next((item for item in rows if abs(word_top - item["top"]) <= 2.5), None)
        if row is None:
            row = {"top": word_top, "words": []}
            rows.append(row)
        row["words"].append(word)
    for row in rows:
        row_words = sorted(row["words"], key=lambda item: float(item.get("x0", 0)))
        for start in range(len(row_words) - 7):
            sequence = row_words[start:start + 8]
            if "".join(str(word.get("text", "")).strip().casefold() for word in sequence) != "abstract":
                continue
            if any(
                float(current.get("x0", 0)) - float(previous.get("x1", 0)) > 20
                for previous, current in zip(sequence, sequence[1:])
            ):
                continue
            labels.append({
                "text": "Abstract",
                "x0": float(sequence[0].get("x0", 0)),
                "top": min(float(word.get("top", 0)) for word in sequence),
                "bottom": max(float(word.get("bottom", word.get("top", 0))) for word in sequence),
                "spaced_label": True,
            })
            break
    return sorted(labels, key=lambda word: float(word.get("top", 0)))


def _paragraph_top(abstract_words: list[dict]) -> float | None:
    line_tops: list[float] = []
    for word in sorted(abstract_words, key=lambda item: float(item.get("top", 0))):
        top = float(word.get("top", 0))
        if not line_tops or top - line_tops[-1] > 2.5:
            line_tops.append(top)
    line_gaps = [
        current - previous
        for previous, current in zip(line_tops, line_tops[1:])
        if 2.5 < current - previous <= 24
    ]
    if not line_gaps:
        return None
    typical_gap = sorted(line_gaps)[len(line_gaps) // 2]
    gap_threshold = max(16.0, typical_gap * 1.8)
    for previous, current in zip(line_tops, line_tops[1:]):
        if current - previous <= gap_threshold:
            continue
        preceding = " ".join(
            str(word.get("text", ""))
            for word in abstract_words
            if float(word.get("top", 0)) < current
        )
        word_count = len(re.findall(r"[A-Za-z]+", preceding))
        sentence_count = len(re.findall(r"[.!?](?:\s|$)", preceding))
        if word_count >= 40 and sentence_count >= 2:
            return current
    return None


def pdf_column_abstract(page) -> str | None:
    """正文分栏交错时，按摘要标签和关键词的位置裁切单栏。"""
    return preferred_abstract_candidate(_column_candidates(page))


def _column_candidates(page) -> Iterator[str | None]:
    try:
        words = page.extract_words(x_tolerance=1.5)
    except Exception:
        return
    midpoint = float(page.width) / 2
    for label in _column_labels(words, page.height):
        is_left = float(label.get("x0", 0)) < midpoint
        if label.get("spaced_label"):
            column_words = [
                word for word in words
                if float(word.get("x0", 0)) >= float(label.get("x0", 0)) - 2
                and float(word.get("top", 0)) >= float(label.get("top", 0))
            ]
        else:
            column_words = [
                word for word in words
                if (float(word.get("x0", 0)) < midpoint) == is_left
                and float(word.get("top", 0)) >= float(label.get("top", 0))
            ]
        keyword_words = [
            word for word in column_words
            if float(word.get("top", 0)) > float(label.get("top", 0))
            and re.fullmatch(
                r"(?:keywords?|key\s+words?|key\s+points?)",
                str(word.get("text", "")).strip().rstrip(":：").casefold(),
            )
        ]
        boundary = min(keyword_words, key=lambda word: float(word.get("top", 0)), default=None)
        end_top = float(boundary.get("top", 0)) if boundary else float(page.height)
        abstract_words = [word for word in column_words if float(word.get("top", 0)) < end_top]
        paragraph_top = _paragraph_top(abstract_words)

        if label.get("spaced_label"):
            x0, x1 = max(0, float(label.get("x0", 0)) - 2), float(page.width)
        else:
            x0, x1 = (0, midpoint) if is_left else (midpoint, float(page.width))
        top = max(0, float(label.get("top", 0)) - 1)
        if paragraph_top is not None:
            bottom = max(top + 1, paragraph_top - 1)
        elif boundary:
            bottom = min(float(page.height), float(boundary.get("bottom", boundary.get("top", 0))) + 1)
        elif label.get("spaced_label"):
            bottom = float(page.height)
        else:
            continue
        try:
            with closing(page.crop((x0, top, x1, bottom))) as crop:
                text = crop.extract_text(x_tolerance=1.5) or ""
        except Exception:
            continue
        yield abstract_section(
            text + ("\nKeywords:" if paragraph_top is not None else "")
        )


def labeled_layout_abstract(text_layer: str, layout_text: str) -> str | None:
    """在双栏正文前按版面行数截取带标签的摘要。"""
    layout_lines = (layout_text or "").splitlines()
    start = next(
        (
            index for index, line in enumerate(layout_lines)
            if re.fullmatch(r"\s*abstract\s*", line, re.I)
        ),
        None,
    )
    if start is None:
        return None

    layout_line_count = 0
    for line in layout_lines[start + 1:]:
        stripped = line.strip()
        if not stripped:
            continue
        columns = [part.strip() for part in re.split(r"\s{3,}", stripped) if part.strip()]
        if len(columns) >= 2 and min(map(len, columns[:2])) >= 12:
            break
        if re.match(
            r"(?i)^(?:keywords?|key\s+words?|introduction|background|methods?|results?|discussion|conclusions?)\b",
            stripped,
        ):
            break
        layout_line_count += 1
    if layout_line_count == 0:
        return None

    text_lines = (text_layer or "").splitlines()
    text_start = next(
        (index for index, line in enumerate(text_lines) if re.fullmatch(r"\s*abstract\s*", line, re.I)),
        None,
    )
    if text_start is None:
        return None
    body_lines = []
    for line in text_lines[text_start + 1:]:
        if line.strip():
            body_lines.append(line.strip())
        if len(body_lines) >= layout_line_count:
            break
    if len(body_lines) != layout_line_count:
        return None

    abstract = " ".join(body_lines)
    abstract = re.sub(r"(?<=\w)-\s+(?=\w)", "", abstract)
    abstract = re.sub(r"\s+", " ", abstract).strip()
    words = re.findall(r"\b[A-Za-z]+\b", abstract)
    cjk = re.findall(r"[\u4e00-\u9fff]", abstract)
    sentences = re.findall(r"[.!?。！？](?:\s|$)", abstract)
    adequate_length = 40 <= len(words) <= 250 or 80 <= len(cjk) <= 600
    if not (adequate_length and len(sentences) >= 2):
        return None
    if not re.search(
        r"\b(?:study|studies|participants?|results?|findings?|we\s+(?:show|find|found|report|argue|propose)|suggests?|indicates?)\b|研究|参与者|结果|发现|表明|提出",
        abstract,
        re.I,
    ):
        return None
    return abstract


def unlabelled_pdf_abstract_with_continuation(
    first_page_text: str,
    next_page_text: str,
    next_page_layout: str,
    title: str,
) -> str | None:
    """仅在次页具有明确的续文和段落边界时拼接无标签摘要。"""
    abstract = unlabelled_text_front_page_abstract(first_page_text, title)
    if not abstract or re.search(r"[.!?。！？][\"'’”）)\]]?\s*$", abstract):
        return abstract

    lines = (next_page_layout or "").splitlines()
    first = next((index for index, line in enumerate(lines) if line.strip()), None)
    if first is None:
        return None

    if re.match(r"^\d{1,3}\s+[A-Z][A-Za-z,.'’& -]{4,}$", lines[first].strip()):
        first += 1
    while first < len(lines) and not lines[first].strip():
        first += 1
    if first >= len(lines) or not re.match(r"^[\"'“‘(]*[a-z]", lines[first].strip()):
        return None

    continuation_layout_lines = []
    index = first
    while index < len(lines) and lines[index].strip():
        continuation_layout_lines.append(lines[index].strip())
        index += 1
    if index >= len(lines) or not any(line.strip() for line in lines[index + 1:]):
        return None

    text_lines = (next_page_text or "").splitlines()
    text_first = next((i for i, line in enumerate(text_lines) if line.strip()), None)
    if text_first is None:
        return None
    if re.match(r"^\d{1,3}\s+[A-Z][A-Za-z,.'’& -]{4,}$", text_lines[text_first].strip()):
        text_first += 1
    text_continuation_lines = []
    for line in text_lines[text_first:]:
        if line.strip():
            text_continuation_lines.append(line.strip())
        if len(text_continuation_lines) == len(continuation_layout_lines):
            break
    if len(text_continuation_lines) != len(continuation_layout_lines):
        return None

    continuation = " ".join(text_continuation_lines)
    continuation = re.sub(r"(?<=\w)-\s+(?=\w)", "", continuation)
    if not re.search(r"[.!?。！？][\"'’”）)\]]?\s*$", continuation):
        return None

    combined = re.sub(r"\s+", " ", f"{abstract.rstrip()} {continuation}").strip()
    words = re.findall(r"\b[A-Za-z]+\b", combined)
    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", combined))
    sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", combined))
    if not (60 <= len(words) <= 250 or 100 <= cjk_count <= 600) or sentence_count < 3:
        return None
    return combined


def _layout_abstract_start(lines: list[str], title: str) -> int | None:
    # 页眉可能重复题名，取首页中靠后的题名。
    matches = title_line_matches(lines, title)
    if not matches:
        return None
    title_end = max(end for _, end in matches)
    for index in range(title_end + 1, len(lines)):
        line = lines[index].strip()
        if NON_ABSTRACT_HEADING.fullmatch(line):
            return None
        words = re.findall(r"[A-Za-z]+", line)
        cjk_chars = re.findall(r"[\u4e00-\u9fff]", line)
        marker_line = next(
            (i for i in range(index, min(index + 4, len(lines))) if _ABSTRACT_MARKERS.search(lines[i])),
            None,
        )
        if marker_line is not None:
            line_indent = len(lines[index]) - len(lines[index].lstrip())
            marker_indent = len(lines[marker_line]) - len(lines[marker_line].lstrip())
            has_enough_text = len(words) >= 10 or len(cjk_chars) >= 30
            if len(line) >= 70 and has_enough_text and abs(line_indent - marker_indent) <= 2:
                return index
    return None


def _layout_body_start(lines: list[str], abstract_start: int, abstract_indent: int) -> int | None:
    """依次检查连续空行、正文首字母分离和缩进变化。"""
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
            return index
    for index in range(abstract_start + 1, len(lines) - 1):
        fragment = re.sub(r"[^A-Za-z]", "", lines[index].strip())
        following = lines[index + 1].strip()
        if len(fragment) > 2 or not following[:1].islower():
            continue
        candidate = " ".join(
            line.strip() for line in lines[abstract_start:index] if line.strip()
        )
        candidate = re.sub(r"(?<=\w)-\s+(?=\w)", "", candidate)
        words = re.findall(r"\b[A-Za-z]+\b", candidate)
        sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", candidate))
        if 60 <= len(words) <= 250 and sentence_count >= 2:
            return index
    for index in range(abstract_start + 1, len(lines)):
        line = lines[index]
        indent = len(line) - len(line.lstrip())
        columns = [part.strip() for part in re.split(r"\s{3,}", line.strip())]
        two_column_line = len([part for part in columns if len(part) >= 20]) >= 2
        if indent <= abstract_indent - 3 and (len(line.strip()) >= 80 or two_column_line):
            return index
    return None


def unlabelled_front_page_abstract(layout_text: str, title: str) -> str | None:
    """依据缩进及正文起始位置识别无标签首页摘要。"""
    lines = (layout_text or "").splitlines()
    abstract_start = _layout_abstract_start(lines, title)
    if abstract_start is None:
        return None
    abstract_indent = len(lines[abstract_start]) - len(lines[abstract_start].lstrip())
    body_start = _layout_body_start(lines, abstract_start, abstract_indent)
    if body_start is None:
        return None

    candidate_lines = lines[abstract_start:body_start]
    if any(
        len([part for part in re.split(r"\s{3,}", line.strip()) if len(part) >= 20]) >= 2
        for line in candidate_lines
    ):
        return None
    if any(
        line.strip()
        and len(line) - len(line.lstrip()) > abstract_indent + 12
        for line in candidate_lines
    ):
        return None
    abstract = " ".join(line.strip() for line in candidate_lines if line.strip())
    abstract = re.sub(r"(?<=\w)-\s+(?=\w)", "", abstract)
    abstract = abstract.translate(str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}))
    abstract = re.sub(r"\s+", " ", abstract).strip()
    words = re.findall(r"\b[A-Za-z]+\b", abstract)
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", abstract)
    markers = _ABSTRACT_MARKERS.search(abstract)
    adequate_length = 60 <= len(words) <= 250 or 100 <= len(cjk_chars) <= 600
    sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", abstract))
    if not (adequate_length and sentence_count >= 2 and markers):
        return None
    has_keyword_boundary = any(
        re.match(r"(?i)^\s*(?:keywords?|key\s+words|关键词|关键字)\s*[:：]", line)
        for line in lines[abstract_start:body_start]
    )
    if is_future_plan_introduction(abstract) and not has_keyword_boundary:
        return None
    return abstract
