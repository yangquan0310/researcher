import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from scripts.summarize.summarizer import Summarizer


class SummarizeCoreConclusionPromptTests(unittest.TestCase):
    def test_prompt_prioritizes_findings_over_topic_or_design(self):
        with tempfile.TemporaryDirectory() as wiki_root:
            summarizer = Summarizer({"wiki_root": wiki_root, "deepseek": {"api_key": "test-key"}})
            response = MagicMock()
            response.__enter__.return_value = response
            response.read.return_value = json.dumps({
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "one_sentence_summary": "辅助技术可能降低诵读门槛并改变灵性体验。",
                            "key_points": ["摘要指出技术辅助可能影响用户体验与灵性参与。"],
                        }, ensure_ascii=False)
                    }
                }]
            }, ensure_ascii=False).encode("utf-8")

            with patch("scripts.summarize.summarizer.urllib.request.urlopen", return_value=response) as call:
                result = summarizer._call_deepseek(
                    "We compared four methods. Results suggest that technology lowers barriers and reshapes spiritual engagement. In the social evaluation literature, assertiveness is a facet of agency."
                )

        self.assertIn("降低诵读门槛", result["one_sentence_summary"])
        request = call.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        system_prompt = payload["messages"][0]["content"]
        self.assertIn("最重要的结论或发现", system_prompt)
        self.assertIn("不能只复述研究主题、目的或比较设计", system_prompt)
        self.assertIn("摘要未提供结果时，不得推断或补造", system_prompt)
        self.assertIn("assertiveness 应译为“主张性”", system_prompt)
        self.assertIn("不得译为“自信”", system_prompt)


if __name__ == "__main__":
    unittest.main()
