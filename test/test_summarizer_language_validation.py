import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.summarize.summarizer import Summarizer


class SummarizerLanguageValidationTests(unittest.TestCase):
    def test_allows_package_identifier_with_chinese_package_classifier(self):
        text = "本书介绍如何在整洁数据框架中使用 tidytext 包开展文本分析。"
        self.assertFalse(Summarizer._has_untranslated_english_prose([text]))

    def test_does_not_allow_ordinary_english_prose(self):
        text = "本书介绍如何在 tidy data framework 中开展 text analysis。"
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_ignores_domain_name_but_still_checks_surrounding_prose(self):
        self.assertFalse(Summarizer._has_untranslated_english_prose(["项目主页见 https://example.org/research。"]))
        self.assertFalse(Summarizer._has_untranslated_english_prose(["项目主页见 example.org/research。"]))
        self.assertTrue(Summarizer._has_untranslated_english_prose(["The project is described at https://example.org/research."]))

    def test_package_name_without_chinese_classifier_is_not_exempt(self):
        text = "tidytext provides tools for text analysis."
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_unicode_latin_names_are_not_split_into_english_suffixes(self):
        for name in ("Eskişehir", "İstanbul", "Göteborg", "Örebro"):
            with self.subTest(name=name):
                self.assertFalse(Summarizer._has_untranslated_english_prose([f"研究在{name}地区开展。"]))

    def test_english_prose_after_unicode_latin_names_is_still_rejected(self):
        text = "Eskişehir students completed the survey."
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_software_names_are_allowed_in_chinese_prose_without_classifier(self):
        text = "作者提供了 lavaan（R）和 Mplus 的注释代码。"
        self.assertFalse(Summarizer._has_untranslated_english_prose([text]))

    def test_software_name_exemption_does_not_allow_english_prose(self):
        text = "The authors provide annotated lavaan and Mplus code."
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_rstan_package_name_followed_by_chinese_verb_is_allowed(self):
        text = "R软件包rstan链接R与Stan，使Stan可借助R的计算环境运行。"
        self.assertFalse(Summarizer._has_untranslated_english_prose([text]))

    def test_method_identifier_with_chinese_algorithm_classifier_is_allowed(self):
        text = "网络分析方法主要以结合EBIC的glasso算法估计症状间的偏相关网络。"
        self.assertFalse(Summarizer._has_untranslated_english_prose([text]))

    def test_go_no_go_method_labels_in_chinese_prose_are_allowed(self):
        text = "实验3采用go/no-go范式；600 ms间隔下no-go突现线索被抑制，go颜色奇异项线索的捕获效应随时间减弱。"
        self.assertFalse(Summarizer._has_untranslated_english_prose([text]))

    def test_go_no_go_english_prose_is_still_rejected(self):
        text = "The no-go cue was suppressed while the go cue captured attention."
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_oddball_method_label_next_to_chinese_classifier_is_allowed(self):
        text = "被试执行三刺激oddball任务时记录事件相关电位。"
        self.assertFalse(Summarizer._has_untranslated_english_prose([text]))

    def test_oddball_english_prose_is_still_rejected(self):
        text = "The oddball task was used to study self-relevance."
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_allows_eeg_band_names_only_in_chinese_band_context(self):
        self.assertFalse(Summarizer._has_untranslated_english_prose(["beta波段与alpha功率均有变化。theta节律及delta振荡也被分析。"]))
        self.assertFalse(Summarizer._has_untranslated_english_prose(["不同脑电频段中，delta/theta/alpha/beta功率呈现差异。"]))
        self.assertFalse(Summarizer._has_untranslated_english_prose(["脑电指标显示，delta、theta、alpha、beta；功率变化与结果有关。中文解释完成。"]))
        self.assertTrue(Summarizer._has_untranslated_english_prose(["脑电频段分析包括 beta。 Beta oscillations were compared."]))
        self.assertTrue(Summarizer._has_untranslated_english_prose(["Beta oscillations and alpha power were analyzed."]))

    def test_radiotracer_name_in_chinese_prose_is_allowed(self):
        text = "受试者接受[18F]fallypride PET扫描以评估多巴胺受体可用性。"
        self.assertFalse(Summarizer._has_untranslated_english_prose([text]))

    def test_english_prose_with_radiotracer_name_is_still_rejected(self):
        text = "The [18F]fallypride PET scan was used to examine receptor availability."
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_pre_potent_inhibition_is_allowed_as_a_term_in_chinese_prose(self):
        text = "结果显示，pre-potent inhibition准确率提高。"
        self.assertFalse(Summarizer._has_untranslated_english_prose([text]))

    def test_pre_potent_inhibition_in_english_prose_is_still_rejected(self):
        text = "Pre-potent inhibition accuracy improved after stimulation."
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_chinese_mixed_rendering_of_pre_potent_inhibition_is_allowed(self):
        text = "结果显示，前potent抑制准确率提高。"
        self.assertFalse(Summarizer._has_untranslated_english_prose([text]))

    def test_english_prose_after_chinese_mixed_term_is_still_rejected(self):
        text = "前potent抑制 accuracy improved after stimulation。"
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_potent_outside_the_exact_term_is_still_rejected(self):
        text = "这种 potent effect 在实验中得到观察。"
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_english_prose_around_pre_potent_inhibition_is_still_rejected(self):
        text = "结果显示，pre-potent inhibition accuracy improved。"
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_bilingual_neoliberalism_terms_are_allowed_in_chinese_prose(self):
        text = "文章区分 new liberalism 与 neoliberalism，两者中文均称新自由主义。"
        self.assertFalse(Summarizer._has_untranslated_english_prose([text]))

    def test_bilingual_neoliberalism_terms_adjacent_to_chinese_are_allowed(self):
        text = "混淆new liberalism与neoliberalism两种新自由主义概念。"
        self.assertFalse(Summarizer._has_untranslated_english_prose([text]))

    def test_scd_plus_term_in_chinese_prose_is_allowed(self):
        self.assertFalse(Summarizer._has_untranslated_english_prose(["SCD plus 特征可提高临床研究中阿尔茨海默病病理的可能性。"]))
        self.assertFalse(Summarizer._has_untranslated_english_prose(["SCD-plus 特征在研究中用于提高可比性。"]))

    def test_scd_plus_exemption_does_not_allow_english_prose(self):
        self.assertTrue(Summarizer._has_untranslated_english_prose(["SCD plus predicts preclinical Alzheimer's disease."]))

    def test_english_prose_about_bilingual_neoliberalism_terms_is_still_rejected(self):
        text = "New liberalism and neoliberalism describe different traditions."
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_bootstrapping_is_translated_without_exempting_other_english(self):
        self.assertTrue(Summarizer._has_untranslated_english_prose(["方法使用 bootstrapping 估计区间。"]))
        content = json.dumps({
            "one_sentence_summary": "研究建议通过 bootstrapping 评估效应量区间。",
            "key_points": [
                "研究比较两种效应量区间估计方法。",
                "bootstrapping 方法给出了可用的区间估计。",
                "研究讨论了不同样本条件下的估计表现。",
            ],
        }, ensure_ascii=False)
        response = {"choices": [{"message": {"content": content}}]}
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})

        with patch.object(Summarizer, "_deepseek_completion", return_value=response) as completion:
            result = summarizer._call_deepseek("English source abstract")

        self.assertEqual(completion.call_count, 1)
        self.assertIn("自助法", result["one_sentence_summary"])
        self.assertIn("自助法", result["key_points"][1])
        self.assertNotIn("bootstrapping", json.dumps(result, ensure_ascii=False).lower())

    def test_logistic_regression_is_translated_without_exempting_english_prose(self):
        self.assertTrue(Summarizer._has_untranslated_english_prose(["采用 logistic 回归分析预测因素。"]))
        content = json.dumps({
            "one_sentence_summary": "研究采用 logistic 回归分析，发现每日使用时长与成瘾风险相关。",
            "key_points": [
                "研究使用问卷评估医学生的手机使用与心理状态。",
                "单因素 logistic regression 显示睡眠质量与成瘾风险相关。",
                "多因素模型中时长和抑郁仍与成瘾独立相关。",
            ],
        }, ensure_ascii=False)
        response = {"choices": [{"message": {"content": content}}]}
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})

        with patch.object(Summarizer, "_deepseek_completion", return_value=response) as completion:
            result = summarizer._call_deepseek("English source abstract")

        serialized = json.dumps(result, ensure_ascii=False).lower()
        self.assertEqual(completion.call_count, 1)
        self.assertIn("逻辑回归", serialized)
        self.assertNotIn("logistic", serialized)
        self.assertTrue(Summarizer._has_untranslated_english_prose([
            "本研究采用 logistic regression identifies associated factors。"
        ]))

    def test_chinese_summary_with_package_name_does_not_trigger_retry(self):
        content = json.dumps({
            "one_sentence_summary": "本书介绍如何在整洁数据框架中使用 tidytext 包开展文本分析。",
            "key_points": [
                "本书介绍整洁数据格式。",
                "本书示范使用 tidytext 包进行文本分析。",
                "本书还介绍其他整洁工具。",
            ],
        }, ensure_ascii=False)
        response = {"choices": [{"message": {"content": content}}]}
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})

        with patch.object(Summarizer, "_deepseek_completion", return_value=response) as completion:
            result = summarizer._call_deepseek("English source abstract")

        self.assertEqual(completion.call_count, 1)
        self.assertEqual(completion.call_args.args[3]["model"], "deepseek-flash")
        self.assertIn("tidytext 包", result["one_sentence_summary"])

    def test_chinese_summary_with_software_names_does_not_trigger_retry(self):
        content = json.dumps({
            "one_sentence_summary": "论文介绍三种RI-CLPM扩展及其检验假设。",
            "key_points": [
                "研究区分组内动态与稳定组间差异。",
                "作者提供了 lavaan 和 Mplus 的注释代码。",
                "模型选项由具体研究问题和假设决定。",
            ],
        }, ensure_ascii=False)
        response = {"choices": [{"message": {"content": content}}]}
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})

        with patch.object(Summarizer, "_deepseek_completion", return_value=response) as completion:
            result = summarizer._call_deepseek("English source abstract")

        self.assertEqual(completion.call_count, 1)
        self.assertIn("lavaan 和 Mplus", result["key_points"][1])

    def test_chinese_summary_with_go_no_go_labels_does_not_trigger_retry(self):
        content = json.dumps({
            "one_sentence_summary": "结果支持注意转移解释，且不匹配突现线索比颜色奇异项线索更难抑制。",
            "key_points": [
                "实验采用三个前线索范式考察控制定势和线索类型。",
                "实验3采用go/no-go范式；no-go突现线索在较长间隔下受到抑制。",
                "go颜色奇异项线索的捕获效应随线索与目标间隔增加而减弱。",
            ],
        }, ensure_ascii=False)
        response = {"choices": [{"message": {"content": content}}]}
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})

        with patch.object(Summarizer, "_deepseek_completion", return_value=response) as completion:
            result = summarizer._call_deepseek("source abstract")

        self.assertEqual(completion.call_count, 1)
        self.assertIn("go/no-go范式", result["key_points"][1])

    def test_chinese_summary_with_radiotracer_name_does_not_trigger_retry(self):
        content = json.dumps({
            "one_sentence_summary": "研究未发现FTO基因影响多巴胺D2样受体可用性。",
            "key_points": [
                "研究考察肥胖易感基因与食物渴求的关系。",
                "研究使用[18F]fallypride PET评估多巴胺D2样受体可用性。",
                "结果未支持FTO基因影响该受体指标。",
            ],
        }, ensure_ascii=False)
        response = {"choices": [{"message": {"content": content}}]}
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})

        with patch.object(Summarizer, "_deepseek_completion", return_value=response) as completion:
            result = summarizer._call_deepseek("source abstract")

        self.assertEqual(completion.call_count, 1)
        self.assertIn("[18F]fallypride PET", result["key_points"][1])

    def test_chinese_summary_with_pre_potent_inhibition_does_not_trigger_retry(self):
        content = json.dumps({
            "one_sentence_summary": "研究发现，左侧背外侧前额叶刺激改善了抑制控制和情绪调节。",
            "key_points": [
                "研究纳入20名重度抑郁障碍女性。",
                "准确率和反应速度等指标有所改善，前potent抑制的准确率也提高。",
                "刺激对悲伤与中性面孔条件下的干扰控制产生不同影响。",
            ],
        }, ensure_ascii=False)
        response = {"choices": [{"message": {"content": content}}]}
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})

        with patch.object(Summarizer, "_deepseek_completion", return_value=response) as completion:
            result = summarizer._call_deepseek("English source abstract")

        self.assertEqual(completion.call_count, 1)
        self.assertIn("前potent抑制", result["key_points"][1])

    def test_model_must_come_from_config(self):
        summarizer = Summarizer({"deepseek": {"api_key": "test-key"}})

        with self.assertRaisesRegex(RuntimeError, "config.json 的 summarize.model"):
            summarizer._call_deepseek("已核验摘要")

    def test_allows_lala_as_5httlpr_genotype_in_chinese_prose(self):
        text = "结果显示，5-HTTLPR 基因型中的 lala 纯合组更易受框架效应影响。"
        self.assertFalse(Summarizer._has_untranslated_english_prose([text]))

    def test_lala_genotype_label_exemption_does_not_allow_english_prose(self):
        text = "5-HTTLPR 基因型中的 lala homozygotes showed stronger framing effects。"
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_lala_without_genotype_context_is_not_exempt(self):
        text = "研究将 lala 作为实验标签，并分析后续结果。"
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_lala_is_not_exempt_for_other_genotype_without_5httlpr(self):
        text = "研究比较了 lala 纯合型并分析后续结果。"
        self.assertTrue(Summarizer._has_untranslated_english_prose([text]))

    def test_chinese_summary_with_5httlpr_genotype_does_not_trigger_retry(self):
        content = json.dumps({
            "one_sentence_summary": "研究发现，5-HTTLPR 的 ss 组比 lala 纯合组更易受框架效应影响。",
            "key_points": [
                "研究比较短等位基因和长等位基因纯合者。",
                "lala 组表现出不同的杏仁核反应。",
                "结果涉及收益与损失框架下的选择。",
            ],
        }, ensure_ascii=False)
        response = {"choices": [{"message": {"content": content}}]}
        summarizer = Summarizer({"deepseek": {"api_key": "test-key", "model": "deepseek-flash"}})

        with patch.object(Summarizer, "_deepseek_completion", return_value=response) as completion:
            result = summarizer._call_deepseek("English source abstract")

        self.assertEqual(completion.call_count, 1)
        self.assertIn("lala", json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
