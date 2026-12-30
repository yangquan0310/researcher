import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.summarize.summarizer import Summarizer


def completion(summary):
    content = json.dumps(
        {
            "one_sentence_summary": summary,
            "key_points": ["研究指出网络成瘾是主要主题。", "作者使用文献计量方法。", "结论仅描述主题分布。"],
        },
        ensure_ascii=False,
    )
    return {"choices": [{"message": {"content": content}}]}


class SummarizeLengthRetriesTests(unittest.TestCase):
    def _summarizer(self):
        return Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})

    def test_final_compression_retry_can_recover_after_three_regular_retries(self):
        long_summary = "网络成瘾研究主题回顾" * 15
        short_summary = "文献计量回顾显示，中国青少年互联网研究主要关注网络成瘾。"
        summarizer = self._summarizer()

        with patch.object(
            Summarizer,
            "_deepseek_completion",
            side_effect=[completion(long_summary)] * 4 + [completion(short_summary)],
        ) as call:
            result = summarizer._call_deepseek("摘要指出国内青少年互联网研究主要聚焦于网络成瘾。")

        self.assertEqual(result["one_sentence_summary"], short_summary)
        self.assertEqual(call.call_count, 5)
        final_payload = call.call_args.args[3]
        self.assertIn("最终压缩", final_payload["messages"][1]["content"])
        self.assertLessEqual(Summarizer._summary_character_count(short_summary), Summarizer.SUMMARY_MAX_CHARS)

    def test_still_overlong_after_all_retries_reports_last_candidate_length(self):
        long_summary = "网络成瘾研究主题回顾" * 15
        summarizer = self._summarizer()

        with patch.object(
            Summarizer,
            "_deepseek_completion",
            side_effect=[completion(long_summary)] * 7,
        ) as call:
            with self.assertRaisesRegex(RuntimeError, "last candidate: 150 characters"):
                summarizer._call_deepseek("摘要指出国内青少年互联网研究主要聚焦于网络成瘾。")

        self.assertEqual(call.call_count, 7)


if __name__ == "__main__":
    unittest.main()
