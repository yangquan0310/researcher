import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.environ.get("RESEARCHER_PACKAGE_ROOT", str(Path(__file__).resolve().parents[1] / "src")))

from researcher.summarize.summarizer import Summarizer


class SummarizerPdfAbstractTests(unittest.TestCase):
    ABSTRACT = (
        "This study examines how a self-relevant construct is represented in memory. "
        "The findings show that its effects depend on the currently activated context."
    )

    def test_uses_encoded_elsevier_copyright_as_abstract_boundary(self):
        text = (
            f"Abstract\n{self.ABSTRACT}\n"
            "/C2112004 Elsevier Inc. All rights reserved.\n"
            "The study of the self in social psychology has evolved over time.\n"
        )

        self.assertEqual(Summarizer._abstract_section(text), self.ABSTRACT)

    def test_uses_standard_copyright_line_as_abstract_boundary(self):
        text = (
            f"Abstract\n{self.ABSTRACT}\n"
            "© 2005 Elsevier Inc. All rights reserved.\n"
            "Introduction\nThe article then discusses the theoretical background.\n"
        )

        self.assertEqual(Summarizer._abstract_section(text), self.ABSTRACT)

    def test_uses_numbered_introduction_heading_as_abstract_boundary(self):
        text = (
            f"ABSTRACT\n{self.ABSTRACT}\n"
            "1. Introduction\nThe article then discusses the theoretical background.\n"
        )

        self.assertEqual(Summarizer._abstract_section(text), self.ABSTRACT)

    def test_uses_first_paragraph_boundary_when_labeled_abstract_has_no_end_marker(self):
        abstract = (
            "The current research proposes that low self-esteem people can use parasocial relationships "
            "to experience movement toward the ideal self, a benefit they may miss in real relationships. "
            "In Study 1, low self-esteem students felt closest to celebrities similar to their ideal self. "
            "In Study 2, priming with a favorite celebrity increased similarity to the ideal self. "
            "In Study 3, the effect occurred for a celebrity but not a close relationship partner."
        )
        text = f"Abstract\n{abstract}\n\nFascination with celebrities is a ubiquitous part of our society.\n"

        self.assertEqual(Summarizer._abstract_section(text), abstract)

    def test_does_not_treat_lowercase_abstract_at_body_line_start_as_inline_label(self):
        body = (
            "abstract long-term knowledge. Consistently, after regressing out the perceptual contributions to semantic similarity, "
            "only the representations in the late cluster were correlated with abstract semantic similarity patterns. "
            "Notably, the lack of association between the later cluster representation and the visual DNN may reflect model choice. "
            "Future studies could examine this possibility in more biologically realistic neural networks.\n\n"
            "The following paragraph continues the discussion."
        )

        self.assertIsNone(Summarizer._abstract_section(body))

    def test_accepts_explicit_inline_abstract_label_with_colon(self):
        text = f"Abstract: {self.ABSTRACT}\nKeywords: memory\n"

        self.assertEqual(Summarizer._abstract_section(text), self.ABSTRACT)

    def test_prefers_layout_candidate_when_text_candidate_splits_words(self):
        text_candidate = (
            "As an editorial for Acta Psycholo gica Sinica’s special column, this paper provides a concise overview of the nudge concept and its progress. "
            "The effects on health, wealth, and happiness are elucidated, and the relate d disputes are clarified. "
            "Several sugg estions may help researchers carry out nudge research."
        )
        layout_candidate = (
            "As an editorial for Acta Psychologica Sinica’s special column, this paper provides a concise overview of the nudge concept and its progress. "
            "The effects on health, wealth, and happiness are elucidated, and the related disputes are clarified. "
            "Several suggestions may help researchers carry out nudge research."
        )
        self.assertGreater(
            Summarizer._abstract_text_quality(text_candidate)[0],
            Summarizer._abstract_text_quality(layout_candidate)[0],
        )

        selected = Summarizer._select_pdf_text_abstract(
            [f"Abstract\n{text_candidate}\nKeywords: nudge"],
            [f"Abstract\n{layout_candidate}\nKeywords: nudge"],
        )

        self.assertEqual(selected, layout_candidate)

    def test_prefers_candidate_with_materially_fewer_isolated_latin_letters(self):
        split_words = (
            "The m o r e f l e x i b l e visual memory representation contains semantic information. "
            "The m o r e f l e x i b l e visual memory representation contains semantic information. "
            "The m o r e f l e x i b l e visual memory representation contains semantic information. "
        )
        clean_words = (
            "The more flexible visual memory representation contains semantic information. "
            "The more flexible visual memory representation contains semantic information. "
            "The more flexible visual memory representation contains semantic information. "
        )

        selected = Summarizer._select_pdf_text_abstract(
            [f"Abstract\n{split_words}\nKeywords: memory"],
            [f"Abstract\n{clean_words}\nKeywords: memory"],
        )

        self.assertEqual(selected, clean_words.strip())

    def test_detects_long_run_of_split_latin_letters(self):
        self.assertTrue(
            Summarizer._has_suspicious_latin_letter_spacing(
                "The m o r e f l e x i b l e representation remains clear."
            )
        )
        self.assertFalse(
            Summarizer._has_suspicious_latin_letter_spacing(
                "This is a clear abstract with a and the common words."
            )
        )

    def test_prefers_layout_candidate_when_quality_is_materially_better(self):
        text_candidate = "Thisstudy examines memory retrieval. Thefindings show stable effects."
        layout_candidate = "This study examines memory retrieval. The findings show stable effects."

        selected = Summarizer._select_pdf_text_abstract(
            [f"Abstract\n{text_candidate}\nKeywords: memory"],
            [f"Abstract\n{layout_candidate}\nKeywords: memory"],
        )

        self.assertEqual(selected, layout_candidate)

    def test_keeps_text_candidate_when_layout_candidate_is_materially_worse(self):
        text_candidate = (
            "This study examines memory retrieval across three experiments. "
            "The findings show stable effects across contexts and populations. "
            "These results support the proposed framework and its testable predictions."
        )
        layout_candidate = "This study examines memory retrieval."

        selected = Summarizer._select_pdf_text_abstract(
            [f"Abstract\n{text_candidate}\nKeywords: memory"],
            [f"Abstract\n{layout_candidate}\nKeywords: memory"],
        )

        self.assertEqual(selected, text_candidate)

    def test_prefers_front_page_chinese_abstract_over_later_split_word_english_copy(self):
        chinese = (
            "本文回顾解释水平理论的形成与发展，梳理心理距离如何改变个体对对象的心理表征。"
            "综述指出，距离较远的对象通常以抽象、核心和去背景化特征表征，距离较近的对象则以具体、外围和情境化特征表征。"
            "这些表征差异进一步影响个体的判断、评价和决策。"
            "作者建议未来研究区分解释水平、测量操作化与前导变量，并检验其他心理因素的调节和中介作用。"
        )
        later_english = (
            "Construal Level Theory is a theory about how differ ent dimensions of psycholog ical distance influence "
            "individual's mental construal of obj ects, and how abstractness or co ncreteness of construal determine "
            "individual judgment and decision maki ng. Research has shown that people construal psychologically distant "
            "objects in terms of high level, abstract and decontextualized aspects, whereas they construal the same object "
            "in terms of low level, detailed and contextualized features if the object is psychologically near. "
            "Future research should discriminate among construal level itself, the operationalization of construal level "
            "and the antecedents of construal level. It is important to include other psychological variables such as "
            "affect and motivation into the causal chain of psychological distance, construal level, preference and choice."
        )

        selected = Summarizer._pdf_text_abstract(
            [
                f"摘  要\n{chinese}\n关键词：解释水平；心理距离",
                f"Abstract\n{later_english}\nKeywords: construal level",
            ]
        )

        self.assertEqual(selected, chinese)

    def test_prefers_earlier_chinese_abstract_over_longer_later_english_translation(self):
        chinese = (
            "研究通过三个实验考察注意控制定势与线索类型对注意捕获的影响。弱定势下，突现线索在匹配和不匹配时均可捕获注意，"
            "颜色奇异项线索仅在匹配时捕获注意。强定势下，不匹配颜色线索受到抑制，而突现线索的表现不同。"
            "结果支持注意转移解释，并显示不匹配突现线索较难抑制。"
        )
        english = (
            "This study examined attentional control settings and cue types in three experiments. "
            "The first experiment compared color singleton and onset cues during searches with weaker control settings. "
            "The second experiment examined feature search under stronger settings and measured responses to matching and "
            "unmatching cues. The third experiment used a go and no-go task and varied the interval between cues and targets. "
            "Across the experiments, matching cues captured attention, while the effects of unmatching cues depended on cue "
            "type and control strength. The findings supported an attentional disengagement account and suggested that onset "
            "cues were more difficult to suppress than color singleton cues. "
        ) * 2
        text_pages = [""] * 11 + [f"Abstract\n{english}\nKeywords: attention"]
        layout_pages = [f"题名\n摘 要\n{chinese}\n关键词：注意捕获"] + [""] * 11

        self.assertGreater(
            Summarizer._abstract_text_quality(english)[0],
            Summarizer._abstract_text_quality(chinese)[0],
        )
        selected = Summarizer._select_pdf_text_abstract(text_pages, layout_pages)

        self.assertEqual(selected, chinese)

    def test_accepts_title_case_inline_abstract_without_colon(self):
        abstract = (
            "Reports of sleep disturbances in attention deficit hyperactivity disorder are common in both children and adults, "
            "but the aetiology of these disturbances is poorly understood. This systematic review identifies 62 studies "
            "involving 4,462 patients and finds a consistent association between ADHD and later chronotype. "
            "The findings also indicate delayed circadian phase markers and limited evidence for other treatments."
        )
        text = f"Article title\nAuthors\nAbstract {abstract}\nKeywords ADHD; Circadian\n1. Introduction\nBody text."

        self.assertEqual(Summarizer._abstract_section(text), abstract)

    def test_does_not_treat_sentence_starting_with_abstract_as_label(self):
        text = (
            "Abstract concepts are represented in memory through distributed neural activity. "
            "This paragraph continues with several observations about cognitive processing and memory retrieval. "
            "Further discussion examines how semantic knowledge changes across development."
        )

        self.assertIsNone(Summarizer._abstract_section(text))

    def test_extracts_abstract_from_its_column_when_pdf_text_interleaves_columns(self):
        abstract = (
            "Reports of sleep disturbances in attention deficit hyperactivity disorder are common in both children and adults, "
            "but the aetiology of these disturbances is poorly understood. This systematic review identifies 62 studies "
            "involving 4,462 patients and finds a consistent association between ADHD and later chronotype."
        )

        class Crop:
            def extract_text(self, **kwargs):
                return f"Abstract {abstract}\nKeywords ADHD; Circadian"

        class Page:
            width = 595.276
            height = 790.866

            def extract_words(self, **kwargs):
                return [
                    {"text": "Abstract", "x0": 51, "top": 282, "bottom": 292},
                    {"text": "Abbreviations", "x0": 306, "top": 282, "bottom": 292},
                    {"text": "Introduction", "x0": 306, "top": 480, "bottom": 491},
                    {"text": "Keywords", "x0": 51, "top": 618, "bottom": 629},
                ]

            def crop(self, bbox):
                self.crop_bbox = bbox
                return Crop()

        page = Page()
        self.assertEqual(Summarizer._pdf_column_abstract(page), abstract)
        self.assertAlmostEqual(page.crop_bbox[2], page.width / 2)

    def test_extracts_spaced_abstract_label_sharing_row_with_article_info(self):
        abstract = (
            "We propose a method for quickly calculating first-passage time densities in Wiener diffusion models. "
            "Two infinite-series expansions converge quickly in different time ranges, and the authors derive error bounds "
            "for their finite truncations. The bounds show that no more than eight terms are required, enabling more "
            "complex diffusion-model extensions."
        )
        letters = "articleinfoabstract"
        words = [
            {"text": letter, "x0": 32 + index * 9, "x1": 37 + index * 9, "top": 261, "bottom": 271}
            for index, letter in enumerate(letters)
        ]
        words.extend([
            {"text": "We", "x0": 196, "x1": 207, "top": 285, "bottom": 293},
            {"text": "propose", "x0": 209, "x1": 237, "top": 285, "bottom": 293},
            {"text": "Keywords", "x0": 32, "x1": 63, "top": 338, "bottom": 345},
            {"text": "Introduction", "x0": 32, "x1": 77, "top": 480, "bottom": 489},
        ])

        class Crop:
            def extract_text(self, **kwargs):
                return f"a b s t r a c t\n{abstract}\n© 2009 Elsevier Inc. All rights reserved.\n1. Introduction\nBody text."

        class Page:
            width = 595
            height = 791

            def extract_words(self, **kwargs):
                return words

            def crop(self, bbox):
                self.crop_bbox = bbox
                return Crop()

        page = Page()
        self.assertEqual(Summarizer._pdf_column_abstract(page), abstract)
        self.assertLess(page.crop_bbox[0], 200)
        self.assertEqual(page.crop_bbox[2], page.width)

    def test_prefers_clean_spaced_column_abstract_over_digit_joined_text_candidate(self):
        clean = (
            "The method calculates first-passage time densities in Wiener diffusion models. "
            "The bounds show that no more than eight terms are required for accurate calculations. "
            "These results make extensions of the model computationally tractable."
        )
        damaged = clean.replace("no more than eight terms", "nomorethan8terms")
        self.assertTrue(Summarizer._abstract_appears_ocr_corrupted(damaged))
        self.assertFalse(Summarizer._abstract_appears_ocr_corrupted(clean))

        selected = Summarizer._select_pdf_page_abstract(
            [f"Abstract\n{damaged}\nKeywords: diffusion"],
            [f"Abstract\n{damaged}\nKeywords: diffusion"],
            [clean],
        )

        self.assertEqual(selected, clean)

    def test_stops_column_abstract_at_body_paragraph_gap_after_inline_em_dash_label(self):
        abstract = (
            "One of the key principles underlying rational models of decision making is that a decision maker should never "
            "choose a stochastically dominated action. In the study reported here, violations occurred when payoffs were "
            "negatively correlated, but not when they were positively correlated. The findings challenge utility models "
            "and are explained with a dynamic theory of decision making."
        )
        abstract_lines = [abstract[index:index + 52] for index in range(0, len(abstract), 52)]
        words = [{"text": "Abstract—One", "x0": 51, "top": 282, "bottom": 292}]
        for line_index, line in enumerate(abstract_lines):
            top = 294 + line_index * 11
            words.extend(
                {"text": token, "x0": 51 + token_index * 4, "top": top, "bottom": top + 9}
                for token_index, token in enumerate(line.split())
            )
        body_top = 294 + len(abstract_lines) * 11 + 28
        words.extend([
            {"text": "Traditionally,", "x0": 63, "top": body_top, "bottom": body_top + 9},
            {"text": "decision", "x0": 75, "top": body_top + 11, "bottom": body_top + 20},
            {"text": "Keywords", "x0": 51, "top": body_top + 200, "bottom": body_top + 209},
        ])

        class Crop:
            def __init__(self, bbox):
                self.bbox = bbox

            def extract_text(self, **kwargs):
                tail = "" if self.bbox[3] < body_top else "\nTraditionally, decision theories have been divided into categories."
                return f"Abstract—{abstract}{tail}"

        class Page:
            width = 595
            height = 791

            def extract_words(self, **kwargs):
                return words

            def crop(self, bbox):
                return Crop(bbox)

        self.assertEqual(Summarizer._pdf_column_abstract(Page()), abstract)

    def test_prefers_complete_page_abstract_over_truncated_column_crop(self):
        complete = (
            "Background This study established a network between problematic smartphone use and poor sleep quality. "
            "Methods Data from 2200 depressed adolescents aged 12 to 18 years were analyzed with network analysis. "
            "Results Anxiety and craving was the core symptom, and sleep disturbances and daytime dysfunction were bridge symptoms. "
            "Conclusions Interventions may target negative emotion and daytime tiredness."
        )
        truncated = (
            "Background This study established a network between problematic smartphone use and poor sleep quality. "
            "Methods Data from adolescents were analyzed. Results Anxiety and craving was the core symptom and daytime func"
        )

        selected = Summarizer._select_pdf_page_abstract(
            [f"Abstract\n{complete}\nKeywords: sleep"],
            [f"Abstract\n{complete}\nKeywords: sleep"],
            [truncated],
        )

        self.assertEqual(selected, complete)

    def test_does_not_build_structured_abstract_from_headings_on_different_pages(self):
        introduction = "Introduction: " + "Prior work frames this question in cognitive science. " * 12
        methods = "Methods: " + "The analysis compares neural signals across task stages. " * 12
        results = "Results: " + "The findings indicate a stable representation in memory. " * 12

        self.assertIsNotNone(Summarizer._structured_abstract_section("\n".join([introduction, methods, results])))
        self.assertIsNone(Summarizer._pdf_text_abstract([introduction, methods + "\n" + results]))

    def test_extracts_inline_structured_abstract_sections_after_sentence_boundaries(self):
        text = (
            "Introduction: Filial piety is important in family relationships. Older adults may expect support from their children. "
            "Method: We compared three cultural groups of older adults using validated measures. The study used a cross-sectional design. "
            "Results: The groups differed in ageing attitudes and filial expectations. The observed differences were statistically significant. "
            "Conclusions: Cultural context is associated with these measures. These pilot findings require replication in larger samples.\n"
            "Keywords: ageing; filial piety"
        )

        abstract = Summarizer._structured_abstract_section(text)

        self.assertIsNotNone(abstract)
        self.assertIn("Introduction:", abstract)
        self.assertIn("Method:", abstract)
        self.assertIn("Results:", abstract)
        self.assertIn("Conclusions:", abstract)
        self.assertNotIn("Keywords", abstract)

    def test_extracts_labeled_abstract_before_two_column_quote_and_body(self):
        abstract = (
            "This study considers how different constructions of self and social reality influence relationships. "
            "We interviewed participants in two cultural settings and coded their open-ended descriptions of friendship. "
            "The results show differences in reported network size, caution, and practical support. "
            "These findings suggest that friendship takes different forms in different cultural worlds."
        )
        layout_text = (
            "        Article title\n"
            "        Author names\n"
            "        Abstract\n"
            f"        {abstract}\n"
            "         Beware of friends.          This passage appears in a collection of\n"
            "         Some are lions in sheep's clothing; poems written by a Ghanaian author.\n"
        )

        self.assertEqual(Summarizer._labeled_layout_abstract(layout_text, layout_text), abstract)

    def test_extracts_unlabelled_apa_abstract_before_public_significance_statement(self):
        title = (
            "Examining the Reciprocal Link Between Social Anxiety and Social Relationships "
            "Spanning From Childhood to Adulthood: A Meta-Analysis of Longitudinal Studies"
        )
        abstract = (
            "It is theoretically plausible that social anxiety (SA) and social relationships (SR) can influence each other. "
            "However, the available empirical evidence is inconsistent, leading to substantial uncertainty regarding the cross-lagged relations between SA and SR. "
            "This meta-analysis systematically integrates data from 107 longitudinal studies, comprising 110 independent samples and involving a total of 115,133 participants from childhood to adulthood. "
            "Four types of SR were assessed: family-related, school-related, romantic, and general relationships. "
            "One-stage meta-analytic structural equation modeling was applied to fit four cross-lagged panel models and to test potential moderators. "
            "No significant publication bias was detected. Effect size analyses revealed that prior SA significantly and negatively predicted quality of all types of SR. "
            "Family-related and general relationships each predicted prospective SA symptoms, but school-related and romantic relationships did not. "
            "No moderators were identified in analyses of family-related and romantic relationships. "
            "However, the publication year, sample age, gender, reporter, and time lag played a moderating role in analyses of school-related and general relationships. "
            "These findings suggest that SA is a crucial factor undermining SR and that dysfunctional family and general relationships also contribute to the exacerbation of SA symptoms. "
            "The strengths, limitations, and future directions of this study are discussed."
        )
        text = (
            "Developmental Psychology\n"
            f"{title}\n"
            "Bizhong Chen, Xiaojun Sun, Xuan Huang, and Liangshuang Yao Online First Publication, November 16, 2023.\n"
            f"CITATION Chen et al. (2023). {title}. Developmental Psychology. Advance online publication.\n\n"
            "© 2023 American Psychological Association ISSN: 0012-1649\n\n"
            "Developmental Psychology\nhttps://doi.org/10.1037/dev0001666\n\n"
            "This document is copyrighted by the American Psychological Association.\n\n"
            f"{title}.\n"
            "Bizhong Chen1, 2, Xiaojun Sun1, 2, Xuan Huang3, and Liangshuang Yao1, 2\n"
            "1 Key Laboratory of Adolescent Cyberpsychology and Behavior, Ministry of Education, Wuhan, China\n"
            f"{abstract}\n"
            "Public Signiﬁcance Statement A separate summary of the practical implications follows.\n"
            "Keywords: social anxiety, social relationships\n"
            "1. Introduction\nThe article then discusses prior work.\n"
            f"References\nChen (2023) cited the title: {title}.\n"
        )

        extracted = Summarizer._unlabelled_text_front_page_abstract(text, title)

        self.assertEqual(extracted, abstract)

    def test_extracts_unlabelled_first_paragraph_after_title_and_authors(self):
        title = "Assessing the Big Five personality traits using real-life static facial images"
        abstract = (
            "Volunteers provided thousands of ordinary face photographs and completed a self-report measure of five broad personality traits. "
            "We trained a cascade of artificial neural networks on the labelled images to estimate each participant's scores. "
            "The strongest correlations between observed and estimated scores occurred for conscientiousness, while openness was least accurate. "
            "Prediction consistency across photographs of the same individual was generally high. "
            "The findings indicate that real-life static images can support prediction of several personality dimensions, although the photographs include more than facial morphology."
        )
        text = (
            "www.nature.com/scientificreports\n\n"
            "OPEN Assessing the Big Five personality\n"
            "traits using real-life static facial\nimages\n"
            "Alexander Kachur   1 ✉, Evgeny Osin   2 ✉, Denis Davydov   3, Konstantin Shutilov4 & Alexey Novokshonov4\n"
            f"{abstract}\n\n"
            "A growing number of studies have linked facial images to personality. This introductory paragraph discusses prior work and theoretical explanations.\n\n"
            "1. Introduction\n"
        )

        extracted = Summarizer._unlabelled_text_front_page_abstract(text, title)

        self.assertEqual(extracted, abstract)

    def test_unlabelled_pdf_abstract_continues_across_page_at_paragraph_boundary(self):
        title = "In the Fabric of Research: Racial and Gender Stereotypes in Survey Items"
        first_page = (
            f"{title}\n"
            "Sara I. McClelland∗\nUniversity of Michigan\n"
            "Harley Dutcher\nUniversity of Michigan\n"
            "Brandon Crawford\nIndiana University\n"
            "We investigated survey items to assess how stereotypes shape research. "
            "We analyzed a comprehensive set of items from peer-reviewed studies. "
            "These items came from published research with representative and nonrepresentative U.S. respondents. "
            "Our analysis identified three themes in how attitudes are measured. "
            "We argue these patterns reproduce inequality, prejudice, and discrimination. "
            "Critical methods, such as item bank analysis, are crucial to discern how this occurs in the\n"
            "*Correspondence concerning this article should be addressed to Sara McClelland.\n"
            "Michigan; e-mail: sara@example.edu.\n"
        )
        next_page_text = (
            "2 McClelland, Dutcher, and Crawford\n"
            "fabric of research methods. In our discussion, we offer suggestions to reduce bias.\n"
            "Survey items can be understood as tools for collecting public opinion.\n"
        )
        next_page_layout = (
            "2 McClelland,Dutcher,andCrawford\n"
            "fabric of research methods. In our discussion, we offer suggestions to reduce bias.\n"
            "\n"
            "Survey items can be understood as tools for collecting public opinion.\n"
        )

        extracted = Summarizer._unlabelled_pdf_abstract_with_continuation(
            first_page, next_page_text, next_page_layout, title
        )

        self.assertIsNotNone(extracted)
        self.assertTrue(extracted.startswith("We investigated survey items"))
        self.assertIn("Critical methods, such as item bank analysis", extracted)
        self.assertIn("the fabric of research methods", extracted)
        self.assertTrue(extracted.endswith("reduce bias."))
        self.assertNotIn("Sara I. McClelland", extracted)
        self.assertNotIn("University of Michigan", extracted)

    def test_rejects_unlabelled_pdf_page_tail_without_safe_continuation(self):
        title = "A Study of Survey Items and Social Attitudes"
        first_page = (
            f"{title}\nAlex Morgan\nUniversity of Example\n"
            "We investigated survey items in a large study. We analyzed a comprehensive sample. "
            "Our analysis found consistent patterns across the measures. "
            "We argue the findings support this conclusion because the\n"
            "*Correspondence concerning this article should be addressed to Alex Morgan.\n"
            "e-mail: alex@example.edu.\n"
        )

        self.assertIsNone(
            Summarizer._unlabelled_pdf_abstract_with_continuation(
                first_page,
                "2 Author Names\nThis is a new paragraph, not a continuation.\nBody text.\n",
                "2 Author Names\nThis is a new paragraph, not a continuation.\n\nBody text.\n",
                title,
            )
        )
        self.assertIsNone(
            Summarizer._unlabelled_pdf_abstract_with_continuation(
                first_page,
                "2 Author Names\nfabric continues the abstract. Body text begins without a paragraph break.\n",
                "2 Author Names\nfabric continues the abstract. Body text begins without a paragraph break.\n",
                title,
            )
        )

    def test_extracts_jstor_text_abstract_before_repeated_title(self):
        title = "Evaluating Structural Equation Models with Unobservable Variables and Measurement Error"
        abstract = (
            "The statistical tests used in the analysis of structural equation models with unobservable variables and measurement error are examined. "
            "A drawback of the commonly applied chi square test is that it may indicate an increasing correspondence between the hypothesized model and observed data as measurement properties and relationships decline. "
            "The risk of making a Type II error can be substantial even when the sample size is large, and current testing methods cannot assess a model's explanatory power. "
            "To overcome these problems, the authors develop and apply a testing system based on measures of shared variance within the structural model, measurement model, and overall model."
        )
        text = (
            "Citation and archive metadata before the page break.\n\f"
            "CLAES FORNELL AND DAVID F. LARCKER*\n"
            "Department of Marketing, University of Example\n"
            f"{abstract}\n"
            "Evaluating Structural Equation Models with\nUnobservable Variables and Measurement\nError\n"
            "As a result, researchers have begun to realize the advantages of structural equation models.\n"
        )

        self.assertEqual(Summarizer._unlabelled_text_front_page_abstract(text, title), abstract)

    def test_unlabelled_apa_abstract_excludes_multiple_authors_on_one_line(self):
        title = "Memory for Serial Order Across Domains: An Overview of the Literature"
        abstract = (
            "From vocabulary learning to imitating sequences of motor actions, memory for serial order supports many activities. "
            "Here we review verbal, visual, and spatial short-term memory research. "
            "We propose a competitive queuing mechanism to explain shared patterns. "
            "Evidence suggests verbal serial order is well characterized, while visual and spatial mechanisms remain unclear. "
            "These differences motivate further empirical research across domains."
        )
        text = "\n".join(
            [
                title,
                "Mark J. Hurlstone",
                "University of York and University of Western Australia",
                "Graham J. Hitch and Alan D. Baddeley",
                "University of York",
                abstract,
                "Keywords: short-term memory, serial order",
                "In a seminal article, researchers drew attention to serial order.",
            ]
        )

        candidate = Summarizer._unlabelled_text_front_page_abstract(text, title)

        self.assertEqual(candidate, abstract)

    def test_rejects_pre_title_paragraph_without_author_page_boundary(self):
        title = "A Study of Social Judgement in Everyday Settings"
        introduction = (
            "Participants encounter many kinds of social information in everyday settings. "
            "Earlier work has described how people organize impressions and attend to familiar cues. "
            "The present study concerns the broad context in which those experiences take place. "
            "Several features of daily interaction are relevant to this topic, including the timing of contact, the familiarity of other people, and the setting in which conversations occur. "
            "These considerations provide background for the questions examined in the following sections."
        )
        text = f"{introduction}\n{title}\nAlex Morgan\nIntroduction\nBody text follows.\n"

        self.assertIsNone(Summarizer._unlabelled_text_front_page_abstract(text, title))

    def test_extracts_frontiers_abstract_after_editor_and_reviewer_metadata(self):
        title = "The dynamics of decision making in risky choice: an eye-tracking analysis"
        abstract = (
            "Research on risky choice increasingly examines the cognitive processes that produce decisions. "
            "In two studies, we measured attention and pupil dilation while participants chose between gambles. "
            "We show that attention to outcomes increases with probability and value, and shifts toward the later chosen gamble during the decision. "
            "Pupil dilation increases over time and with expected value, while search remains mostly within gambles. "
            "The findings support aspects of automatic integration models but show that existing models do not explain the full pattern."
        )
        text = (
            "ORIGINAL RESEARCH ARTICLE\npublished: 01 October 2012\ndoi: 10.3389/fpsyg.2012.00335\n"
            "The dynamics of decision making in risky choice: an\neye-tracking analysis\n"
            "Susann Fiedler and Andreas Glöckner\n"
            "Max Planck Institute for Research on Collective Goods, Bonn, Germany\n"
            "Edited by:\nMarius Usher, Tel-Aviv University,\nIsrael\n"
            "Reviewed by:\nJoseph G. Johnson, Miami University,\nUSA\n"
            "Neil Stewart, University of Warwick,\nUK\n"
            "*Correspondence:\nSusann Fiedler, Max Planck Institute\ne-mail: fiedler@example.org\n"
            f"{abstract}\nKeywords: risky choice, eye tracking\nINTRODUCTION\nBody text follows.\n"
        )

        self.assertEqual(Summarizer._unlabelled_text_front_page_abstract(text, title), abstract)

    def test_rejects_festinger_style_future_intent_introduction_as_abstract(self):
        title = "A Theory of Social Comparison Processes"
        introduction = (
            "In this paper we shall present a further development of a previously published theory concerning opinion influence processes in social groups. "
            "This further development has enabled us to extend the theory to deal with other areas, in addition to opinion formation, in which social comparison is important. "
            "Specifically, we shall develop below how the theory applies to the appraisal and evaluation of abilities as well as opinions."
        )
        text = (
            f"{title}\nLeon Festinger\n\n{introduction}\n\n"
            "Such theories and hypotheses in the area of social psychology are frequently viewed in terms of how plausible they seem.\n"
        )

        self.assertIsNone(Summarizer._unlabelled_text_front_page_abstract(text, title))
        layout_text = (
            f"                 {title}\n"
            "                     Leon Festinger\n"
            f"       {introduction}\n"
            "       Such theories and hypotheses are frequently viewed in terms of plausibility.\n"
        )
        self.assertIsNone(Summarizer._unlabelled_front_page_abstract(layout_text, title))

    def test_rejects_future_plan_introduction_in_realistic_pdf_layout(self):
        title = "A Theory of Social Comparison Processes"
        layout_text = (
            "                                                                                    \n"
            "                                                                                    \n"
            "       Festinger, Leon. (1954).A Theory of Social Comparison Processes, Retrieved September 12, 2007, from hum.sagepub.com database\n"
            "                                                                                    \n"
            "                         A Theory of Social Comparison Processes                    \n"
            "                                                                                    \n"
            "                                   Leon Festinger*                                  \n"
            "            In this paper we shall present a further development of a previously published theory concerning\n"
            "       opinion influence processes in social groups (7). This further development has enabled us to extend the\n"
            "       theory to deal with other areas, in addition to opinion formation, in which social comparison is\n"
            "       important. Specifically, we shall develop below how the theory applies to the appraisal and evaluation of\n"
            "                                                                                    \n"
            "       abilities as well as opinions.                                               \n"
            "            Such theories and hypotheses in the area of social psychology are frequently viewed in terms of\n"
            "       how “plausible” they seem. “Plausibility” usually means whether or not the theory or hypothesis fits\n"
            "       one’s intuition or one’s common sense.\n"
        )

        self.assertIsNone(Summarizer._unlabelled_front_page_abstract(layout_text, title))

    def test_extracts_unlabelled_abstract_whose_scope_signal_is_experiment_results(self):
        title = "Feeling Close: Emotional Intensity Reduces Perceived Psychological Distance"
        abstract = (
            "The results of 6 experiments indicate that emotional intensity reduces perceived psychological distance. "
            "People who described events emotionally rather than neutrally perceived those events as less psychologically distant. "
            "People also perceived an event as less psychologically distant when they were in a more emotionally arousing social role. "
            "These findings support a role for emotional intensity in perceptions of psychological distance. "
            "The authors discuss implications for theories of emotionality and choice."
        )
        text = (
            f"{title}\n"
            "Leaf Van Boven\nUniversity of Colorado at Boulder\n"
            "Joanne Kane\nPrinceton University\n"
            "A. Peter McGraw\nUniversity of Colorado at Boulder\n"
            "Jeannette Dale\nDenver, Colorado\n"
            f"{abstract}\n\n"
            "The article next reviews the theoretical meaning of psychological distance.\n"
            "Introduction\n"
        )

        self.assertEqual(
            Summarizer._unlabelled_text_front_page_abstract(text, title),
            abstract,
        )

    def test_extracts_apa_abstract_when_introduction_banner_precedes_title(self):
        title = "Emotion Regulation"
        abstract = (
            "This article reviews attempts to influence emotions in oneself or others. "
            "The authors describe a process model that distinguishes five families of strategies and four stages of regulation. "
            "Using cognitive reappraisal as a central example, the article reviews consequences, contextual and individual determinants, "
            "psychological and neurobiological mechanisms, and interventions. "
            "The review explains that reappraisal is generally effective but depends on context, regulatory goals, and individual differences. "
            "These findings show why one strategy cannot be assumed to work equally well across all situations."
        )
        text = (
            "Copyright notice from the American Psychological Association.\n\n"
            "Emotion\n2020, Vol. 20, No. 1, 1–9 DOI: 10.1037/emo0000703\n\n"
            "INTRODUCTION\n"
            f"{title}\n\n"
            "Riley Smith\nState University\n\n"
            "Jordan K. Lee\nDepartment of Psychology, Example University\n\n"
            f"{abstract}\n\n"
            "Keywords: emotion regulation, reappraisal\n"
            "The article then discusses prior work.\n"
        )

        extracted = Summarizer._unlabelled_text_front_page_abstract(text, title)

        self.assertEqual(extracted, abstract)

    def test_extracts_apa_review_abstract_without_empirical_result_signal(self):
        title = "Emotion Regulation"
        abstract = (
            "Emotion regulation refers to attempts to influence emotions in ourselves or others. "
            "The process model distinguishes five families of strategies based on when they enter the emotion-generation process. "
            "The model also describes stages in which a need is identified, a strategy selected and implemented, and monitoring occurs to track success. "
            "In this article, we use cognitive reappraisal as an example to illustrate four interrelated issues: consequences, determinants, mechanisms, and interventions. "
            "Reappraisal is thought to be generally effective and adaptive, but important qualifications remain."
        )
        text = (
            "Copyright notice from the American Psychological Association.\n\n"
            "Emotion\n2020, Vol. 20, No. 1, 1–9 DOI: 10.1037/emo0000703\n\n"
            "INTRODUCTION\n"
            f"{title}\n\n"
            "Kateri McRae\nUniversity of Denver\n\n"
            "James J. Gross\nStanford University\n\n"
            f"{abstract}\n"
            "Keywords: emotion regulation, cognitive reappraisal\n"
            "The article then discusses prior work.\n"
        )

        extracted = Summarizer._unlabelled_text_front_page_abstract(text, title)

        self.assertEqual(extracted, abstract)

    def test_extracts_unlabelled_review_abstract_describing_a_comprehensive_survey(self):
        title = "The state of research on ego identity: A review and appraisal: Part II"
        abstract = (
            "In the first part of this review (see Volume 7, Number 3 of this journal), a comprehensive survey of empirical research on ego identity was presented. "
            "Special emphasis was given to the large number of studies employing James Marcia's identity status paradigm. "
            "Research within this paradigm is recapitulated here by presenting empirical results which typify each of the four identity statuses: achievement, moratorium, foreclosure, and diffusion. "
            "A detailed evaluation of the identity status paradigm itself follows. "
            "Topics include the construct and external validity of the approach as a whole, the rationale and discriminant validity of the identity statuses, and the reliability of the Identity Status Interview. "
            "Part II concludes by considering problems for future research and persisting methodological and substantive issues. "
            "Finally, investigators are encouraged to study processes mediating identity formation; contemporary psychoanalytic conceptions of adolescent development are presented as one possible theoretical framework."
        )
        wrapped_abstract = abstract.replace("a comprehensive survey", "a com-\nprehensive survey", 1)
        text = (
            "Journal of Youth and Adolescence, Vol. 7, No. 4, 1978\n"
            "The State of Research on Ego Identity: A Review\n"
            "and Appraisal. Part II\n"
            "Edmund Bourne 1\nReceived March 20, 1978\n\n"
            f"{wrapped_abstract}\n"
            "INTRODUCTION\nIn recent years empirical research on ego identity has been dominated by Marcia's concept.\n"
        )

        extracted = Summarizer._unlabelled_text_front_page_abstract(text, title)

        self.assertEqual(extracted, abstract)

    def test_extracts_unlabelled_chinese_abstract_with_compound_sentences(self):
        title = "社会心理学的演化：一种学科制度视角"
        abstract = (
            "社会心理学的学科制度视角强调知识生产与制度环境之间的关系，并梳理学科形成和发展的历史脉络；"
            "本文讨论社会心理学在美国的发展传统及其与心理学、社会学等学科之间的交叉关系；"
            "通过比较欧洲与中国的学科发展，指出制度条件会影响研究传统、学科边界和知识传播方式。"
        )
        text = (
            "社会心理学的演化：\n一种学科制度视角\n方　　文\n"
            f"{abstract}\n"
            "关键词　学科制度；社会心理学\n作者简介　方文\n正文从这里开始。\n"
        )

        self.assertEqual(
            Summarizer._unlabelled_text_front_page_abstract(text, title),
            abstract,
        )

    def test_rejects_chinese_author_biography_as_abstract(self):
        biography = (
            "戈夫曼（Erving Goffman，1922—1982）是美国社会学家。"
            "生于加拿大曼维尔，1945年毕业于多伦多大学，1953年获芝加哥大学博士学位。"
            "曾任伯克利分校社会学教授和美国社会学协会主席。"
        )

        self.assertTrue(Summarizer._is_non_substantive_abstract(biography))

    def test_rejects_publisher_only_book_description_as_abstract(self):
        description = '"The Oxford Handbook of the Self" published on by Oxford University Press.'

        self.assertTrue(
            Summarizer._is_non_substantive_abstract(
                description,
                title="The Oxford Handbook of the Self",
            )
        )

    def test_keeps_substantive_chinese_book_abstract(self):
        abstract = (
            "本书以戏剧为隐喻分析日常面对面互动中的印象管理。"
            "作者讨论前台、后台和表演团队如何影响互动情境，并说明自我形象在社会互动中形成。"
        )

        self.assertFalse(Summarizer._is_non_substantive_abstract(abstract))

    def test_rejects_unlabelled_intro_paragraph_without_outcome_signal(self):
        title = "A Study of Social Judgement in Everyday Settings"
        introduction = (
            "Participants encounter many kinds of social information in everyday settings. "
            "Earlier work has described how people organize impressions and attend to familiar cues. "
            "The present study concerns the broad context in which those experiences take place. "
            "Several features of daily interaction are relevant to this topic, including the timing of contact, the familiarity of other people, and the setting in which conversations occur. "
            "These considerations provide background for the questions examined in the following sections."
        )
        text = (
            f"{title}\nAlex Morgan, Jamie Lee, and Riley Chen\n{introduction}\n\n"
            "1. Introduction\nThe article continues with prior literature.\n"
        )

        self.assertIsNone(Summarizer._unlabelled_text_front_page_abstract(text, title))

    def test_recovers_letter_spaced_abstract_label_after_elsevier_front_matter(self):
        abstract = (
            "Within the last two decades, many studies have addressed Internet-use disorders. "
            "We suggest an I-PACE model for specific Internet-use disorders. "
            "The model integrates predisposing variables, moderators, and mediators. "
            "Its hypotheses must be tested empirically."
        )
        text = (
            "Review article\nA theoretical model of Internet-use disorders\n"
            "Matthias Brand, Kimberly S. Young, Christian Laier, Klaus Wölfling, Marc N. Potenza\n"
            "Department of Psychology, University of Example\n"
            "Article history\nReceived 29 April 2016\nAccepted 27 August 2016\n"
            "Keywords\nInternet addiction\nCue-reactivity\n"
            "a b s t r a c t\n"
            f"{abstract}\n"
            "© 2016 The Authors. Published by Elsevier Ltd. All rights reserved.\n"
            "1. Introduction\nThe article then discusses the theoretical background.\n"
        )

        self.assertEqual(Summarizer._abstract_section(text), abstract)

    def test_extracts_abstract_after_published_as_citation_on_same_line(self):
        abstract = (
            "This commentary reviews international evidence about a developing research area. "
            "The authors identify important studies omitted from a prior historical account and discuss their relevance. "
            "They also challenge unsupported claims and call for conclusions to be grounded in empirical evidence."
        )
        text = (
            "Published as: Example, A., Researcher, B., & Scholar, C. (2020). A commentary on research. "
            "Journal of Examples, 12, 193–195.  Abstract  "
            f"{abstract}"
        )

        self.assertEqual(Summarizer._abstract_section(text), abstract)

    def test_recovers_chinese_abstract_heading_split_across_lines(self):
        abstract = (
            "本研究通过访谈考察网络使用中的自我扩展，并据此编制测量工具。"
            "调查与实验结果进一步表明，网络身份会进入个体的自我加工和自我认知结构。"
        )
        text = f"博士学位论文\r\n题名\r\n摘\r\n\r\n要 ‘版面残留\ue5d2\ue5cf\r\n{abstract}\r\n关键词：网络；自我扩展\r\n正文\r\n"

        self.assertEqual(Summarizer._abstract_section(text), abstract)

    def test_long_text_fallback_does_not_rescan_growing_prefixes(self):
        title = "前页边界扫描测试题名"
        body = "This body paragraph has enough words to accumulate during scanning.\n" * 1200
        text = f"{title}\n{body}"

        with patch("researcher.summarize.summarizer.re.findall", wraps=re.findall) as findall:
            self.assertIsNone(Summarizer._unlabelled_text_front_page_abstract(text, title))

        scanned_lengths = [len(call.args[1]) for call in findall.call_args_list if len(call.args) > 1]
        self.assertTrue(scanned_lengths)
        self.assertLess(max(scanned_lengths), 512)

    def test_stops_before_elsevier_open_access_license_and_contents(self):
        text = (
            f"Abstract\n{self.ABSTRACT}\n"
            "©\n"
            "2016 The Authors. Published by Elsevier Ltd. This is an open access article under the CC BY-NC-ND\n"
            "license (http://creativecommons.org/licenses/by-nc-nd/4.0/).\n"
            "Contents\n1. Introduction\nThe article then discusses the theoretical background.\n"
        )

        self.assertEqual(Summarizer._abstract_section(text), self.ABSTRACT)

    def test_uses_last_title_when_a_running_title_precedes_the_article(self):
        title = "Social Networks, Support, and Integration"
        abstract = (
            "This article reviews theories and empirical studies of social relations in later life. "
            "The authors distinguish networks, support exchange, and integration, then examine their links to health and well-being. "
            "They discuss measurement limitations, reciprocity, gender differences, and family and friendship relations. "
            "The review concludes that relationships can support older adults but can also produce strain, and effects are bidirectional."
        )
        layout_text = f"""                                               SocialNetworks,Support,andIntegration 531

        Smith A, Jones B (1990) Social support and health in aging. Journal of Research 5: 20-30. Doe C (1995) The convoy model and well-being. Social Science 2: 50-60.
        Brown D, Green E (2001) Network relations among older people. Aging Review 8: 10-22. White F (2004) Support and care across the life span. Health Journal 11: 100-110.






         {title}
         T C Antonucci and H Akiyama, University of Michigan
         A M Sherman, Brandeis University
         {abstract}

Introduction This body paragraph begins after the abstract and continues with background literature, conceptual distinctions, and prior theoretical work in the field.
"""

        self.assertEqual(Summarizer._unlabelled_front_page_abstract(layout_text, title), abstract)

    def test_does_not_treat_a_glossary_as_an_unlabelled_abstract(self):
        title = "Social Networks, Support, and Integration"
        glossary_text = f"""{title}
T C Antonucci and H Akiyama, University of Michigan
A M Sherman, Brandeis University
& 2007 Elsevier Inc. All rights reserved.
Glossary
Buffering Effects of Social Support - Social support reduces the effects of stress, life events, or crises on individual health and well-being.
Convoy Model of Social Relations - This model describes how people influence each other over time and affect development and well-being.
Health Continuum - The framework describes the course from disease onset to recovery, rehabilitation, or death.
Reciprocity - Participants exchange support and resources over time.
Support Bank - People build reserves by providing more support than they receive.

Introduction
Social relations are a critical element in adaptation and well-being. This article provides an overview of theories, methods, and empirical evidence."""
        self.assertIsNone(Summarizer._unlabelled_text_front_page_abstract(glossary_text, title))

        layout_text = f"""                                               SocialNetworks,Support,andIntegration 531

        Smith A, Jones B (1990) Social support and health in aging. Journal of Research 5: 20-30. Doe C (1995) The convoy model and well-being. Social Science 2: 50-60.
        Brown D, Green E (2001) Network relations among older people. Aging Review 8: 10-22. White F (2004) Support and care across the life span. Health Journal 11: 100-110.






         {title}
         T C Antonucci and H Akiyama, University of Michigan
         A M Sherman, Brandeis University
         & 2007 Elsevier Inc. All rights reserved.

        Glossary
        Buffering Effects of Social Support - Social support reduces the effects of stress, life events, or crises on individual health and well-being.
        Convoy Model of Social Relations - This model describes how people influence each other over time and affect development and well-being.

        Introduction
        Social relations are a critical element in adaptation and well-being. This article provides an overview of theories, methods, and empirical evidence."""
        self.assertIsNone(Summarizer._unlabelled_front_page_abstract(layout_text, title))

    def test_extracts_kroger_layout_with_keywords_before_lowercase_abstract_label(self):
        abstract = (
            "The present study was designed to examine developmental patterns of identity status change through meta-analysis. "
            "Results from longitudinal studies showed progressive identity status changes were more common than regressive changes. "
            "Cross-sectional studies showed identity achievement rose over late adolescence and young adulthood."
        )
        text = (
            "Identity status change during adolescence and young adulthood: A meta-analysis\n"
            "Jane Kroger, Monica Martinussen, and James E. Marcia\n"
            "Keywords:\nIdentity status\nIdentity development\nYoung adulthood\n"
            f"abstract\n{abstract}\n"
            "/C2112009 The Association for Professionals in Services for Adolescents. Published by Elsevier\n"
            "Ltd. All rights reserved.\n"
            "Erikson described identity formation as a slow process of ego growth."
        )

        self.assertEqual(Summarizer._abstract_section(text), abstract)

    def test_extracts_kraut_unlabelled_abstract_before_interleaved_body_text(self):
        title = "Internet Paradox: A Social Technology That Reduces Social Involvement and Psychological Well-Being"
        abstract = (
            "The Internet could change the lives of average citizens as much as did the telephone in the early part of the "
            "20th century and television in the 1950s and 1960s. Researchers and social critics are debating whether the "
            "Internet is improving or harming participation in community life and social relationships. This research examined "
            "the social and psychological impact of the Internet on 169 people in 73 households during their first 1 to 2 years "
            "online. We used longitudinal data to examine the effects of the Internet on social involvement and psychological "
            "well-being. Greater Internet use was associated with declines in family communication, smaller social circles, and "
            "increases in depression and loneliness. These findings have implications for research, public policy, and technology design."
        )
        text = (
            f"{title}\nRobert Kraut, Michael Patterson, Vicki Lundmark, Sara Kiesler, and colleagues\n"
            "Carnegie Mellon University\n"
            f"{abstract}\n"
            "F ifteen years ago, computers were mainly the province of science, engineering, and business.\n"
            "Many scholars debated whether the Internet would improve or harm social life."
        )

        self.assertEqual(Summarizer._unlabelled_text_front_page_abstract(text, title), abstract)

    def test_skips_researchgate_author_metadata_before_labeled_abstract_text(self):
        title = "It’s About Time: How Integral Affect Increases Impatience"
        abstract = (
            "Affect is integral to most decisions involving temptation. This investigation uses a delay discounting task to test "
            "whether integral affect is related to impatient behavior. Across two studies, positive affect changed time perception. "
            "Participants judged future durations to be longer for options associated with high positive affect. The results suggest "
            "that time judgment may influence impatient choices without changing discounting itself."
        )
        text = (
            f"{title}\nCorinna Laube and Wouter van den Bos\n"
            "Max Planck Institute for Human Development, Berlin, Germany\n"
            f"{abstract}\n"
            "Keywords: delay discounting, integral affect, time perception, impatience\n"
            "Imagine the following scenario: You have an important exam coming up tomorrow."
        )

        self.assertEqual(Summarizer._unlabelled_text_front_page_abstract(text, title), abstract)


if __name__ == "__main__":
    unittest.main()
