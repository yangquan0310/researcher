import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.summarize.summarizer import Summarizer


class SummarizerTerminologyTests(unittest.TestCase):
    def _response(self, summary, key_points):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps({
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "one_sentence_summary": summary,
                        "key_points": key_points,
                    }, ensure_ascii=False)
                }
            }]
        }, ensure_ascii=False).encode("utf-8")
        return response

    def test_corrects_superego_mistranslated_as_id(self):
        with tempfile.TemporaryDirectory() as wiki_root:
            summarizer = Summarizer({"wiki_root": wiki_root, "deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
            response = self._response(
                "作者讨论自我与本我争夺人格主导。",
                ["制度化延缓影响自我与本我争夺人格主导。"],
            )
            abstract = "The struggle between the ego and superego for dominance of the personality is discussed."

            with patch("researcher.summarize.summarizer.urllib.request.urlopen", return_value=response) as call:
                result = summarizer._call_deepseek(abstract)

        self.assertEqual(result["one_sentence_summary"], "作者讨论自我与超我争夺人格主导。")
        self.assertEqual(result["key_points"], ["制度化延缓影响自我与超我争夺人格主导。"])
        payload = json.loads(call.call_args.args[0].data.decode("utf-8"))
        prompt = payload["messages"][0]["content"]
        self.assertIn("ego and superego", prompt)
        self.assertIn("超我", prompt)
        self.assertIn("判断强度、范围、限定条件和不确定性", prompt)
        self.assertIn("不得写成‘社文背景’", prompt)

    def test_does_not_rewrite_id_when_source_does_not_mention_superego(self):
        with tempfile.TemporaryDirectory() as wiki_root:
            summarizer = Summarizer({"wiki_root": wiki_root, "deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
            response = self._response("本我推动冲动。", ["本我属于人格结构。"])

            with patch("researcher.summarize.summarizer.urllib.request.urlopen", return_value=response):
                result = summarizer._call_deepseek("The id is discussed as part of the personality structure.")

        self.assertEqual(result["one_sentence_summary"], "本我推动冲动。")
        self.assertEqual(result["key_points"], ["本我属于人格结构。"])

    def test_corrects_tonic_as_tension_in_eeg_tonic_phasic_context(self):
        abstract = (
            "EEG power has tonic and phasic changes. A tonic increase in alpha power "
            "and a phasic event-related decrease in alpha power are discussed."
        )
        response = self._response(
            "α功率紧张性升高，并伴随事件相关变化。",
            ["静息时α功率紧张性升高。", "事件相关α功率下降。"],
        )
        summarizer = Summarizer({"summarize": {"api_key": "test-key", "model": "deepseek-flash"}})

        with patch("researcher.summarize.summarizer.urllib.request.urlopen", return_value=response):
            result = summarizer._call_deepseek(abstract)

        self.assertEqual(result["one_sentence_summary"], "α功率持续升高，并伴随事件相关变化。")
        self.assertEqual(result["key_points"], ["静息时α功率持续升高。", "事件相关α功率下降。"])

    def test_does_not_rewrite_tonic_wording_without_eeg_evidence(self):
        abstract = "The tonic increase in muscle tension was measured during the task."
        summary = "肌肉紧张性升高与任务有关。"
        points = ["记录了任务中的肌肉紧张性变化。"]

        corrected = Summarizer._correct_eeg_tonic_phasic_translation(abstract, summary, points)

        self.assertEqual(corrected, (summary, points))


if __name__ == "__main__":
    unittest.main()
