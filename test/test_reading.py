"""验证本地解析无需摘要服务或用户配置。"""

import os
from pathlib import Path
import sys

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.reading.abstract import abstract_section, select_pdf_abstract_candidate_pair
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
