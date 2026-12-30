import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.summarize.summarizer import Summarizer


def completion(content, finish_reason=None):
    choice = {"message": {"content": content}}
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    return {"choices": [choice]}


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

    def test_uses_configured_max_tokens(self):
        summarizer = Summarizer({
            "summarize": {
                "api_key": "test-key",
                "model": "deepseek-flash",
                "max_tokens": 100000,
                "thinking_enabled": False,
            }
        })
        with patch.object(Summarizer, "_deepseek_completion", return_value=valid_completion()) as call:
            summarizer._call_deepseek("摘要说明变量之间存在关联。")

        request_payload = call.call_args.args[3]
        self.assertEqual(request_payload["max_tokens"], 100000)
        self.assertEqual(request_payload["thinking"], {"type": "disabled"})

    def test_thinking_mode_can_be_enabled_from_config(self):
        summarizer = Summarizer({
            "summarize": {
                "api_key": "test-key",
                "model": "deepseek-flash",
                "thinking_enabled": True,
            }
        })
        with patch.object(Summarizer, "_deepseek_completion", return_value=valid_completion()) as call:
            summarizer._call_deepseek("摘要说明变量之间存在关联。")

        request_payload = call.call_args.args[3]
        self.assertEqual(request_payload["thinking"], {"type": "enabled"})

    def test_retries_length_truncated_response_with_shorter_instruction(self):
        summarizer = self._summarizer()
        with patch.object(
            Summarizer,
            "_deepseek_completion",
            side_effect=[completion("", "length"), valid_completion()],
        ) as call:
            result = summarizer._call_deepseek("摘要说明变量之间存在关联。")

        self.assertEqual(result["one_sentence_summary"], "研究发现主要变量之间存在稳定关联。")
        retry_payload = call.call_args_list[1].args[3]
        self.assertIn("输出长度限制", retry_payload["messages"][-1]["content"])

    def test_reports_finish_reason_when_all_responses_are_truncated(self):
        summarizer = self._summarizer()
        with patch.object(
            Summarizer,
            "_deepseek_completion",
            return_value=completion("", "length"),
        ) as call:
            with self.assertRaisesRegex(RuntimeError, "finish_reason=length after 3 attempts"):
                summarizer._call_deepseek("摘要说明变量之间存在关联。")

        self.assertEqual(call.call_count, 3)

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
        retry_payload = call.call_args_list[1].args[3]
        self.assertIn("不是语法有效的 JSON", retry_payload["messages"][-1]["content"])
        self.assertEqual(retry_payload["response_format"], {"type": "json_object"})
        self.assertEqual(retry_payload["model"], "deepseek-flash")

    def test_retries_valid_json_with_invalid_summary_structure(self):
        summarizer = self._summarizer()
        invalid_structure = completion(json.dumps({"one_sentence_summary": "有结论。"}, ensure_ascii=False))
        with patch.object(
            Summarizer,
            "_deepseek_completion",
            side_effect=[invalid_structure, valid_completion()],
        ) as call:
            result = summarizer._call_deepseek("摘要说明变量之间存在关联。")

        self.assertEqual(result["one_sentence_summary"], "研究发现主要变量之间存在稳定关联。")
        self.assertEqual(call.call_count, 2)
        retry_payload = call.call_args_list[1].args[3]
        self.assertIn("必需字段", retry_payload["messages"][-1]["content"])

    def test_fails_clearly_after_invalid_json_retry_limit(self):
        summarizer = self._summarizer()
        with patch.object(Summarizer, "_deepseek_completion", return_value=completion("{invalid")) as call:
            with self.assertRaisesRegex(RuntimeError, "invalid JSON content after 3 attempts"):
                summarizer._call_deepseek("摘要说明变量之间存在关联。")

        self.assertEqual(call.call_count, 3)


if __name__ == "__main__":
    unittest.main()
