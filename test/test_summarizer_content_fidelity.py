import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.summarize.summarizer import Summarizer


def completion(summary: str, points: list[str]) -> dict:
    content = json.dumps(
        {"one_sentence_summary": summary, "key_points": points},
        ensure_ascii=False,
    )
    return {"choices": [{"message": {"content": content}}]}


class SummaryContentFidelityTests(unittest.TestCase):
    def test_rejects_time_quantity_changed_from_thirty_minutes_to_four_hours(self):
        evidence = "Participants avoided phone use for 30 minutes before bedtime during a 4-week intervention."
        generated = ["研究要求参与者睡前四小时停止使用手机，并持续四周。"]

        self.assertTrue(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_time_quantities_supported_by_evidence(self):
        evidence = "Participants avoided phone use for 30 minutes before bedtime during a 4-week intervention."
        generated = ["研究要求参与者睡前30分钟停止使用手机，干预持续四周。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_half_hour_paraphrase_of_thirty_minutes(self):
        evidence = "Participants avoided phone use for half an hour before bedtime."
        generated = ["研究要求参与者睡前30分钟停止使用手机。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_a_second_or_two_paraphrased_as_one_or_two_seconds(self):
        evidence = "The percept remains visible for a second or two."
        generated = ["该表象可持续一两秒。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_supported_calendar_year_range(self):
        evidence = "Studies published between 1993 and 1996 were reviewed."
        generated = ["研究回顾了1995年发表的研究。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_years_from_parenthetical_author_citation(self):
        evidence = "Gray (1976, 1982) described the BIS theory, which evolved over the past 30 years."
        generated = ["Gray于1976年和1982年提出BIS理论，该理论过去30年持续演变。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_parenthetical_author_citation_does_not_allow_unlisted_year(self):
        evidence = "Gray (1976, 1982) described the BIS theory."
        generated = ["Gray于1984年提出BIS理论。"]

        self.assertTrue(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_still_rejects_calendar_year_outside_supported_range(self):
        evidence = "Studies published between 1993 and 1996 were reviewed."
        generated = ["研究回顾了1998年发表的研究。"]

        self.assertTrue(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_year_in_event_date_context(self):
        evidence = "Right before the 2008 U.S. presidential election, participants browsed political articles."
        generated = ["研究在2008年美国总统大选前测量参与者接触政治文章的情况。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_english_calendar_month_year_as_chinese_year_month(self):
        evidence = "In April 2022, nursing undergraduates participated in a survey."
        generated = ["2022年4月，护理本科生参与了一项调查。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_calendar_month_does_not_mask_unsupported_duration(self):
        evidence = "In April 2022, nursing undergraduates participated in a survey."
        generated = ["2022年4月开始，参与者接受了4个月随访。"]

        self.assertTrue(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_calendar_month_alongside_supported_duration(self):
        evidence = "In April 2022, participants were followed for 4 months."
        generated = ["参与者于2022年4月开始，并接受了4个月随访。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_alternative_calendar_years_in_english_evidence(self):
        evidence = "Participants attended one of 9 courses offered in 1985 or 1986."
        generated = ["参与者参加了1985年或1986年开设的课程。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_alternative_calendar_years_with_shared_chinese_marker(self):
        evidence = "课程分别于1985或1986年开设。"
        generated = ["研究样本来自1985年或1986年的课程。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_still_rejects_year_outside_alternatives(self):
        evidence = "Participants attended one of 9 courses offered in 1985 or 1986."
        generated = ["参与者来自1987年的课程。"]

        self.assertTrue(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_does_not_treat_chinese_fraction_as_minutes(self):
        evidence = "One-third of the subjects were full-time students."
        generated = ["被试中三分之一为全日制学生。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_does_not_treat_hrsd_score_ranges_as_minutes(self):
        evidence = (
            "Depression severity was classified by HRSD scores: mild-moderate (14-19), "
            "severe (20-23), and very severe (24 or higher)."
        )
        generated = ["HRSD评分区间分别为14–19分、20–23分和24分以上。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_still_checks_minutes_near_scale_score_context(self):
        evidence = "Participants completed the HRSD scale."
        generated = ["HRSD评分后，参与者等待30分。"]

        self.assertTrue(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_chinese_prior_year_as_equivalent_to_year_prior(self):
        evidence = "Most others were employed full-time during the year prior to the course."
        generated = ["其余多数在课程前一年从事全职工作。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_shared_unit_for_coordinated_english_durations(self):
        evidence = "Functional connectivity differed after 9 and 36 h of training."
        generated = ["训练9小时和36小时后，功能连接存在差异。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_abbreviated_calendar_year_ranges_from_source(self):
        evidence = (
            "Kraut et al. (1998) reported effects among new Internet users in 1995–96. "
            "A 3-year follow-up was conducted, followed by a longitudinal survey in 1998–99."
        )
        generated = ["1995年至1996年间出现相关影响；三年后追踪，并于1998至1999年开展调查。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_abbreviated_calendar_year_range_does_not_allow_unrelated_years(self):
        evidence = "The follow-up covered 1995–96."
        generated = ["随访覆盖1995至1996年，并在1999年结束。"]

        self.assertTrue(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_does_not_treat_sample_size_as_calendar_year(self):
        evidence = "Across multiple studies (total N = 1,668), we examined persuasion."
        generated = ["多项研究（总样本量1668）检验了说服效果。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_accepts_decade_as_equivalent_to_ten_years(self):
        evidence = "Research interest over the past decade has shifted toward social support."
        generated = ["过去十年的研究兴趣已转向社会支持。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_does_not_treat_school_grade_as_year_duration(self):
        evidence = "Children in second grade and sixth grade completed the task."
        generated = ["二年级和六年级学生完成了任务。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_does_not_treat_age_phrase_as_one_year_duration(self):
        evidence = "As people get older, they experience fewer negative emotions."
        generated = ["老年人体验到的消极情绪较少，这一年龄差异与情绪调节有关。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_still_treats_one_year_as_a_duration(self):
        evidence = "Participants were followed one year after the intervention."
        generated = ["参与者在干预一年后接受了随访。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_does_not_treat_confidence_interval_before_fenbie_as_duration(self):
        evidence = (
            "Based on the 95% confident interval, values less than 0.5, between 0.5 and 0.75, "
            "between 0.75 and 0.9, and greater than 0.90 indicate different reliability levels."
        )
        generated = ["小于0.5、0.5至0.75、0.75至0.9、大于0.90分别提示不同信度水平。"]

        self.assertFalse(Summarizer._has_unsupported_time_quantities(evidence, generated))

    def test_repairs_unsupported_duration_using_source_evidence(self):
        evidence = "Participants avoided phone use for 30 minutes before bedtime during a 4-week intervention."
        wrong = completion(
            "研究发现睡前四小时限制手机使用可改善睡眠。",
            ["干预要求睡前30分钟不使用手机。", "研究持续四周。", "样本随机分组。"],
        )
        corrected = completion(
            "研究发现睡前30分钟限制手机使用可改善睡眠。",
            ["干预要求睡前30分钟不使用手机。", "研究持续四周。", "样本随机分组。"],
        )
        summarizer = Summarizer({"summarize": {"api_key": "test-key", "model": "deepseek-flash"}})

        with patch.object(Summarizer, "_deepseek_completion", side_effect=[wrong, corrected]) as call:
            result = summarizer._call_deepseek(evidence)

        self.assertEqual(call.call_count, 2)
        self.assertIn("30分钟", result["one_sentence_summary"])
        repair_prompt = call.call_args.args[3]["messages"][1]["content"]
        self.assertIn(evidence, repair_prompt)

    def test_fails_closed_if_duration_mismatch_survives_repairs(self):
        evidence = "Participants avoided phone use for 30 minutes before bedtime during a 4-week intervention."
        wrong = completion(
            "研究发现睡前四小时限制手机使用可改善睡眠。",
            ["干预要求睡前30分钟不使用手机。", "研究持续四周。", "样本随机分组。"],
        )
        summarizer = Summarizer({"summarize": {"api_key": "test-key", "model": "deepseek-flash"}})

        with patch.object(Summarizer, "_deepseek_completion", return_value=wrong):
            with self.assertRaisesRegex(RuntimeError, "unsupported time quantities"):
                summarizer._call_deepseek(evidence)

    def test_final_language_retry_receives_abstract_context(self):
        evidence = "The study compared how adults recall personally experienced events across age groups."
        english = completion(
            "The study found that older adults recalled more knowledge-based memories.",
            [
                "Older adults relied more on accumulated knowledge.",
                "The result was associated with default-executive coupling.",
                "The study examined autobiographical memory.",
            ],
        )
        chinese = completion(
            "研究发现，老年人回忆个人经历时更依赖知识化信息。",
            [
                "老年人更多依赖积累的知识。",
                "这一结果与默认网络和执行控制网络的耦合有关。",
                "研究考察了自传体记忆。",
            ],
        )
        summarizer = Summarizer({"summarize": {"api_key": "test-key", "model": "deepseek-flash"}})

        with patch.object(Summarizer, "_deepseek_completion", side_effect=[english, english, english, english, chinese]) as call:
            try:
                result = summarizer._call_deepseek(evidence)
            except RuntimeError:
                result = None

        self.assertEqual(call.call_count, 5)
        self.assertIsNotNone(result)
        self.assertIn("老年人", result["one_sentence_summary"])
        self.assertIn(evidence, call.call_args.args[3]["messages"][1]["content"])

    def test_allows_matplotlib_as_a_software_name_in_chinese(self):
        self.assertFalse(
            Summarizer._has_untranslated_english_prose(
                ["它与 NumPy、SciPy、matplotlib、Mayavi 及 Nibabel 等科学计算与可视化库紧密集成。"]
            )
        )

    def test_still_rejects_english_prose_around_a_software_name(self):
        self.assertTrue(
            Summarizer._has_untranslated_english_prose(
                ["The package uses matplotlib for visualization."]
            )
        )


if __name__ == "__main__":
    unittest.main()
