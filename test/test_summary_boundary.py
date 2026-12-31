"""核对模型响应与传入模型的唯一来源证据。"""

import io
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.error import HTTPError

import pytest

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.extensions import deepseek
from researcher.extensions.summarize import Summarizer
from researcher.extensions.zotero.items import ZoteroItems
from researcher.main import execute
from researcher.reading import pdf, quality
from researcher.wiki.query import list_sources


def test_model_json_boundary():
    from researcher.extensions.deepseek import parse_summary

    response = {"choices": [{"message": {"content": '{"one_sentence_summary":" 摘要 ","key_points":[" 证据 "]}'}}]}
    assert parse_summary(response) == ("摘要", ["证据"])
    with pytest.raises(RuntimeError, match="empty JSON"):
        parse_summary({"choices": []})


_SETTINGS = {"model": "example-model", "api_key": "test-key"}
_TEXT = (
    "This study examined memory performance in two groups of students during a reading task. "
    "Participants completed an initial assessment before writing a short description of each story. "
    "The results showed consistent patterns across the groups. "
    "The findings support an association between reading time and recall accuracy."
)
_COMPANION = "raw/study-zotero-fulltext.txt"
_PDF = "raw/study.pdf"
_SPACED = _TEXT.replace("memory", "m e m o r y")
_TRUNCATED = _TEXT[:-5] + "..."
_CONTENTS = "This chapter contains sections titled: " + _TEXT
_FAILED = {"success": False, "error": "无法读取 PDF"}
_READABLE = {"success": True, "page_texts": ["Introduction\nThis page provides background and discusses related work."]}


def _bind(root, page, raw_path, *, key="ABCDEFGH"):
    source = root / "sources" / page
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(
        "---\ntitle: Test study\npageType: source\nid: source.study\nzotero_type: review\n"
        f"zotero_item_key: {key}\nraw_path: {raw_path}\n---\n", encoding="utf-8"
    )


def _text(root, path, abstract):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"Abstract\n{abstract}\nKeywords: study\n", encoding="utf-8")


def _page(abstract):
    return f"Abstract\n{abstract}\nKeywords: study"


def _bind_pdf(root):
    _bind(root, "study.md", _PDF)
    (root / "raw").mkdir(exist_ok=True)
    (root / _PDF).write_bytes(b"fixture")


def _run(root, zotero="", explicit=None):
    item = {
        "key": "ABCDEFGH",
        "data": {"title": "Test study", "itemType": "journalArticle", "abstractNote": zotero},
    }
    with (
        patch.object(ZoteroItems, "zotero_item", return_value=item),
        patch.object(ZoteroItems, "pdf", return_value=None),
        patch.object(deepseek, "generate", return_value={"one_sentence_summary": "摘要", "key_points": []}) as model,
    ):
        result = Summarizer({"wiki_root": root, "summarize": _SETTINGS}).summarize("ABCDEFGH", abstract=explicit)
    return result, model


def _bad_text(root, *, companion=True):
    _text(root, _COMPANION, _TEXT.replace("memory", "m e m o r y"))
    if companion:
        (root / "raw/study.pdf").write_bytes(b"fixture")
    _bind(root, "study.md", "raw/study.pdf" if companion else _COMPANION)


@pytest.mark.parametrize("extracted", [None, _FAILED, _READABLE], ids=["direct", "pdf-failed", "pdf-readable"])
def test_corrupt_text_is_rejected_with_its_path(tmp_path, extracted):
    _bad_text(tmp_path, companion=extracted is not None)
    with patch.object(pdf, "extract_pdf", return_value=extracted) as extract:
        result, model = _run(tmp_path)
    model.assert_not_called()
    assert not result["success"] and result["abstract"] is None
    assert result["abstract_source"] is None
    assert result["source_abstract_ocr_corrupted"]
    assert result["abstract_evidence_path"] == _COMPANION
    assert any(isinstance(error, dict) and error["code"] == "source-abstract-ocr-corrupted"
               for error in result["errors"])
    assert extract.call_count == int(extracted is not None)


@pytest.mark.parametrize("extracted", [_FAILED, _READABLE], ids=["pdf-failed", "pdf-readable"])
def test_corrupt_companion_does_not_hide_clean_second_file(tmp_path, extracted):
    _bad_text(tmp_path)
    second = "raw/papers/study-zotero-fulltext.txt"
    _text(tmp_path, second, _TEXT)
    with patch.object(pdf, "extract_pdf", return_value=extracted) as extract:
        result, model = _run(tmp_path)
    assert result["success"] and result["abstract"] == _TEXT
    assert result["abstract_source"] == "source_text_abstract"
    assert result["abstract_evidence_path"] == second
    assert result["yaml"]["raw_path"] == "raw/study.pdf"
    model.assert_called_once_with(_TEXT, _SETTINGS)
    extract.assert_called_once()


@pytest.mark.parametrize("extracted", [_FAILED, _READABLE], ids=["pdf-failed", "pdf-readable"])
def test_corrupt_companion_cannot_replace_brief_zotero_abstract(tmp_path, extracted):
    _bad_text(tmp_path)
    short = "Reading time was associated with recall accuracy."
    with patch.object(pdf, "extract_pdf", return_value=extracted) as extract:
        result, model = _run(tmp_path, zotero=short)
    assert result["success"] and result["abstract"] == short
    assert result["abstract_source"] == "zotero_abstract"
    assert result["abstract_evidence_path"] is None
    assert result["source_abstract_ocr_corrupted"] and not result["zotero_abstract_incomplete_vs_source"]
    model.assert_called_once_with(short, _SETTINGS)
    extract.assert_called_once()


@pytest.mark.parametrize("ocr", [
    {"success": True, "image_ocr": []},
    {"success": True, "image_ocr_error": "OCR unavailable"},
    {"success": False, "error": "OCR failed"},
    {"success": True, "image_ocr": [{"text": _page(_SPACED)}]},
], ids=["empty", "unavailable", "failed", "corrupt"])
def test_pdf_spacing_failure_preserves_diagnostic(tmp_path, ocr):
    _bind_pdf(tmp_path)
    extracted = {"success": True, "page_texts": [_page(_SPACED)]}
    with patch.object(pdf, "extract_pdf", side_effect=[extracted, ocr]) as extract:
        result, model = _run(tmp_path)
    model.assert_not_called()
    assert extract.call_count == 2 and extract.call_args.kwargs["ocr"] is True
    assert not result["success"] and result["abstract"] is None
    assert result["errors"][-1]["code"] == "source-pdf-text-spacing-corrupted"
    assert result["source_abstract_ocr_corrupted"] is True
    assert result["abstract_evidence_path"] == _PDF
    note = ocr.get("error") or ocr.get("image_ocr_error")
    if note:
        assert note in result["errors"][-1]["message"]


@pytest.mark.parametrize(("ocr", "code", "corrupted"), [
    ({"success": False, "error": "无法识别扫描件"}, "source-pdf-ocr-failed", False),
    ({"success": True, "image_ocr": [{"text": _page(_SPACED)}]}, "source-pdf-text-spacing-corrupted", True),
])
def test_empty_companion_preserves_scan_error(tmp_path, ocr, code, corrupted):
    _bind_pdf(tmp_path)
    (tmp_path / _COMPANION).touch()
    scan = {"success": True, "page_texts": [""]}
    with patch.object(pdf, "extract_pdf", side_effect=[scan, ocr]) as extract:
        result, model = _run(tmp_path)
    assert extract.call_count == 2
    model.assert_not_called()
    assert not result["success"] and result["abstract_evidence_path"] == _PDF
    assert result["source_abstract_ocr_corrupted"] is corrupted
    assert result["errors"][-1]["code"] == code


def test_unreadable_companion_keeps_its_error_and_still_allows_fallback(tmp_path, monkeypatch):
    _bind_pdf(tmp_path)
    unreadable = tmp_path / _COMPANION
    unreadable.touch()
    open_file = Path.open

    def deny_companion(path, *args, **kwargs):
        if path == unreadable:
            raise PermissionError("无法读取伴随文件")
        return open_file(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny_companion)
    with patch.object(pdf, "extract_pdf", return_value=_READABLE):
        result, model = _run(tmp_path)
        assert not result["success"] and result["abstract_evidence_path"] == _COMPANION
        assert result["errors"][-1]["code"] == "source-text-extraction-failed"
        model.assert_not_called()
        _text(tmp_path, "raw/papers/study-zotero-fulltext.txt", _TEXT)
        fallback, model = _run(tmp_path)
    assert fallback["success"] and fallback["abstract_evidence_path"] == "raw/papers/study-zotero-fulltext.txt"
    model.assert_called_once_with(_TEXT, _SETTINGS)


@pytest.mark.parametrize("layers", [
    {"page_texts": [_page(_TEXT)], "pdfplumber_page_texts": [_page(_SPACED)], "column_page_abstracts": [_SPACED]},
    {"page_texts": [_page(_SPACED)], "pdfplumber_page_texts": [_page(_TEXT)], "column_page_abstracts": [_SPACED]},
    {"page_texts": [_page(_SPACED)], "pdfplumber_page_texts": [_page(_SPACED)], "column_page_abstracts": [_TEXT]},
    {"page_texts": [_page(_SPACED), _page(_TEXT)]},
    {"page_texts": [_page(_SPACED)], "pdfplumber_page_texts": ["", _page(_TEXT)]},
    {"page_texts": [_page(_SPACED)], "column_page_abstracts": [None, _TEXT]},
    {"page_texts": [_page(_SPACED)], "pdfplumber_page_texts": _page(_TEXT).split(" ", 1)},
    {"page_texts": [_page(_TEXT)], "pdfplumber_page_texts": _page(_SPACED).split(" ", 1)},
], ids=["text", "layout", "column", "next-text", "next-layout", "next-column", "cross-clean", "cross-dirty"])
def test_pdf_clean_candidate_precedes_spacing_damage(tmp_path, layers):
    _bind_pdf(tmp_path)
    with patch.object(pdf, "extract_pdf", return_value={"success": True, **layers}) as extract:
        result, model = _run(tmp_path)
    extract.assert_called_once()
    assert result["success"] and result["abstract_evidence_path"] == _PDF
    assert not result["source_abstract_ocr_corrupted"]
    model.assert_called_once_with(_TEXT, _SETTINGS)


@pytest.mark.parametrize("candidate", [
    "N/A", "null", "https://example.test/article", "Table of Contents", _CONTENTS,
    _TRUNCATED, _TEXT + "阅读全文", "Test study 23",
], ids=["missing", "null", "url", "contents", "listing", "truncated", "read-more", "title-page"])
def test_pdf_unusable_text_never_reaches_model(tmp_path, candidate):
    _bind_pdf(tmp_path)
    extracted = {"success": True, "page_texts": [_page(candidate), *_READABLE["page_texts"]]}
    with patch.object(pdf, "extract_pdf", return_value=extracted) as extract:
        result, model = _run(tmp_path)
    extract.assert_called_once()
    model.assert_not_called()
    assert not result["success"] and result["abstract"] is None
    assert result["abstract_evidence_path"] == _PDF
    assert result["errors"][-1]["code"] == "source-pdf-abstract-not-found"
    assert not result["source_abstract_ocr_corrupted"]


@pytest.mark.parametrize("listing", [
    "Table of Contents\nChapter 1. Memory\nChapter 2. Methods",
    "目录\n第一章 记忆\n第二章 方法",
    "Contents\n1. Motivation\n2. Results",
    "https://example.test/first\nhttps://example.test/second",
    "[Full text](https://example.test/article)\nhttps://example.test/appendix",
    "- https://example.test/first\n- https://example.test/second",
    "1. https://example.test/first\n2. https://example.test/second",
    "https://example.test/first | https://example.test/second",
])
def test_automatic_evidence_skips_multiline_listings(tmp_path, listing):
    _bind_pdf(tmp_path)
    pages = [_page(listing), *_READABLE["page_texts"]]
    with patch.object(pdf, "extract_pdf", return_value={"success": True, "page_texts": pages}):
        missing, unused = _run(tmp_path, zotero=listing)
        assert not missing["success"] and missing["zotero_abstract_non_substantive"]
        assert missing["abstract_evidence_path"] == _PDF
        unused.assert_not_called()
        pages.append(_page(_TEXT))
        result, model = _run(tmp_path, zotero=listing)
    assert result["success"] and result["abstract_source"] == "source_pdf_abstract"
    model.assert_called_once_with(_TEXT, _SETTINGS)


@pytest.mark.parametrize("text", [
    "Contents of working memory varied with reading time.",
    "目录结构影响了检索效率。",
    "https://example.test/data provides the data used to replicate the findings.",
])
def test_automatic_evidence_keeps_substantive_text(tmp_path, text):
    result, model = _run(tmp_path, zotero=text)
    assert result["success"] and result["abstract_source"] == "zotero_abstract"
    model.assert_called_once_with(text, _SETTINGS)


@pytest.mark.parametrize("layers", [
    {"page_texts": [_page(_TRUNCATED)], "pdfplumber_page_texts": [_page(_TEXT)]},
    {"page_texts": [_page(_TEXT)], "column_page_abstracts": [_CONTENTS]},
    {"page_texts": [_page("N/A"), _page(_TEXT)]},
    {"page_texts": [_page("Test study 23"), _page(_TEXT)]},
    {"page_texts": ["Abstract\nN/A", _page(_TEXT)]},
    {"page_texts": [_page(_TRUNCATED)], "pdfplumber_page_texts": _page(_TEXT).split(" ", 1)},
], ids=["layout", "column", "later", "title-page", "new-heading", "cross-page"])
def test_pdf_rejects_incomplete_before_comparison(tmp_path, layers):
    _bind_pdf(tmp_path)
    with patch.object(pdf, "extract_pdf", return_value={"success": True, **layers}) as extract:
        result, model = _run(tmp_path)
    extract.assert_called_once()
    assert result["success"]
    model.assert_called_once_with(_TEXT, _SETTINGS)


@pytest.mark.parametrize("clean", [False, True])
def test_ocr_skips_unusable_evidence(tmp_path, clean):
    _bind_pdf(tmp_path)
    pages = [{"text": _page("null")}, {"text": _page(_TRUNCATED)}]
    if clean:
        pages.append({"text": _page(_TEXT)})
    scan = {"success": True, "page_texts": [""]}
    ocr = {"success": True, "image_ocr": pages}
    with patch.object(pdf, "extract_pdf", side_effect=[scan, ocr]) as extract:
        result, model = _run(tmp_path)
    assert extract.call_count == 2 and extract.call_args.kwargs["ocr"] is True
    assert result["success"] is clean and result["abstract_evidence_path"] == _PDF
    if clean:
        model.assert_called_once_with(_TEXT, _SETTINGS)
    else:
        model.assert_not_called()
        assert result["errors"][-1]["code"] == "source-pdf-abstract-not-found"


@pytest.mark.parametrize("candidate", [_CONTENTS, _TRUNCATED], ids=["listing", "truncated"])
@pytest.mark.parametrize("source_type", ["text", "xml"])
@pytest.mark.parametrize("zotero", ["", "Reading time predicted recall."])
def test_text_and_xml_reject_unusable_abstracts(tmp_path, candidate, source_type, zotero):
    path = _COMPANION if source_type == "text" else "raw/study.xml"
    _bind(tmp_path, "study.md", path)
    if source_type == "text":
        _text(tmp_path, path, candidate)
    else:
        (tmp_path / "raw").mkdir()
        (tmp_path / path).write_text(f"<article><abstract><p>{candidate}</p></abstract></article>", encoding="utf-8")
    result, model = _run(tmp_path, zotero=zotero)
    if zotero:
        model.assert_called_once_with(zotero, _SETTINGS)
        assert result["abstract_source"] == "zotero_abstract"
        assert result["abstract_evidence_path"] is None and not result["zotero_abstract_incomplete_vs_source"]
    else:
        model.assert_not_called()
        assert not result["success"] and result["abstract_evidence_path"] == path
        assert result["errors"][-1]["code"] == f"source-{source_type}-abstract-not-found"


@pytest.mark.parametrize("candidate", [_SPACED, _TRUNCATED, _CONTENTS], ids=["spacing", "truncated", "listing"])
def test_jats_skips_rejected_first_abstract(tmp_path, candidate):
    path = "raw/study.jats"
    _bind(tmp_path, "study.md", path)
    (tmp_path / "raw").mkdir()
    nodes = "".join(f"<abstract><p>{text}</p></abstract>" for text in (candidate, _TEXT))
    (tmp_path / path).write_text(f"<article>{nodes}</article>", encoding="utf-8")
    result, model = _run(tmp_path)
    assert result["success"] and result["abstract_evidence_path"] == path
    model.assert_called_once_with(_TEXT, _SETTINGS)


@pytest.mark.parametrize("extracted", [_FAILED, _READABLE, {"success": True, "page_texts": [_page(_TRUNCATED)]}])
def test_unusable_companion_does_not_hide_clean_second_file(tmp_path, extracted):
    _bind_pdf(tmp_path)
    _text(tmp_path, _COMPANION, _CONTENTS)
    second = "raw/papers/study-zotero-fulltext.txt"
    _text(tmp_path, second, _TEXT)
    with patch.object(pdf, "extract_pdf", return_value=extracted) as extract:
        result, model = _run(tmp_path)
    extract.assert_called_once()
    assert result["success"] and result["abstract_evidence_path"] == second
    model.assert_called_once_with(_TEXT, _SETTINGS)


def test_valid_short_pdf_and_explicit_verified_argument_are_preserved(tmp_path):
    _bind_pdf(tmp_path)
    short = "Reading time predicted recall."
    with patch.object(pdf, "extract_pdf", return_value={"success": True, "page_texts": [_page(short)]}) as extract:
        result, model = _run(tmp_path)
        assert result["abstract_source"] == "source_pdf_abstract"
        model.assert_called_once_with(short, _SETTINGS)
        explicit, explicit_model = _run(tmp_path, explicit=_TRUNCATED)
        assert explicit["abstract_source"] == "argument_abstract"
        explicit_model.assert_called_once_with(_TRUNCATED, _SETTINGS)
    extract.assert_called_once()


def test_explicit_abstract_skips_bound_file(tmp_path):
    _bad_text(tmp_path)
    with patch.object(pdf, "extract_pdf") as extract:
        result, model = _run(tmp_path, zotero="Zotero description.", explicit="Verified description.")
    assert result["abstract_source"] == "argument_abstract"
    model.assert_called_once_with("Verified description.", _SETTINGS)
    extract.assert_not_called()


def test_unique_nested_binding_supplies_both_metadata_and_evidence(tmp_path):
    _bind(tmp_path, "topic/study.md", _COMPANION, key="abcdefgh")
    _text(tmp_path, _COMPANION, _TEXT)
    assert list_sources(tmp_path) == []
    result, model = _run(tmp_path)
    assert result["success"] and result["abstract_evidence_path"] == _COMPANION
    assert result["yaml"]["id"] == "source.study" and result["yaml"]["zotero_type"] == "review"
    model.assert_called_once_with(_TEXT, _SETTINGS)


def test_duplicate_binding_across_directories_skips_all_bound_evidence(tmp_path):
    _bind(tmp_path, "study.md", _COMPANION)
    _bind(tmp_path, "topic/other.md", "raw/other.txt", key="abcdefgh")
    _text(tmp_path, _COMPANION, _TEXT)
    assert [row["file"] for row in list_sources(tmp_path)] == ["study.md"]
    result, model = _run(tmp_path)
    model.assert_not_called()
    assert not result["success"] and result["abstract"] is None
    assert result["abstract_evidence_path"] is None and result["abstract_source"] is None
    assert "raw_path" not in result["yaml"] and result["yaml"]["id"] != "source.study"


@pytest.mark.parametrize("status", [401, 402, 403, 429])
def test_http_denial_is_not_retried(status):
    error = HTTPError("https://example.test", status, "private", {}, None)
    with patch("researcher.extensions.deepseek.open_service", side_effect=error) as request:
        with pytest.raises(RuntimeError, match=f"HTTP {status}") as failure:
            deepseek.generate(_TEXT, _SETTINGS)
    assert "private" not in str(failure.value)
    request.assert_called_once()


@pytest.mark.parametrize("body", [
    {"error": {"code": "insufficient_balance", "message": "private"}},
    {"code": 402, "message": "private", "choices": []},
    {"code": 402, "message": "Insufficient balance", "choices": [{"message": {"content": " "}}]},
    {"code": "401", "message": "private", "choices": [{"finish_reason": "length"}]},
    {"code": "insufficient_balance", "choices": [{"message": {"content": "{"}}]},
    {"code": 403, "choices": [{"message": {"content": '{"one_sentence_summary":"摘要","key_points":[]}'}}]},
    {"choices": [{"finish_reason": "content_filter", "message": {"content": ""}}]},
    {"choices": [{"message": {"refusal": "private", "content": ""}}]},
])
def test_service_rejection_is_not_an_empty_response(body):
    with patch("researcher.extensions.deepseek.open_service") as request:
        request.return_value.__enter__.return_value.read.return_value = json.dumps(body).encode()
        with pytest.raises(RuntimeError) as failure:
            deepseek.generate(_TEXT, _SETTINGS)
    assert "private" not in str(failure.value)
    assert "Insufficient balance" not in str(failure.value)
    request.assert_called_once()


@pytest.mark.parametrize("code", [0, "0", 200, "200", "OK", "success"])
def test_success_status_preserves_empty_json_retry(code):
    empty = {"code": code, "message": "ok", "choices": []}
    valid = {"code": code, "choices": [{"message": {"content": '{"one_sentence_summary":"摘要","key_points":[]}'}}]}
    with patch.object(deepseek, "_completion", side_effect=[empty, valid]) as request:
        assert deepseek.generate(_TEXT, _SETTINGS) == {"one_sentence_summary": "摘要", "key_points": []}
    assert request.call_count == 2


@pytest.mark.parametrize("length", [80, 81])
def test_summary_hard_limit_counts_only_non_whitespace(length):
    summary = " \n".join("字" * length)
    content = json.dumps({"one_sentence_summary": summary, "key_points": ["证据"]})
    response = {"choices": [{"message": {"content": content}}]}
    with patch.object(deepseek, "_completion", return_value=response) as request:
        if length == 80:
            assert deepseek.generate(_TEXT, _SETTINGS)["one_sentence_summary"] == summary
            request.assert_called_once()
        else:
            with pytest.raises(RuntimeError, match="last candidate: 81 characters"):
                deepseek.generate(_TEXT, _SETTINGS)
            assert request.call_count == 7


@pytest.mark.parametrize("reference_size, reference_sentences, size, sentences, use_file", [
    (180, 2, 360, 4, True),
    (181, 2, 362, 4, False),
    (180, 3, 360, 5, False),
    (180, 2, 359, 4, False),
    (180, 2, 360, 3, False),
    (70, 1, 160, 3, True),
    (70, 1, 159, 3, False),
])
def test_replacement_thresholds(tmp_path, reference_size, reference_sentences, size, sentences, use_file):
    def paragraph(length, count):
        prefix = "资料。 " * (count - 1)
        return prefix + "文" * (length - len(prefix) - 1) + "。"

    reference = paragraph(reference_size, reference_sentences)
    bound = paragraph(size, sentences)
    candidate = {"abstract": bound, "path": _COMPANION, "source_type": "text"}
    with patch.object(Summarizer, "_bound_source_abstract", return_value=candidate) as read:
        result, model = _run(tmp_path, zotero=reference)
    assert read.call_count == int(reference_size <= 180 and reference_sentences <= 2)
    assert result["zotero_abstract_incomplete_vs_source"] is use_file
    assert result["abstract_evidence_path"] == (_COMPANION if use_file else None)
    model.assert_called_once_with(bound if use_file else reference, _SETTINGS)


@pytest.mark.parametrize("reference_sentences, bound_sentences, separator, use_file", [
    (1, 3, "", True),
    (3, 5, " ", False),
])
def test_chinese_replacement_without_spaces(tmp_path, reference_sentences, bound_sentences, separator, use_file):
    reference = ("文" * 20 + "。") * reference_sentences
    bound = separator.join(["文" * 60 + "。"] * bound_sentences)
    _bind(tmp_path, "study.md", _COMPANION)
    _text(tmp_path, _COMPANION, bound)
    result, model = _run(tmp_path, zotero=reference)
    assert result["zotero_abstract_incomplete_vs_source"] is use_file
    assert result["abstract_evidence_path"] == (_COMPANION if use_file else None)
    model.assert_called_once_with(bound if use_file else reference, _SETTINGS)


def test_sentence_count_preserves_english_boundaries_and_groups_punctuation():
    assert quality.abstract_sentence_count("甲！？乙！！丙。") == 3
    assert quality.abstract_sentence_count("One?Two! 1.25. Three...") == 3


@pytest.mark.parametrize("path", ["raw/../other.txt", "sources/other.txt", "../other.txt"])
def test_nested_binding_cannot_read_outside_raw(tmp_path, path):
    _bind(tmp_path, "topic/study.md", path)
    _text(tmp_path, "other.txt", _TEXT)
    with patch("researcher.extensions.summarize.text_file_abstract") as read:
        result, model = _run(tmp_path)
    assert not result["success"] and result["abstract"] is None
    assert "raw_path" not in result["yaml"]
    read.assert_not_called()
    model.assert_not_called()


def _execute(root, item, *args):
    cfg = {
        "manage": {"wiki_root": str(root), "zotero": {"library_id": "123", "api_key": "item-key-fixture"}},
        "summarize": _SETTINGS,
    }
    response = {"choices": [{"message": {"content": '{"one_sentence_summary":"研究结论。","key_points":["证据"]}'}}]}
    with (
        patch("researcher.extensions.zotero.client.open_service",
              side_effect=[io.BytesIO(json.dumps(item).encode()), io.BytesIO(b"[]")]) as zotero,
        patch.object(deepseek, "open_service", return_value=io.BytesIO(json.dumps(response).encode())) as model,
    ):
        code, result = execute(["manage", "summarize", "--item-key", "ABCD1234", *args], cfg=cfg)
    return code, result, zotero, model


@pytest.mark.parametrize("outer, inner", [
    ({"key": "EFGH5678"}, {"key": "EFGH5678"}),
    ({"key": "EFGH5678"}, {}),
    ({}, {"key": "EFGH5678"}),
    ({"deleted": True}, {}),
    ({}, {"deleted": True}),
    ({"parentItem": "EFGH5678"}, {}),
    ({}, {"parentItem": "EFGH5678"}),
])
def test_invalid_zotero_identity_skips_attachments_and_model(tmp_path, outer, inner):
    data = {"key": "ABCD1234", "itemType": "journalArticle", "title": "Private article", "abstractNote": _TEXT}
    item = {"key": "ABCD1234", "data": data | inner} | outer
    code, result, zotero, model = _execute(tmp_path, item)
    model.assert_not_called()
    zotero.assert_called_once()
    assert code == 1 and not result["success"]
    assert result["item_key"] == "ABCD1234"
    assert "Private article" not in json.dumps(result)


@pytest.mark.parametrize("origin", [None, "source_text_abstract", "argument_abstract"])
def test_corrupt_zotero_spacing_never_reaches_model(tmp_path, origin):
    damaged = _TEXT.replace("writing", "w r i t i n g")
    item = {"key": "ABCD1234", "data": {"itemType": "journalArticle", "title": "Study", "abstractNote": damaged}}
    if origin:
        _bind(tmp_path, "study.md", _COMPANION, key="ABCD1234")
        _text(tmp_path, _COMPANION, _TEXT)
    explicit = "Explicit verified description."
    args = ["--abstract", explicit] if origin == "argument_abstract" else []
    code, result, zotero, model = _execute(tmp_path, item, *args)
    assert result["zotero_abstract_ocr_corrupted"]
    assert result["abstract_source"] == origin
    assert zotero.call_count == 2
    if origin is None:
        assert code == 1 and result["abstract"] is None
        assert any(isinstance(error, dict) and error["code"] == "zotero-abstract-ocr-corrupted"
                   for error in result["errors"])
        model.assert_not_called()
    else:
        expected = explicit if args else _TEXT
        assert code == 0 and result["abstract"] == expected
        assert result["abstract_evidence_path"] == (None if args else _COMPANION)
        model.assert_called_once()
        prompt = json.loads(model.call_args.args[0].data)["messages"][-1]["content"]
        assert expected in prompt and damaged not in prompt
