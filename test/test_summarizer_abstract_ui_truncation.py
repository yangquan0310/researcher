import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from scripts.summarize.summarizer import Summarizer


class AbstractUiTruncationTests(unittest.TestCase):
    def test_rejects_zotero_preview_ellipsis_followed_by_expand_all(self):
        text = (
            "从1版15次起，作者对本书进行全面修订，并对部分理论内容进行了更新和...，"
            "(展开全部)，侯杰泰博士，香港中文大学教育心理学讲座教授。"
        )
        self.assertTrue(Summarizer._abstract_appears_truncated(text))

    def test_keeps_ordinary_internal_ellipsis_without_ui_marker(self):
        text = "引文中的省略号……只是原文标点；其后还有完整叙述和结论。"
        self.assertFalse(Summarizer._abstract_appears_truncated(text))

    def test_rejects_chinese_abstract_cut_off_at_clause_opener(self):
        text = "当上述条件1、2不能满足时，可采用数据变换；当条件4不满足时，当"
        self.assertTrue(Summarizer._abstract_appears_truncated(text))


if __name__ == "__main__":
    unittest.main()
