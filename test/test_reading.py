"""验证本地解析无需摘要服务或用户配置。"""

import os
from pathlib import Path
from subprocess import CompletedProcess
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.reading.abstract import (
    abstract_section, pdf_text_abstract, select_pdf_abstract_candidate_pair, select_pdf_text_abstract,
)
from researcher.reading.quality import abstract_appears_ocr_corrupted
from researcher.reading.text import text_file_abstract


def test_clean_layout_wins():
    dirty = (
        "Across 2 studies (N/H1100523 and N/H1100556), findings consistently showed "
        "that future time perspective was associated with impatience."
    )
    clean = dirty.replace("/H11005", "=")
    assert abstract_appears_ocr_corrupted(dirty)
    assert not abstract_appears_ocr_corrupted(clean)
    assert select_pdf_abstract_candidate_pair(dirty, clean) == clean


def test_pdf_layers_and_ocr_ignore_earlier_spacing_damage():
    dirty = "Abstract\nReading predicted m e m o r y performance.\nKeywords: reading"
    clean = "Reading predicted memory performance."
    later = [dirty, f"Abstract\n{clean}\nKeywords: reading"]
    assert pdf_text_abstract(later) == clean
    assert select_pdf_text_abstract([dirty], later) == clean
    assert select_pdf_text_abstract(later, [dirty]) == clean


def test_pdf_column_rechecks_next_label_after_bad_crop():
    from researcher.reading.layout import pdf_column_abstract

    page = MagicMock(width=600, height=800)
    page.extract_words.return_value = [
        {"text": label, "x0": x, "top": y}
        for x in (30, 340)
        for label, y in (("Abstract", 50), ("Keywords", 240))
    ]
    clean = "Reading predicted memory performance."
    page.crop.return_value.extract_text.side_effect = [
        "Abstract\nReading predicted m e m o r y performance.\nKeywords: reading",
        f"Abstract\n{clean}\nKeywords: reading",
    ]
    assert pdf_column_abstract(page) == clean
    assert page.crop.return_value.close.call_count == 2


def test_text_abstract_stops_at_keywords(tmp_path):
    abstract = (
        "研究比较了不同阅读任务中受试者对词语的回忆表现。"
        "结果显示，受试者在延迟测验中的回忆成绩与阅读时间相关。"
    )
    text = f"摘要\n{abstract}\n关键词：阅读，记忆\n引言\n正文"
    path = tmp_path / "article.txt"
    path.write_text(text, encoding="utf-8-sig")
    assert abstract_section(text) == abstract
    assert text_file_abstract(path, "raw/papers/article.txt", []) == {
        "abstract": abstract,
        "path": "raw/papers/article.txt",
        "source_type": "text",
        "error": None,
    }


def test_text_scan_stops_at_one_million_bytes(tmp_path):
    prefix = "前" * 333_333 + "\n"
    text = (
        "摘要\n研究比较了不同阅读任务中受试者对词语的回忆表现。"
        "结果显示，受试者在延迟测验中的回忆成绩与阅读时间相关。\n关键词：阅读"
    )
    path = tmp_path / "article.txt"
    path.write_bytes((prefix + text).encode("utf-8"))
    result = text_file_abstract(path, "raw/papers/article.txt", [])
    assert result["abstract"] is None
    assert result["error_code"] == "source-text-abstract-not-found"


def test_missing_pdf_is_a_local_error(tmp_path):
    from researcher.reading.pdf import extract_pdf

    path = str(tmp_path / "未下载.pdf")
    assert extract_pdf(path) == {"success": False, "error": f"PDF not found: {path}"}


def test_layout_failure_closes_readers_and_keeps_plain_text(tmp_path):
    from researcher.reading.pdf import extract_pdf

    path = tmp_path / "layout.pdf"
    path.write_bytes(b"fixture")
    with patch("pypdf.PdfReader") as reader, patch("pdfplumber.open") as layout:
        plain_page = MagicMock()
        plain_page.extract_text.return_value = "可读的文本层"
        reader.return_value.__enter__.return_value = reader.return_value
        reader.return_value.pages = [plain_page]
        layout_page = MagicMock()
        layout_page.extract_text.side_effect = ["备用文本层", ValueError("无效版面")]
        layout.return_value.__enter__.return_value.pages = [layout_page]
        result = extract_pdf(str(path))

    assert result["success"], result
    assert result["page_texts"] == ["可读的文本层"]
    assert result["pdfplumber_page_texts"] == []
    assert result["layout_page_texts"] == []
    assert result["column_page_abstracts"] == []
    layout.return_value.__exit__.assert_called_once()
    reader.return_value.__exit__.assert_called_once()


def test_ocr_failure_releases_resources_and_keeps_completed_pages(tmp_path):
    from pypdf import PdfWriter
    from researcher.reading.pdf import extract_pdf

    path = tmp_path / "scan.pdf"
    writer = PdfWriter()
    for _ in range(2):
        writer.add_blank_page(width=72, height=72)
    writer.write(str(path))

    pages = [MagicMock(), MagicMock()]
    document = MagicMock()
    document.__len__.return_value = len(pages)
    document.__getitem__.side_effect = pages
    responses = [
        CompletedProcess([], 0, stdout="eng\n"),
        CompletedProcess([], 0, stdout="A" * 2001),
        CompletedProcess([], 1, stdout="", stderr="第二页识别失败"),
    ]
    with (
        patch("researcher.reading.pdf.which", return_value="tesseract"),
        patch("pypdfium2.PdfDocument", return_value=document),
        patch("researcher.reading.pdf.run_process", side_effect=responses) as run,
    ):
        result = extract_pdf(str(path), ocr=True)

    assert result["success"], result
    assert result["image_ocr"] == [{"page": 1, "text": "A" * 2000}]
    assert result["image_ocr_error"] == "第二页识别失败"
    assert run.call_args_list[0].kwargs["timeout"] == 10
    for page, call in zip(pages, run.call_args_list[1:], strict=True):
        assert call.kwargs["timeout"] == 30
        assert not Path(call.args[0][1]).parent.exists()
        page.render.assert_called_once_with(scale=1.5)
        bitmap = page.render.return_value
        bitmap.to_pil.return_value.close.assert_called_once()
        bitmap.close.assert_called_once()
        page.close.assert_called_once()
    document.close.assert_called_once()


def test_column_extraction_failure_closes_crop():
    from researcher.reading.layout import pdf_column_abstract

    page = MagicMock(width=600, height=800)
    page.extract_words.return_value = [
        {"text": "Abstract", "x0": 30, "top": 50},
        {"text": "Keywords", "x0": 30, "top": 240},
    ]
    crop = page.crop.return_value
    crop.extract_text.side_effect = ValueError("损坏列")
    assert pdf_column_abstract(page) is None
    crop.close.assert_called_once()
