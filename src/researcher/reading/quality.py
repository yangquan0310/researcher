"""识别摘要的占位值、截断、字形损坏与信息量。"""

from __future__ import annotations

from collections.abc import Iterable
import re

BRIEF_ABSTRACT_MAX_CHARS = 180
RICHER_SOURCE_ABSTRACT_MIN_CHARS = 160
ENGLISH_NAME_PARTICLES = frozenset({"al", "da", "de", "del", "den", "der", "di", "du", "la", "le", "van", "von"})


def abstract_text_quality(text: str) -> tuple[int, int, int]:
    latin_tokens = re.findall(r"[A-Za-z]+(?:['’\-][A-Za-z]+)*|\d+", text)
    cjk_characters = len(re.findall(r"[\u4e00-\u9fff]", text))
    long_token_penalty = sum(max(0, len(token) - 24) for token in latin_tokens)
    longest_token = max((len(token) for token in latin_tokens), default=0)
    return len(latin_tokens) + cjk_characters - long_token_penalty, len(text.split()), -longest_token


def isolated_latin_letter_count(text: str) -> int:
    return len(re.findall(r"(?<![A-Za-z])[A-Za-z](?![A-Za-z])", text))


def has_suspicious_latin_letter_spacing(text: str) -> bool:
    return bool(re.search(r"(?<![A-Za-z])(?:[A-Za-z]\s+){4,}[A-Za-z](?![A-Za-z])", text))


def repair_pdf_glyph_artifacts(text: str) -> str:
    marker = r"(?:\(cid:\d+\)|/?C\d{3,8}|\x01)"
    text = re.sub(r"\bN\s*!\s*(?=\d)", "N=", text)
    text = re.sub(
        rf"\b([A-Za-z]+)\s*{marker}\s*(s)\b",
        r"\1'\2",
        text,
    )
    return re.sub(
        rf"\b([A-Za-z]*s)\s*{marker}\s*(?=[A-Za-z])",
        r"\1' ",
        text,
    )


def abstract_meets_minimum(abstract: str) -> bool:
    word_count = len(re.findall(r"\b[A-Za-z]+\b", abstract))
    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", abstract))
    sentence_count = len(re.findall(r"[.!?。！？]", abstract))
    return (word_count >= 40 or cjk_count >= 40) and sentence_count >= 2


def is_abstract_sentinel(value: object) -> bool:
    return str(value or "").strip().casefold() in {"null", "none", "undefined", "n/a", "na", "nil"}


def normalize_abstract(value: object) -> str:
    """将常见的空值标记视作缺失摘要。"""
    text = str(value or "").strip()
    if is_abstract_sentinel(text):
        return ""
    return text


def abstract_appears_truncated(text: str) -> bool:
    if not text:
        return False
    if re.search(r"(?:展开全部|显示全部|阅读全文|继续阅读)", text, re.IGNORECASE):
        return True
    if re.search(r"(?:\.{3,}|…+|⋯+)\s*$", text):
        return True

    pairs = {"(": ")", "[": "]", "{": "}", "（": "）", "［": "］", "【": "】"}
    reverse_pairs = {closer: opener for opener, closer in pairs.items()}
    openers = []
    for char in text:
        if char in pairs:
            openers.append(char)
        elif char in reverse_pairs and openers and openers[-1] == reverse_pairs[char]:
            openers.pop()
    if openers:
        return True

    # 连字符后只剩一个字母，通常意味着单词被截断。
    if re.search(r"\b[A-Za-z]{2,}[-‐‑–][A-Za-z]\s*$", text):
        return True

    # 英文摘要预览可能在单词中间被截断。
    if len(text) >= 100 and re.search(r"\s+[a-z]\s*$", text):
        return True

    # 中文摘要若以连接词或未完成的短语结尾，可能已被截断。
    return bool(re.search(r"(?:共同|并且|以及|包括|例如|其中|及其|或者|和|与|及|或|但|而|当|在|对|为|是|的)\s*$", text))


def is_non_substantive_abstract(text: str, title: str | None = None) -> bool:
    normalized = " ".join(str(text or "").split())
    link_only_patterns = (
        r"(?:https?://|www\.)[^\s<>]+",
        r"\[[^\]]{1,300}\]\((?:https?://|www\.)[^)\s]+\)",
        r"<a\b[^>]*>.*?</a>",
    )
    # 列表序号、项目符号和分隔符本身不能提供摘要证据。
    remainder, links = re.subn("|".join(link_only_patterns), "", normalized, flags=re.IGNORECASE)
    if links and not any(char.isalpha() for char in remainder):
        return True
    # 提取后换行可能已被合并。保留以 Contents of 或“目录结构”等词开头的正文。
    if re.match(
        r"^(?:(?:table\s+of\s+)?contents|目录)"
        r"(?:\s*[:：]|$|\s+(?:chapter|section|part)\s+|\s+\d+(?:[.、)]|\s)|\s*第[零一二三四五六七八九十百\d]+[章节篇])",
        normalized,
        re.IGNORECASE,
    ):
        return True

    compact_text = re.sub(r"[^a-z0-9]", "", normalized.casefold())
    compact_title = re.sub(r"[^a-z0-9]", "", str(title or "").casefold())
    if compact_title and re.fullmatch(re.escape(compact_title) + r"\d{1,3}", compact_text):
        return True
    if re.match(
        r"^(?:this\s+)?(?:chapter|book|article|report)\s+contains\s+(?:sections?|chapters?)\s+titled\s*:",
        normalized,
        re.IGNORECASE,
    ):
        return True
    if re.fullmatch(
        r"[\"“]?.{3,240}?[\"”]?\s+published\s+on\s+by\s+[^.!?]{2,120}[.!]?",
        normalized,
        re.IGNORECASE,
    ):
        return True

    title_text = " ".join(str(title or "").casefold().split())
    if any(term in title_text for term in ("biography", "autobiography", "memoir", "传记", "自传", "回忆录")):
        return False

    chinese_biography_markers = (
        r"(?:出生于|生于)",
        r"毕业于",
        r"获[^。；]{0,24}(?:博士|硕士)学位",
        r"(?:曾任|现任|任)[^。；]{0,32}(?:教授|研究员|主席|主任|院长)",
        r"\b\d{4}\s*[—–-]\s*\d{4}\b",
        r"(?:社会学家|心理学家|历史学家|教育学家|作家)",
    )
    if sum(bool(re.search(pattern, normalized)) for pattern in chinese_biography_markers) >= 3:
        return True

    english_biography_markers = (
        r"\bborn\s+(?:in|on)\b",
        r"\bgraduated\s+from\b",
        r"\b(?:received|earned)\s+(?:his|her|their)\s+(?:ph\.?d\.?|doctorate|master'?s degree)\b",
        r"\b(?:served|worked)\s+as\s+(?:a|an)\s+(?:professor|researcher|chair|president)\b",
        r"\bprofessor\s+at\b",
        r"\b\d{4}\s*[—–-]\s*\d{4}\b",
    )
    return sum(bool(re.search(pattern, normalized, re.IGNORECASE)) for pattern in english_biography_markers) >= 3


def abstract_sentence_count(text: str) -> int:
    return len(re.findall(r"[。！？][。！？.!?]*|[.!?](?=\s|$)", str(text or "")))


def is_brief_abstract(text: str) -> bool:
    return bool(text) and len(text) <= BRIEF_ABSTRACT_MAX_CHARS and abstract_sentence_count(text) <= 2


def source_abstract_is_materially_richer(candidate: str, reference_abstract: str) -> bool:
    if len(candidate) < RICHER_SOURCE_ABSTRACT_MIN_CHARS:
        return False
    if len(candidate) < len(reference_abstract) * 2:
        return False
    return abstract_sentence_count(candidate) >= abstract_sentence_count(reference_abstract) + 2


def abstract_appears_ocr_corrupted(text: str) -> bool:
    normalized = " ".join(str(text or "").split())
    if len(normalized) < 80:
        return False
    if re.search(r"/H\d{3,}\b", normalized):
        return True
    known_compounds = {"alpha", "beta", "covid", "delta", "gamma", "model", "phase", "study", "version"}
    candidates = re.findall(r"\b([a-z]{3,})\d+([a-z]{2,})\b", normalized)
    return any(prefix.casefold() not in known_compounds for prefix, _suffix in candidates)


def abstract_corruption(candidate: str | None) -> str | None:
    if candidate and abstract_appears_ocr_corrupted(candidate):
        return "mapping"
    if candidate and has_suspicious_latin_letter_spacing(candidate):
        return "spacing"
    return None


def usable_abstract(candidate: str | None, title: str | None = None) -> bool:
    text = normalize_abstract(candidate)
    return bool(
        text and not abstract_corruption(text) and not abstract_appears_truncated(text)
        and not is_non_substantive_abstract(text, title)
    )


def preferred_abstract_candidate(candidates: Iterable[str | None], title: str | None = None) -> str | None:
    """按序选择合格摘要，全部不合格时优先保留损坏候选供 OCR 和错误诊断。"""
    rejected = None
    for candidate in candidates:
        if not candidate:
            continue
        if usable_abstract(candidate, title):
            return candidate
        if not rejected or (abstract_corruption(candidate) and abstract_corruption(rejected) != "mapping"):
            rejected = candidate
    return rejected
