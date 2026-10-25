import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from scripts.summarize.summarizer import Summarizer


def completion(content):
    return {"choices": [{"message": {"content": content}}]}


def valid_completion():
    return completion(json.dumps({
        "one_sentence_summary": "研究发现主要变量之间存在稳定关联。",
        "key_points": ["研究检验了预设关系。", "结果支持作者的核心假设。", "结论限于该研究样本。"],
    }, ensure_ascii=False))


class SummarizerEmptyJsonRetriesTests(unittest.TestCase):
    def _summarizer(self):
        return Summarizer({"summarize": {"api_key": "test-key", "model": "deepseek-flash"}})

    def test_retries_empty_content_then_returns_valid_json(self):
        summarizer = self._summarizer()
        with patch.object(
            Summarizer,
            "_deepseek_completion",
            side_effect=[completion(""), valid_completion()],
        ) as call:
            result = summarizer._call_deepseek("摘要说明变量之间存在关联。")

        self.assertEqual(result["one_sentence_summary"], "研究发现主要变量之间存在稳定关联。")
        self.assertEqual(call.call_count, 2)

    def test_fails_clearly_after_empty_content_retry_limit(self):
        summarizer = self._summarizer()
        with patch.object(Summarizer, "_deepseek_completion", return_value=completion("")) as call:
            with self.assertRaisesRegex(RuntimeError, "empty JSON content after 3 attempts"):
                summarizer._call_deepseek("摘要说明变量之间存在关联。")

        self.assertEqual(call.call_count, 3)

    def test_retries_invalid_json_then_returns_valid_json(self):
        summarizer = self._summarizer()
        with patch.object(
            Summarizer,
            "_deepseek_completion",
            side_effect=[completion("{invalid"), valid_completion()],
        ) as call:
            result = summarizer._call_deepseek("摘要说明变量之间存在关联。")

        self.assertEqual(result["one_sentence_summary"], "研究发现主要变量之间存在稳定关联。")
        self.assertEqual(call.call_count, 2)

    def test_fails_clearly_after_invalid_json_retry_limit(self):
        summarizer = self._summarizer()
        with patch.object(Summarizer, "_deepseek_completion", return_value=completion("{invalid")) as call:
            with self.assertRaisesRegex(RuntimeError, "invalid JSON content after 3 attempts"):
                summarizer._call_deepseek("摘要说明变量之间存在关联。")

        self.assertEqual(call.call_count, 3)


if __name__ == "__main__":
    unittest.main()
