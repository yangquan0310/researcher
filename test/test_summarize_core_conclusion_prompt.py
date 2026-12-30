import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.summarize.summarizer import Summarizer


class SummarizeCoreConclusionPromptTests(unittest.TestCase):
    def test_detects_causal_wording_for_observational_survey_evidence(self):
        abstract = "Participants completed a survey examining social support and anxiety symptoms."

        self.assertTrue(
            Summarizer._has_unsupported_causal_language(
                abstract,
                ["社会支持可有效降低焦虑症状。", "心理资本能够改善心理健康。"],
            )
        )
        self.assertFalse(
            Summarizer._has_unsupported_causal_language(
                abstract,
                ["社会支持与较低焦虑相关。", "社会支持可以正向预测幸福感。"],
            )
        )
        self.assertFalse(
            Summarizer._has_unsupported_causal_language(
                "Participants completed a randomized experiment testing an intervention.",
                ["该干预降低了焦虑症状。"],
            )
        )

    def test_review_citing_a_national_survey_does_not_trigger_observational_gate(self):
        abstract = (
            "This article introduces key concepts of work-related stress. According to the Japanese "
            "National Survey of Health, the most frequent stressors are work-related problems. "
            "Job stress has been linked to adverse health outcomes. Stressful working conditions "
            "can also impact employee well-being indirectly by contributing to negative health behaviors."
        )
        self.assertFalse(
            Summarizer._has_unsupported_causal_language(
                abstract,
                ["综述工作压力与健康结局的关联，并讨论其对员工福祉和健康行为的潜在影响。"],
            )
        )

    def test_review_describing_prevalent_cross_sectional_literature_is_not_observational(self):
        abstract = (
            "Drawing conclusions is difficult because cross-sectional studies dominate the literature, "
            "making causation difficult to establish. In this review, we present our theoretical model "
            "and propose a bidirectional relationship between loneliness and social Internet use. "
            "Using the Internet to enhance relationships may reduce loneliness."
        )

        self.assertFalse(
            Summarizer._has_unsupported_causal_language(
                abstract,
                ["该理论模型提出，将互联网用于增进关系可能减少孤独感。"],
            )
        )

    def test_review_with_proposed_effect_does_not_trigger_observational_repair(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        abstract = (
            "Drawing conclusions is difficult because cross-sectional studies dominate the literature, "
            "making causation difficult to establish. In this review, we present our theoretical model "
            "and propose a bidirectional relationship between loneliness and social Internet use. "
            "Using the Internet to enhance relationships may reduce loneliness."
        )
        response = {"choices": [{"message": {"content": json.dumps({
            "one_sentence_summary": "该理论模型提出，将互联网用于增进关系可能减少孤独感。",
            "key_points": ["作者提出孤独感与社交互联网使用存在双向动态关系。"],
        }, ensure_ascii=False)}}]}

        with patch.object(Summarizer, "_deepseek_completion", return_value=response) as complete:
            result = summarizer._call_deepseek(abstract)

        self.assertEqual(complete.call_count, 1)
        self.assertIn("可能减少孤独感", result["one_sentence_summary"])

    def test_explicit_survey_design_still_triggers_observational_gate(self):
        for abstract in (
            "This cross-sectional survey examined stress and anxiety in 500 employees.",
            "We conducted a questionnaire study of 500 employees examining stress and anxiety.",
            "This survey-based study examined stress and anxiety among employees.",
        ):
            with self.subTest(abstract=abstract):
                self.assertTrue(
                    Summarizer._has_unsupported_causal_language(
                        abstract, ["工作压力降低员工焦虑。"]
                    )
                )

    def test_review_abstract_with_association_and_impact_language_needs_no_repair(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        abstract = (
            "This article introduces key concepts of work-related stress relevant to psychosomatic "
            "medicine. According to the Japanese National Survey of Health, the most frequent stressors "
            "are work-related problems, followed by health-related and financial problems. Job stress "
            "has been linked to cardiovascular disease, insomnia, depression, and anxiety. Stressful "
            "working conditions can also impact employee well-being indirectly by contributing to "
            "negative health behaviors or limiting positive lifestyle changes."
        )
        response = {"choices": [{"message": {"content": json.dumps({
            "one_sentence_summary": "综述工作压力与身心健康结局的关联，并讨论其对员工福祉和健康行为的潜在影响。",
            "key_points": ["工作压力与心血管疾病、失眠、抑郁及焦虑等不良健康结果相关。"],
        }, ensure_ascii=False)}}]}

        with patch.object(Summarizer, "_deepseek_completion", return_value=response) as complete:
            result = summarizer._call_deepseek(abstract)

        self.assertEqual(complete.call_count, 1)
        self.assertIn("潜在影响", result["one_sentence_summary"])

    def test_repairs_causal_language_in_observational_summary(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        abstract = "Participants completed a cross-sectional survey of psychological capital and anxiety."
        causal = {"choices": [{"message": {"content": json.dumps({
            "one_sentence_summary": "心理资本可有效降低焦虑。",
            "key_points": ["调查结果显示心理资本减少焦虑症状。"],
        }, ensure_ascii=False)}}]}
        corrected = {"choices": [{"message": {"content": json.dumps({
            "one_sentence_summary": "心理资本与较低焦虑相关。",
            "key_points": ["心理资本在统计模型中呈现与焦虑相关的间接路径。"],
        }, ensure_ascii=False)}}]}

        with patch.object(Summarizer, "_deepseek_completion", side_effect=[causal, corrected]) as complete:
            result = summarizer._call_deepseek(abstract)

        self.assertEqual(complete.call_count, 2)
        self.assertEqual(result["one_sentence_summary"], "心理资本与较低焦虑相关。")
        repair_payload = complete.call_args_list[1].args[3]
        repair_prompt = "\n".join(message["content"] for message in repair_payload["messages"])
        self.assertIn("因果措辞改为关联或预测表述", repair_prompt)
        repair_system = repair_payload["messages"][0]["content"]
        self.assertIn("只修正用户指出的具体问题", repair_system)
        self.assertNotIn("不得改变结论、范围或事实", repair_system)

    def test_normalizes_mediation_percentage_without_causal_retry(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        abstract = (
            "This cross-sectional study tested whether smartphone addiction mediates the association "
            "between sleep quality and depressive symptoms."
        )
        response = {"choices": [{"message": {"content": json.dumps({
            "one_sentence_summary": "智能手机成瘾与睡眠质量对抑郁症状具有间接影响。",
            "key_points": [
                "未调整模型中，智能手机成瘾解释了睡眠质量对抑郁症状间接影响的约三分之一。",
                "摘要指出需通过纵向研究进一步探究该关系，以开发有效的预防和治疗方案。",
            ],
        }, ensure_ascii=False)}}]}

        with patch.object(Summarizer, "_deepseek_completion", return_value=response) as complete:
            result = summarizer._call_deepseek(abstract)

        self.assertEqual(complete.call_count, 1)
        self.assertEqual(
            result["one_sentence_summary"],
            "智能手机成瘾与睡眠质量对抑郁症状存在模型间接关联。",
        )
        self.assertEqual(
            result["key_points"][0],
            "未调整模型中，智能手机成瘾解释了睡眠质量对抑郁症状间接关联的约三分之一。",
        )
        self.assertEqual(
            result["key_points"][1],
            "摘要指出需通过纵向研究进一步探究该关系，以开发有效的预防和治疗方案。",
        )

    def test_observational_mediation_normalizer_does_not_allow_causal_sentence(self):
        evidence = "This cross-sectional study tested mediation between sleep quality and depression."
        summary, points = Summarizer._normalize_observational_mediation_effects(
            evidence,
            "睡眠质量间接影响抑郁症状。",
            ["睡眠质量间接影响抑郁症状。"],
        )

        self.assertEqual(summary, "睡眠质量间接影响抑郁症状。")
        self.assertTrue(Summarizer._has_unsupported_causal_language(evidence, [summary, *points]))

    def test_observational_gate_ignores_prevention_noun_but_not_causal_verb(self):
        evidence = "Participants completed a cross-sectional survey about health."

        self.assertFalse(
            Summarizer._has_unsupported_causal_language(
                evidence,
                ["未来研究可开发有效的预防和治疗方案。"],
            )
        )
        self.assertTrue(
            Summarizer._has_unsupported_causal_language(
                evidence,
                ["该方案预防了抑郁症状。"],
            )
        )

    def test_rejects_observational_causal_claim_after_repair_retries(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        abstract = "Participants completed a cross-sectional survey of psychological capital and anxiety."
        response = {"choices": [{"message": {"content": json.dumps({
            "one_sentence_summary": "心理资本可有效降低焦虑。",
            "key_points": ["心理资本会减少焦虑症状。"],
        }, ensure_ascii=False)}}]}

        with patch.object(Summarizer, "_deepseek_completion", side_effect=[response] * 4) as complete:
            with self.assertRaisesRegex(RuntimeError, "after two regular and one final evidence-grounded repair"):
                summarizer._call_deepseek(abstract)

        self.assertEqual(complete.call_count, 4)

    def test_final_repair_overrides_causal_claims_in_survey_abstract(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        abstract = (
            "Participants completed a cross-sectional survey. Both psychological capital and social support "
            "effectively reduce anxiety symptoms."
        )
        causal = {"choices": [{"message": {"content": json.dumps({
            "one_sentence_summary": "心理资本与社会支持可有效降低焦虑。",
            "key_points": ["社会支持减少焦虑症状。"],
        }, ensure_ascii=False)}}]}
        corrected = {"choices": [{"message": {"content": json.dumps({
            "one_sentence_summary": "心理资本与社会支持均与较低焦虑相关。",
            "key_points": ["调查中的统计模型报告了心理资本与社会支持的间接路径。"],
        }, ensure_ascii=False)}}]}

        with patch.object(
            Summarizer, "_deepseek_completion", side_effect=[causal, causal, causal, corrected]
        ) as complete:
            result = summarizer._call_deepseek(abstract)

        self.assertEqual(complete.call_count, 4)
        self.assertEqual(result["one_sentence_summary"], "心理资本与社会支持均与较低焦虑相关。")
        final_payload = complete.call_args_list[3].args[3]
        final_prompt = "\n".join(message["content"] for message in final_payload["messages"])
        self.assertIn("即使原摘要作者使用降低、减少、改善或影响等因果措辞", final_prompt)

    def test_prompt_preserves_mediation_path_structure_and_study_design_limits(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps({
            "choices": [{"message": {"content": json.dumps({
                "one_sentence_summary": "心理资本独立中介，并与社会支持构成链式中介。",
                "key_points": ["社会支持单独中介未获支持。"],
            }, ensure_ascii=False)}}]
        }, ensure_ascii=False).encode("utf-8")
        abstract = (
            "In this cross-sectional study, psychological capital served as an independent mediator "
            "and also in a chain mediation with social support. The independent indirect effect of "
            "social support was not significant."
        )

        with patch("researcher.summarize.summarizer.urllib.request.urlopen", return_value=response) as call:
            summarizer._call_deepseek(abstract)

        payload = json.loads(call.call_args.args[0].data.decode("utf-8"))
        system_prompt = payload["messages"][0]["content"]
        self.assertIn("不得把链式中介中的变量写成独立中介", system_prompt)
        self.assertIn("若明确为横断面研究，只能表述关联或预测，不得写成因果效应", system_prompt)
        self.assertIn("问卷调查或观察性证据默认只表述关联或预测", system_prompt)

    def test_prompt_prioritizes_findings_over_topic_or_design(self):
        with tempfile.TemporaryDirectory() as wiki_root:
            summarizer = Summarizer({"wiki_root": wiki_root, "deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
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

            with patch("researcher.summarize.summarizer.urllib.request.urlopen", return_value=response) as call:
                result = summarizer._call_deepseek(
                    "We compared four methods. Results suggest that technology lowers barriers and reshapes spiritual engagement. In the social evaluation literature, assertiveness is a facet of agency."
                )

        self.assertIn("降低诵读门槛", result["one_sentence_summary"])
        request = call.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        system_prompt = payload["messages"][0]["content"]
        self.assertIn("最重要的结论或发现", system_prompt)
        self.assertIn("不能只复述研究主题、目的或比较设计", system_prompt)
        self.assertIn("硬上限 80 字", system_prompt)
        self.assertIn("摘要未提供结果时，不得推断或补造", system_prompt)
        self.assertIn("不得概括为‘20种量表’", system_prompt)
        self.assertIn("assertiveness 应译为“主张性”", system_prompt)
        self.assertIn("不得译为“自信”", system_prompt)

    def test_overlong_one_sentence_summary_is_compressed_without_truncation(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        long_summary = "本研究的结果显示多个风险因素与学习倦怠之间存在显著关联，且相关心理变量可能发挥中介作用。" * 2
        expected = "累积生态风险可经消极自我图式和网络成瘾关联高职生学习倦怠。"
        responses = [
            {"choices": [{"message": {"content": json.dumps({
                "one_sentence_summary": long_summary,
                "key_points": ["研究发现风险与学习倦怠相关。"],
            }, ensure_ascii=False)}}]},
            {"choices": [{"message": {"content": json.dumps({
                "one_sentence_summary": expected,
                "key_points": ["研究发现风险与学习倦怠相关。"],
            }, ensure_ascii=False)}}]},
        ]

        with patch.object(Summarizer, "_deepseek_completion", side_effect=responses) as complete:
            result = summarizer._call_deepseek("已核验摘要")

        self.assertEqual(complete.call_count, 2)
        self.assertEqual(result["one_sentence_summary"], expected)
        self.assertLessEqual(Summarizer._summary_character_count(result["one_sentence_summary"]), 80)
        repair_request = complete.call_args_list[1].args[3]
        repair_prompt = "\n".join(message["content"] for message in repair_request["messages"])
        self.assertIn("目标不超过 60 个非空白字符", repair_prompt)
        self.assertIn("不得超过 80 个", repair_prompt)
        self.assertNotEqual(result["one_sentence_summary"], long_summary[:80])

    def test_overlong_summary_recovers_after_two_unsuccessful_compression_retries(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        long_summary = "本研究调查发现风险因素与心理健康结果之间存在广泛且复杂的关联。" * 3
        long_response = {"choices": [{"message": {"content": json.dumps({
            "one_sentence_summary": long_summary,
            "key_points": ["研究发现变量之间存在关联。"],
        }, ensure_ascii=False)}}]}
        expected = "累积生态风险通过消极自我图式与网络成瘾增加高职生学习倦怠风险。"
        valid_response = {"choices": [{"message": {"content": json.dumps({
            "one_sentence_summary": expected,
            "key_points": ["研究发现变量之间存在关联。"],
        }, ensure_ascii=False)}}]}

        with patch.object(
            Summarizer,
            "_deepseek_completion",
            side_effect=[long_response, long_response, long_response, valid_response],
        ) as complete:
            result = summarizer._call_deepseek("已核验摘要")

        self.assertEqual(complete.call_count, 4)
        self.assertEqual(result["one_sentence_summary"], expected)

    def test_overlong_summary_is_rejected_after_all_compression_retries(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})
        long_summary = "本研究调查发现风险因素与心理健康结果之间存在广泛且复杂的关联。" * 3
        response = {"choices": [{"message": {"content": json.dumps({
            "one_sentence_summary": long_summary,
            "key_points": ["研究发现变量之间存在关联。"],
        }, ensure_ascii=False)}}]}

        with patch.object(
            Summarizer,
            "_deepseek_completion",
            side_effect=[response] * 7,
        ) as complete:
            with self.assertRaisesRegex(RuntimeError, "after 3 regular and 3 final compression retries"):
                summarizer._call_deepseek("已核验摘要")

        self.assertEqual(complete.call_count, 7)


if __name__ == "__main__":
    unittest.main()
