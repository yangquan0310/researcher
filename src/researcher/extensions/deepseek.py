"""请求 DeepSeek 生成摘要，校验返回结构、语言和原文所支持的事实。"""

from __future__ import annotations

import json
import re
import unicodedata
import urllib.error
import urllib.request

from researcher._settings import DEFAULTS
from researcher.reading import quality
from researcher.transport import https_url, open_service


SUMMARY_TARGET_CHARS = 60
SUMMARY_MAX_CHARS = 80
SUMMARY_COMPRESSION_RETRIES = 3
SUMMARY_FINAL_COMPRESSION_RETRIES = 3
LANGUAGE_REPAIR_RETRIES = 2
LANGUAGE_FINAL_REPAIR_RETRIES = 1
TIME_QUANTITY_REPAIR_RETRIES = 2
TIME_QUANTITY_FINAL_REPAIR_RETRIES = 1
CAUSAL_LANGUAGE_REPAIR_RETRIES = 2
CAUSAL_LANGUAGE_FINAL_REPAIR_RETRIES = 1
JSON_RESPONSE_RETRIES = 2
ENGLISH_NUMBER_VALUES = {
    "zero": 0,
    "one": 1,
    "a": 1,
    "an": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
}
TIME_UNIT_SECONDS = {
    "second": 1,
    "seconds": 1,
    "sec": 1,
    "secs": 1,
    "秒": 1,
    "秒钟": 1,
    "minute": 60,
    "minutes": 60,
    "min": 60,
    "mins": 60,
    "分": 60,
    "分钟": 60,
    "hour": 3600,
    "hours": 3600,
    "h": 3600,
    "hr": 3600,
    "hrs": 3600,
    "小时": 3600,
    "钟头": 3600,
    "day": 86400,
    "days": 86400,
    "天": 86400,
    "日": 86400,
    "week": 604800,
    "weeks": 604800,
    "wk": 604800,
    "wks": 604800,
    "周": 604800,
    "星期": 604800,
    "礼拜": 604800,
    "month": 2592000,
    "months": 2592000,
    "个月": 2592000,
    "月": 2592000,
    "year": 31536000,
    "years": 31536000,
    "decade": 315360000,
    "decades": 315360000,
    "年": 31536000,
}

_SYSTEM_PROMPT = (
    "你是严谨的科研助手。只能依据提供的摘要文本，不得补充文本中没有的事实。"
    "摘要文本可能来自用户参数、Zotero 条目或 source raw PDF 中明确标记的摘要段。"
    "必须返回 JSON 对象，且仅含 one_sentence_summary 和 key_points。"
    f"one_sentence_summary 为中文 1-2 句，控制在 30-{SUMMARY_TARGET_CHARS} 字为宜，硬上限 {SUMMARY_MAX_CHARS} 字；key_points 为 3-7 条中文字符串。"
    "一句话总结只保留核心结论、必要对象和限定，不要罗列背景、方法、工具、全部变量或一般倡议。"
    "一句话总结必须突出摘要中最重要的结论或发现；实证研究如摘要包含结果，应优先概括主要结果及其含义，不能只复述研究主题、目的或比较设计。"
    "理论或方法论文应概括核心主张或贡献；摘要未提供结果时，不得推断或补造。"
    "说明性内容必须使用中文；只允许保留必要的人名、专名、模型名、缩写、标识符和紧邻中文‘范式/任务’的 oddball 方法标签，不得夹杂英文连接词、副词或解释性短语。"
    "必须保留原摘要的判断强度、范围、限定条件和不确定性；不得把‘关注不足’强化成‘严重缺乏’等更强结论。"
    "涉及中介分析时，必须保留原文检验的具体路径；不得把链式中介中的变量写成独立中介，除非摘要明确报告该变量的独立间接效应。摘要明确报告不显著的路径时必须保留该结果，不得从一般结论推断中介显著。"
    "若明确为横断面研究，只能表述关联或预测，不得写成因果效应。问卷调查或观察性证据默认只表述关联或预测；统计中介不自动代表因果机制。只有摘要明确提供足以支持因果解释的研究设计与证据时，才使用因果措辞。"
    "列举分类和数量时必须保留原摘要的类别名称与数量修饰范围；例如原文为‘研究工具共20种’时，不得概括为‘20种量表’，除非摘要明确说明这20种均为量表。不得从代表性例子推断总类别。"
    "不得将普通中文术语缩成非通用简称；例如 socio-cultural context 应完整译为‘社会文化情境’，不得写成‘社文背景’。"
    "精神分析结构模型术语须准确区分：id=本我、ego=自我、superego=超我；原文并列 ego and superego 时必须译为‘自我与超我’，不得混译为‘自我与本我’。"
    "领域构念须按原文语境准确翻译并保持一致；在社会评价语境中，assertiveness 应译为“主张性”，不得译为“自信”。"
    "统计方法术语 bootstrapping 必须译为“自助法”，不得保留英文词形。"
    "在 EEG 脑电语境中，若摘要将 tonic 与 phasic 并列描述 alpha/theta 功率变化，tonic 表示持续性变化，phasic 表示事件相关变化；tonic 不得误译为‘紧张性’。"
)


def _payload(abstract: str, model: str, settings: dict) -> dict:
    payload = {
        "model": model,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": f"请依据以下摘要文本返回 JSON：\n\n{abstract}"},
        ],
    }
    max_tokens = settings.get("max_tokens")
    if max_tokens is not None:
        try:
            max_tokens = int(max_tokens)
        except (TypeError, ValueError) as exc:
            raise RuntimeError("摘要生成预算无效；请在 config.json 的 summarize.max_tokens 中设置正整数。") from exc
        if max_tokens <= 0:
            raise RuntimeError("摘要生成预算无效；summarize.max_tokens 必须为正整数。")
        payload["max_tokens"] = max_tokens
    thinking_enabled = settings.get("thinking_enabled")
    if thinking_enabled is not None:
        if not isinstance(thinking_enabled, bool):
            raise RuntimeError("思考模式配置无效；summarize.thinking_enabled 必须为布尔值。")
        payload["thinking"] = {"type": "enabled" if thinking_enabled else "disabled"}
    return payload


def _completion(base_url: str, api_key: str, timeout: int, payload: dict) -> dict:
    request = urllib.request.Request(
        https_url(base_url, base=True) + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with open_service(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"摘要服务请求失败（HTTP {exc.code}）") from None
    except (OSError, ValueError):
        raise RuntimeError("摘要服务连接失败或响应格式错误") from None


class _RetryableJsonError(RuntimeError):
    """仅对模型输出不完整或格式不合格的候选重试。"""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


def parse_summary(raw: dict) -> tuple[str, list[str]]:
    """解析一次响应。明确拒绝与服务错误不能按空 JSON 重新提交。"""
    if not isinstance(raw, dict):
        raise RuntimeError("摘要服务连接失败或响应格式错误")
    # 服务拒绝时也可能附带候选。先检查状态，避免把拒绝误判成可重试的空输出。
    code = raw.get("code")
    failed = code is not None and str(code).strip().casefold() not in {"0", "200", "ok", "success"}
    message_only = code is None and not raw.get("choices") and "message" in raw
    if raw.get("error") is not None or failed or message_only:
        raise RuntimeError("摘要服务请求失败")
    choices = raw.get("choices") or [{}]
    if not isinstance(choices, list) or not isinstance(choices[0], dict):
        raise RuntimeError("摘要服务连接失败或响应格式错误")
    choice = choices[0]
    message = choice.get("message") or {}
    if not isinstance(message, dict):
        raise RuntimeError("摘要服务连接失败或响应格式错误")
    if message.get("refusal") or choice.get("finish_reason") not in (None, "stop", "length"):
        raise RuntimeError("摘要服务拒绝生成摘要")
    if choice.get("finish_reason") == "length":
        raise _RetryableJsonError("finish_reason=length", "DeepSeek returned finish_reason=length")
    content = message.get("content") or ""
    if not isinstance(content, str):
        raise RuntimeError("摘要服务连接失败或响应格式错误")
    if not content.strip():
        raise _RetryableJsonError("empty JSON content", "DeepSeek returned empty JSON content")
    try:
        result = json.loads(content)
    except json.JSONDecodeError as exc:
        raise _RetryableJsonError("invalid JSON content", "DeepSeek returned invalid JSON") from exc
    summary = result.get("one_sentence_summary") if isinstance(result, dict) else None
    points = result.get("key_points") if isinstance(result, dict) else None
    if (
        not isinstance(summary, str)
        or not summary.strip()
        or not isinstance(points, list)
        or not all(isinstance(point, str) and point.strip() for point in points)
    ):
        reason = "JSON does not match the required summary structure"
        raise _RetryableJsonError(reason, f"DeepSeek {reason}")
    return summary.strip(), [point.strip() for point in points]


def _request_summary(base_url: str, api_key: str, timeout: int, payload: dict) -> tuple[str, list[str]]:
    attempts = JSON_RESPONSE_RETRIES + 1
    request_payload = payload
    for attempt in range(attempts):
        raw = _completion(base_url, api_key, timeout, request_payload)
        try:
            return parse_summary(raw)
        except _RetryableJsonError as exc:
            last_error = exc.reason
            if attempt + 1 == attempts:
                break
            if last_error == "finish_reason=length":
                correction = "上一轮响应因输出长度限制被截断。请极简生成完整的 one_sentence_summary 和 key_points JSON，避免重复背景。"
            elif last_error == "empty JSON content":
                correction = "上一轮响应内容为空。请根据原始摘要重新生成，并只返回包含 one_sentence_summary 和 key_points 的 JSON 对象。"
            elif last_error == "invalid JSON content":
                correction = "上一轮响应不是语法有效的 JSON。请根据原始摘要重新生成完整 JSON 对象，不要添加 Markdown 代码围栏、解释文字或未转义换行。"
            else:
                correction = "上一轮 JSON 缺少必需字段或字段类型不正确。请根据原始摘要重新生成 JSON，one_sentence_summary 必须是非空字符串，key_points 必须是字符串数组。"
            request_payload = {
                **payload,
                "messages": [*payload["messages"], {"role": "user", "content": correction}],
            }
    raise RuntimeError(f"DeepSeek returned {last_error} after {attempts} attempts")


def _correct_eeg_tonic_phasic_translation(
    evidence: str, summary: str, points: list[str]
) -> tuple[str, list[str]]:
    lower_evidence = evidence.lower()
    has_eeg = re.search(r"\b(?:eeg|electroencephalograph\w*)\b", lower_evidence)
    has_band = re.search(r"\b(?:alpha|theta)\b", lower_evidence)
    has_tonic_phasic_pair = all(
        re.search(rf"\b{term}\b", lower_evidence) for term in ("tonic", "phasic")
    )
    if not (has_eeg and has_band and has_tonic_phasic_pair):
        return summary, points

    def correct(text: str) -> str:
        text = re.sub(
            r"紧张性(?=(?:升高|上升|增加|提高|下降|降低|减少))",
            "持续",
            text,
        )
        return re.sub(r"紧张性(?=(?:变化|改变|功率))", "持续性", text)

    return correct(summary), [correct(point) for point in points]


def _summary_character_count(summary: str) -> int:
    return sum(not character.isspace() for character in summary)


def _has_unsupported_time_quantities(evidence: str, values: list[str]) -> bool:
    evidence_quantities = _extract_time_quantities(evidence)
    output_quantities = set()
    for value in values:
        output_quantities.update(_extract_time_quantities(value))
    return bool(output_quantities - evidence_quantities)


def _has_unsupported_causal_language(evidence: str, values: list[str]) -> bool:
    observational_design = re.search(
        r"\b(?:cross[\s-]?sectional|observational|correlational)\s+(?:study|research|design|survey)\b|"
        r"\b(?:survey|questionnaire)[\s-]+(?:based|study|research|design)\b|"
        r"\b(?:conducted|administered|completed|distributed|collected)\s+"
        r"(?:a\s+|an\s+|the\s+)?(?:cross[\s-]?sectional\s+)?(?:survey|questionnaire)\b|"
        r"\b(?:survey|questionnaire)\s+(?:of|among|with)\s+"
        r"(?:\d+|participants|respondents|employees|students|patients|adults|workers)\b|"
        r"横断面(?:研究|调查)|观察性研究|相关性研究|问卷调查(?:研究|数据|样本)|调查问卷(?:研究|数据|样本)|"
        r"(?:采用|通过|实施)\S{0,12}(?:问卷|调查)(?:研究|收集|测量)?",
        evidence,
        re.IGNORECASE,
    )
    experimental_design = re.search(
        r"\b(?:randomi[sz]ed|experiment(?:al)?|intervention|controlled\s+trial|clinical\s+trial|manipulat(?:ed|ion))\b|随机(?:对照)?实验|干预研究|实验研究",
        evidence,
        re.IGNORECASE,
    )
    if not observational_design or experimental_design:
        return False

    causal_pattern = re.compile(
        r"导致|造成|促使|引发|降低|减少|提高|提升|改善|增加|增强|缓解|加剧|削弱|影响|促进|抑制|预防|保护|"
        r"\b(?:cause[sd]?|causal(?:ly)?|lead(?:s|ing)?\s+to|reduc(?:e|es|ed|ing)|decreas(?:e|es|ed|ing)|"
        r"increas(?:e|es|ed|ing)|improv(?:e|es|ed|ing)|alleviat(?:e|es|ed|ing)|mitigat(?:e|es|ed|ing)|"
        r"enhanc(?:e|es|ed|ing)|worsen(?:s|ed|ing)?|prevent(?:s|ed|ing)?|promot(?:e|es|ed|ing)|affect(?:s|ed|ing)?)\b",
        re.IGNORECASE,
    )
    non_causal_nouns = re.compile(
        r"(?:有效的|必要的|可行的)?预防(?:和|与|及)?(?:治疗)?(?:方案|措施|策略|方法|手段)"
    )
    return any(causal_pattern.search(non_causal_nouns.sub("", value)) for value in values)


def _normalize_observational_mediation_effects(
    evidence: str, summary: str, points: list[str]
) -> tuple[str, list[str]]:
    mediation_evidence = re.search(r"\bmediat(?:e|ed|es|ion|ing)\b|中介", evidence, re.IGNORECASE)
    observational_design = re.search(
        r"\b(?:cross[\s-]?sectional|observational|correlational)\s+(?:study|research|design|survey)\b|"
        r"横断面(?:研究|调查)|观察性研究|相关性研究|问卷调查(?:研究|数据|样本)|调查问卷(?:研究|数据|样本)",
        evidence,
        re.IGNORECASE,
    )
    if not mediation_evidence or not observational_design:
        return summary, points

    statistical_percentage = re.compile(
        r"间接影响的(?=\s*(?:(?:约|约为|接近|约占)\s*)?"
        r"(?:\d+(?:\.\d+)?\s*[％%]|[零一二两三四五六七八九十百]+分之[零一二两三四五六七八九十百]+))"
    )
    mediation_relation = re.compile(r"具有间接影响")
    return (
        mediation_relation.sub("存在模型间接关联", statistical_percentage.sub("间接关联的", summary)),
        [
            mediation_relation.sub("存在模型间接关联", statistical_percentage.sub("间接关联的", point))
            for point in points
        ],
    )


def _calendar_years(text: str) -> set[int]:
    calendar_year_pattern = re.compile(
        r"(?<!\d)(?P<marked>(?:1\d{3}|20\d{2}|21\d{2}))(?!\d)(?=\s*(?:年|years?\b))"
        r"|\b(?:in|from|since|during|published(?:\s+in)?|year\s*[:=]?|before|after|prior\s+to|following|around|by)\s*"
        r"(?:the\s+)?"
        r"(?P<contextual>(?:1\d{3}|20\d{2}|21\d{2}))(?!\d)",
        re.IGNORECASE,
    )
    calendar_years = {
        int(match.group("marked") or match.group("contextual"))
        for match in calendar_year_pattern.finditer(text)
    }
    citation_year_pattern = re.compile(
        r"\(\s*((?:1\d{3}|20\d{2}|21\d{2})(?:\s*[,;]\s*(?:1\d{3}|20\d{2}|21\d{2}))*)\s*\)"
    )
    for match in citation_year_pattern.finditer(text):
        calendar_years.update(
            int(year) for year in re.findall(r"(?:1\d{3}|20\d{2}|21\d{2})", match.group(1))
        )
    month_names = (
        r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
    )
    month_year_pattern = re.compile(
        rf"\b(?:{month_names})\.?\s+(?P<after>(?:1\d{{3}}|20\d{{2}}|21\d{{2}}))(?!\d)"
        rf"|\b(?P<before>(?:1\d{{3}}|20\d{{2}}|21\d{{2}}))(?!\d)\s+(?:{month_names})\.?\b",
        re.IGNORECASE,
    )
    calendar_years.update(
        int(match.group("after") or match.group("before"))
        for match in month_year_pattern.finditer(text)
    )
    calendar_year_range_pattern = re.compile(
        r"(?<!\d)(?P<start>(?:1\d{3}|20\d{2}|21\d{2}))\s*"
        r"(?:[-–—~]|至|到|to|through|and|or|或)\s*"
        r"(?P<end>(?:(?:1\d{3}|20\d{2}|21\d{2})|\d{2}))(?!\d)",
        re.IGNORECASE,
    )
    for match in calendar_year_range_pattern.finditer(text):
        start = int(match.group("start"))
        end_text = match.group("end")
        end = int(end_text) if len(end_text) == 4 else (start // 100) * 100 + int(end_text)
        if end < start and len(end_text) == 2:
            end += 100
        if start <= end and end - start <= 100:
            calendar_years.update(range(start, end + 1))
    return calendar_years


def _english_durations(text: str) -> set[int]:
    quantities = set()
    english_units = "|".join(
        sorted(
            (re.escape(unit) for unit in TIME_UNIT_SECONDS if unit.isascii()),
            key=len,
            reverse=True,
        )
    )
    english_numbers = "|".join(
        sorted((re.escape(number) for number in ENGLISH_NUMBER_VALUES), key=len, reverse=True)
    )
    english_amount = rf"(?:\d+(?:\.\d+)?|{english_numbers})"
    english_pattern = re.compile(
        rf"(?<![A-Za-z0-9])(?P<amount>{english_amount})\s*[- ]?\s*(?P<unit>{english_units})\b",
        re.IGNORECASE,
    )
    shared_english_unit_pattern = re.compile(
        rf"(?<![A-Za-z0-9])(?P<amounts>{english_amount}(?:\s*(?:,\s*(?:and\s*)?|\s+and\s+){english_amount})+)"
        rf"\s*[- ]?\s*(?P<unit>{english_units})\b",
        re.IGNORECASE,
    )
    for match in english_pattern.finditer(text):
        amount = _parse_quantity_number(match.group("amount"))
        unit = match.group("unit").casefold()
        if amount is not None:
            if unit in {"year", "years"} and 1000 <= amount <= 2199 and amount.is_integer():
                continue
            quantities.add(round(amount * TIME_UNIT_SECONDS[unit]))
    for match in shared_english_unit_pattern.finditer(text):
        unit = match.group("unit").casefold()
        for amount_text in re.finditer(english_amount, match.group("amounts"), re.IGNORECASE):
            amount = _parse_quantity_number(amount_text.group())
            if amount is not None:
                if unit in {"year", "years"} and 1000 <= amount <= 2199 and amount.is_integer():
                    continue
                quantities.add(round(amount * TIME_UNIT_SECONDS[unit]))
    for match in re.finditer(
        r"\b(?P<unit>second|minute|hour|day|week|month|year)\s+or\s+two\b",
        text,
        re.IGNORECASE,
    ):
        unit_seconds = TIME_UNIT_SECONDS[match.group("unit").casefold()]
        quantities.update((unit_seconds, 2 * unit_seconds))
    return quantities


def _chinese_durations(text: str) -> set[int]:
    quantities = set()
    chinese_pattern = re.compile(
        r"(?P<amount>\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百]+)\s*(?P<unit>秒钟|秒|分钟|分(?!别|之)|小时|钟头|天|日|星期|礼拜|周|个月|月|年(?!级|龄))"
    )
    score_context_pattern = re.compile(
        r"\b(?:HRSD|HAM-?D|CES-D|SDS|BDI)\b|量表|评分|分数|得分|severity\s+scores?",
        re.IGNORECASE,
    )
    duration_context_pattern = re.compile(
        r"持续|等待|等候|间隔|经过|历时|耗时|用时|时长|随访|期间|"
        r"\b(?:for|during|after|before|lasted|follow-up)\b",
        re.IGNORECASE,
    )
    calendar_month_spans = [
        match.span()
        for match in re.finditer(
            r"(?<!\d)(?:1\d{3}|20\d{2}|21\d{2})\s*年\s*(?:1[0-2]|0?[1-9])\s*月",
            text,
        )
    ]
    for match in chinese_pattern.finditer(text):
        if match.group("unit") == "分":
            sentence_start = max(
                (text.rfind(boundary, 0, match.start()) for boundary in "。！？；;!?"),
                default=-1,
            ) + 1
            sentence_ends = [
                position
                for boundary in "。！？；;!?"
                if (position := text.find(boundary, match.end())) >= 0
            ]
            sentence_end = min(sentence_ends, default=len(text))
            context_start = max(sentence_start, match.start() - 48)
            context_end = min(sentence_end, match.end() + 12)
            nearby_start = max(sentence_start, match.start() - 12)
            nearby_end = min(sentence_end, match.end() + 12)
            if (
                score_context_pattern.search(text[context_start:context_end])
                and not duration_context_pattern.search(text[nearby_start:nearby_end])
            ):
                continue
        if match.group("unit") == "月" and any(
            start <= match.start() and match.end() <= end
            for start, end in calendar_month_spans
        ):
            continue
        if re.fullmatch(r"[一两三四五六七八九]{2}", match.group("amount")):
            unit_seconds = TIME_UNIT_SECONDS[match.group("unit")]
            quantities.update(
                round(_parse_quantity_number(digit) * unit_seconds)
                for digit in match.group("amount")
            )
            continue
        amount = _parse_quantity_number(match.group("amount"))
        if match.group("unit") == "年" and amount is not None and 1000 <= amount <= 2199 and amount.is_integer():
            continue
        if amount is not None:
            quantities.add(round(amount * TIME_UNIT_SECONDS[match.group("unit")]))
    return quantities


def _extract_time_quantities(text: str) -> set[int]:
    # 年份记为负值，与用秒表示的时长区分。
    quantities = {-year for year in _calendar_years(text)}
    quantities.update(_english_durations(text))
    quantities.update(_chinese_durations(text))
    if re.search(r"\b(?:a|one|the\s+past|past|last|previous)\s+decade\b", text, re.IGNORECASE):
        quantities.add(10 * TIME_UNIT_SECONDS["year"])
    if re.search(r"\b(?:the\s+)?year\s+prior\b", text, re.IGNORECASE):
        quantities.add(TIME_UNIT_SECONDS["year"])
    if re.search(r"\bhalf(?:\s+an?)?[- ]hour\b|\bhalf\s+an?\s+hours?\b", text, re.IGNORECASE):
        quantities.add(1800)
    if "半小时" in text:
        quantities.add(1800)
    if "一刻钟" in text:
        quantities.add(900)
    return quantities


def _parse_quantity_number(value: str) -> float | None:
    try:
        return float(value)
    except ValueError:
        pass
    english_value = ENGLISH_NUMBER_VALUES.get(value.casefold())
    if english_value is not None:
        return float(english_value)

    digits = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}
    if not any(character in "十百" for character in value):
        try:
            return float("".join(str(digits[character]) for character in value))
        except KeyError:
            return None

    total = 0
    current = 0
    for character in value:
        if character in digits:
            current = digits[character]
        elif character == "十":
            total += (current or 1) * 10
            current = 0
        elif character == "百":
            total += (current or 1) * 100
            current = 0
        else:
            return None
    return float(total + current)


def _correct_superego_translation(evidence: str, summary: str, points: list[str]) -> tuple[str, list[str]]:
    if not re.search(r"\bego\s+and\s+(?:the\s+)?superego\b", evidence, re.IGNORECASE):
        return summary, points

    replacements = {
        "自我与本我": "自我与超我",
        "自我和本我": "自我和超我",
        "自我及本我": "自我及超我",
        "自我/本我": "自我/超我",
        "自我／本我": "自我／超我",
        "本我与自我": "超我与自我",
        "本我和自我": "超我和自我",
        "本我及自我": "超我及自我",
    }

    def correct(text: str) -> str:
        for incorrect, correct_term in replacements.items():
            text = text.replace(incorrect, correct_term)
        return text

    return correct(summary), [correct(point) for point in points]


def _translate_known_statistical_terms(summary: str, points: list[str]) -> tuple[str, list[str]]:
    def translate(text: str) -> str:
        text = re.sub(r"(?<![A-Za-z])bootstrapping(?![A-Za-z])", "自助法", text, flags=re.IGNORECASE)
        text = re.sub(
            r"(?<![A-Za-z])logistic\s+regression\s+model(?![A-Za-z])",
            "逻辑回归模型",
            text,
            flags=re.IGNORECASE,
        )
        return re.sub(
            r"(?<![A-Za-z])logistic(?:\s+regression)?\s*回归|(?<![A-Za-z])logistic\s+regression(?![A-Za-z])",
            "逻辑回归",
            text,
            flags=re.IGNORECASE,
        )

    return translate(summary), [translate(point) for point in points]


def _has_untranslated_english_prose(values: list[str]) -> bool:
    return bool(_untranslated_english_words(values))


def _without_domain_terms(values: list[str]) -> str:
    band_pattern = r"(?<![A-Za-z0-9])(?:alpha|beta|theta|delta)(?![A-Za-z0-9])"
    eeg_context_pattern = r"脑电|EEG|波段|频带|频段|频率|功率|振荡|节律"
    has_5httlpr_context = any(
        re.search(r"5[-‐‑‒–— ]?HTTLPR", value, flags=re.IGNORECASE)
        for value in values
    )
    normalized_values = []
    for value in values:
        has_chinese = bool(re.search(r"[\u4e00-\u9fff]", value))
        has_eeg_context = bool(re.search(eeg_context_pattern, value, flags=re.IGNORECASE))
        if has_chinese:
            value = re.sub(
                r"(?<![A-Za-z0-9])pre-potent\s+inhibition(?![A-Za-z0-9])|前\s*potent\s*抑制",
                " ",
                value,
                flags=re.IGNORECASE,
            )

            def is_genotype_label(match: re.Match[str]) -> bool:
                context = value[max(0, match.start() - 36):min(len(value), match.end() + 36)]
                return has_5httlpr_context and bool(re.search(
                    r"5[-‐‑‒–— ]?HTTLPR|基因型|等位基因|纯合|长等位|短等位|组|型",
                    context,
                    flags=re.IGNORECASE,
                ))

            value = re.sub(
                r"(?<![A-Za-z0-9])lala(?![A-Za-z0-9])",
                lambda match: " " if is_genotype_label(match) else match.group(),
                value,
                flags=re.IGNORECASE,
            )
        if has_chinese and has_eeg_context:
            value = re.sub(band_pattern, " ", value, flags=re.IGNORECASE)
        normalized_values.append(value)
    text = "\n".join(normalized_values)
    return text


def _without_identifiers(text: str) -> str:
    text = re.sub(r"(?:https?://|www\.)\S+", " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"(?<![A-Za-z0-9@])(?:[A-Za-z0-9-]+\.)+(?:com|org|net|edu|gov|io|co|uk|cn|de|fr|jp|au|ca|info|biz|app|dev)(?:/\S*)?",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"(?<![A-Za-z0-9])\[18F\]\s*fallypride(?![A-Za-z0-9])", " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"(?<![A-Za-z0-9])new\s+liberalism(?![A-Za-z0-9])|(?<![A-Za-z0-9])neoliberalism(?![A-Za-z0-9])",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"(?<![A-Za-z0-9])SCD[- ]plus(?![A-Za-z0-9])", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<![A-Za-z0-9])rstan(?![A-Za-z0-9])", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<![A-Za-z0-9])n\s*[-‐‑‒–—]?\s*back(?![A-Za-z])", " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"(?<![A-Za-z])(?:go/no-go|no-go|go)(?=\s*[\u4e00-\u9fff])",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"(?<![A-Za-z0-9])oddball(?![A-Za-z0-9])(?=\s*(?:范式|任务))",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"(?<![A-Za-z0-9])(?:lavaan|Mplus|MNE[- ]Python|NumPy|SciPy|matplotlib|Mayavi|Nibabel)(?![A-Za-z0-9])",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9._+-]*(?=\s*(?:算法|模型|软件包|程序包|工具包|包|库))",
        " ",
        text,
    )
    return text


def _untranslated_english_words(values: list[str]) -> list[str]:
    text = _without_identifiers(_without_domain_terms(values))
    words = []
    for match in re.finditer(r"(?<![A-Za-z])[a-z][a-z'-]{2,}(?![A-Za-z])", text):
        starts_inside_latin_word = (
            match.start() > 0 and _is_unicode_latin_letter(text[match.start() - 1])
        )
        ends_inside_latin_word = (
            match.end() < len(text) and _is_unicode_latin_letter(text[match.end()])
        )
        if not starts_inside_latin_word and not ends_inside_latin_word:
            words.append(match.group())
    return list(dict.fromkeys(
        word.casefold() for word in words if word.casefold() not in quality.ENGLISH_NAME_PARTICLES
    ))


def _is_unicode_latin_letter(character: str) -> bool:
    return character.isalpha() and "LATIN" in unicodedata.name(character, "")


_LANGUAGE_REPAIRS = (
    ("只把 JSON 中夹杂的普通英文行文改为中文；保留人名、专名、模型名、缩写、数字和全部事实。",) * LANGUAGE_REPAIR_RETRIES
    + ("这是最后一次语言修正。逐项检查 one_sentence_summary 和 key_points，把所有普通英文句子及解释性短语译为自然中文；只保留确有必要的人名、专名、模型名、缩写、方法标签和标识符。不得改变事实、结论、范围、数字或要点数量，也不得增加内容。",) * LANGUAGE_FINAL_REPAIR_RETRIES
)
_TIME_QUANTITY_REPAIRS = (
    ("核对 one_sentence_summary 和 key_points 中每个明确的时长数值与原始摘要。只保留原摘要支持的数值及等值单位换算；不得把分钟改成小时、改变干预周期或凭常识补数值。",) * TIME_QUANTITY_REPAIR_RETRIES
    + ("这是最后一次时长事实修正。逐项对照原始摘要，纠正所有不受支持或换算错误的时长数值；例如 30 minutes 只能写作 30 分钟，不能改成 4 小时。无法从摘要确认的时长应删除，不得猜测。",) * TIME_QUANTITY_FINAL_REPAIR_RETRIES
)
_CAUSAL_LANGUAGE_REPAIRS = (
    ("原始摘要属于问卷调查、观察性、相关性或横断面证据。将 one_sentence_summary 和 key_points 中的导致、降低、改善等因果措辞改为关联或预测表述；统计中介只描述为模型中的间接路径，不表述为因果机制。保留原文报告的路径与显著性，不改变其他事实。",) * CAUSAL_LANGUAGE_REPAIR_RETRIES
    + ("这是最后一次因果边界修正。即使原摘要作者使用降低、减少、改善或影响等因果措辞，问卷调查/横断面设计本身不支持因果结论。必须将‘X降低Y’改为‘X与较低Y相关’，将‘X影响Y’改为‘X与Y相关/预测Y’；统计中介只称为模型中的间接关联路径。保留实际报告的显著性和路径结构，不添加事实。",) * CAUSAL_LANGUAGE_FINAL_REPAIR_RETRIES
)
_COMPRESSION_REPAIRS = (
    (f"重新组织 one_sentence_summary，目标不超过 {SUMMARY_TARGET_CHARS} 个非空白字符，绝对不得超过 {SUMMARY_MAX_CHARS} 个；每个汉字、字母、数字和标点各计 1 个字符。优先保留核心结论和必要限定，删除背景、设计细节、工具及一般倡议；不得直接截断或加入摘要没有的内容。",) * SUMMARY_COMPRESSION_RETRIES
    + (f"这是最终压缩：将 one_sentence_summary 改写为尽可能简洁的单句，目标不超过 35 个非空白字符且绝对不得超过 {SUMMARY_MAX_CHARS} 个。只保留核心结论、必要对象与不可省略的限定；可删除次要结论、背景、方法和一般倡议。输出前逐字检查字符数，超过目标就继续缩短。不得逐项复述摘要、直接截断或加入新事实。",) * SUMMARY_FINAL_COMPRESSION_RETRIES
)


def _corrections(
    abstract: str, summary: str, points: list[str], attempts: dict[str, int],
) -> list[str]:
    """每类问题独立计次，同一轮一起修正。"""
    values = [summary, *points]
    corrections = []

    def add(problem: str, prompts: tuple[str, ...]) -> None:
        attempt = attempts.get(problem, 0)
        if attempt < len(prompts):
            corrections.append(prompts[attempt])
            attempts[problem] = attempt + 1

    if _has_untranslated_english_prose(values):
        add("language", _LANGUAGE_REPAIRS)
    if _has_unsupported_time_quantities(abstract, values):
        add("time", _TIME_QUANTITY_REPAIRS)
    if _has_unsupported_causal_language(abstract, values):
        add("causal", _CAUSAL_LANGUAGE_REPAIRS)
    if _summary_character_count(summary) > SUMMARY_MAX_CHARS:
        add("length", _COMPRESSION_REPAIRS)
    return corrections


def _final_corrections(abstract: str, values: list[str]) -> list[str]:
    corrections = []
    if _has_untranslated_english_prose(values):
        corrections.append("只把普通英文行文译成自然中文，不改变事实、结论或数字；必要专名和缩写可保留。")
    if _has_unsupported_time_quantities(abstract, values):
        corrections.append("逐项核对摘要里的明确时长，修正所有摘要不支持的数值和单位换算；无法确认的时长应删除，不得猜测。")
    return corrections


def _summary_json(summary: str, points: list[str]) -> str:
    return json.dumps({"one_sentence_summary": summary, "key_points": points}, ensure_ascii=False)


def _repair_messages(
    abstract: str, summary: str, points: list[str], corrections: list[str], *, final: bool = False,
) -> list[dict]:
    if final:
        instruction = "这是最后一次字段级纠错，只允许翻译或纠正有原摘要依据的时长；不得增加、删改其他事实。"
        request = "请只按以下要求修正现有 JSON，并只返回规定结构的 JSON：\n- "
        separator = "\n\n待修正 JSON：\n"
    else:
        instruction = "这次是输出修正：只修正用户指出的具体问题；若涉及观察性研究的因果边界，可按证据降低结论强度；其他事实、数值、路径和显著性保持不变。"
        request = "请按要求修正下列 JSON，仍只返回规定结构的 JSON，不要解释：\n- "
        separator = "\n\n"
    user = (
        request + "\n- ".join(corrections)
        + "\n\n原始摘要（唯一事实依据）：\n" + abstract
        + separator + _summary_json(summary, points)
    )
    return [{"role": "system", "content": _SYSTEM_PROMPT + instruction}, {"role": "user", "content": user}]


def _translation_messages(summary: str, points: list[str]) -> list[dict]:
    instruction = (
        "你是中文学术文本编辑。只将输入 JSON 中普通英文解释性文字译为自然中文；"
        "不得改变、删除或增加事实、数字、限定条件及要点数量。"
        "人名、专名、标题、量表、软件、模型名、缩写和标识符可保留。"
        "必须仅返回字段结构不变的 JSON。"
    )
    user = "仅进行语言转换，不重做摘要、不补充原文未出现的信息：\n" + _summary_json(summary, points)
    return [{"role": "system", "content": instruction}, {"role": "user", "content": user}]


def _validate(abstract: str, summary: str, points: list[str]) -> None:
    if _has_untranslated_english_prose([summary, *points]):
        detected_words = _untranslated_english_words([summary, *points])[:12]
        raise RuntimeError(
            "DeepSeek summary still contains untranslated English prose after two regular, one final, one evidence-grounded, and one translation-only language retry; detected words: "
            + ", ".join(detected_words)
        )
    if _has_unsupported_time_quantities(abstract, [summary, *points]):
        raise RuntimeError(
            "DeepSeek summary contains unsupported time quantities after two regular and one final evidence-grounded repair"
        )
    if _has_unsupported_causal_language(abstract, [summary, *points]):
        raise RuntimeError(
            "DeepSeek summary contains causal wording unsupported by observational evidence after two regular and one final evidence-grounded repair"
        )
    if _summary_character_count(summary) > SUMMARY_MAX_CHARS:
        last_count = _summary_character_count(summary)
        raise RuntimeError(
            f"DeepSeek one_sentence_summary still exceeds {SUMMARY_MAX_CHARS} characters after "
            f"{SUMMARY_COMPRESSION_RETRIES} regular and {SUMMARY_FINAL_COMPRESSION_RETRIES} final "
            f"compression retries (last candidate: {last_count} characters)"
        )


def generate(abstract: str, settings: dict) -> dict:
    """按配置生成摘要。只有输出校验失败时，才在相应次数内请求修正。"""
    api_key = str(settings.get("api_key") or "").strip()
    if not api_key or api_key.startswith("${"):
        raise RuntimeError("未检测到摘要服务 API key；请配置 SUMMARIZE_API_KEY。")
    model = str(settings.get("model") or "").strip()
    if not model:
        raise RuntimeError("摘要模型未配置；请在 config.json 的 summarize.model 中设置模型名称。")

    base_url = str(settings.get("api_base", DEFAULTS["summarize"]["api_base"])).rstrip("/")
    payload = _payload(abstract, model, settings)
    timeout = int(settings.get("timeout", DEFAULTS["summarize"]["timeout"]))

    def candidate(messages: list[dict]) -> tuple[str, list[str]]:
        summary, points = _request_summary(base_url, api_key, timeout, {**payload, "messages": messages})
        summary, points = _normalize_observational_mediation_effects(abstract, summary, points)
        return _translate_known_statistical_terms(summary, points)

    summary, points = candidate(payload["messages"])
    attempts = {}
    while corrections := _corrections(abstract, summary, points, attempts):
        summary, points = candidate(_repair_messages(abstract, summary, points, corrections))
    if final := _final_corrections(abstract, [summary, *points]):
        summary, points = candidate(_repair_messages(abstract, summary, points, final, final=True))
    if _has_untranslated_english_prose([summary, *points]):
        summary, points = candidate(_translation_messages(summary, points))

    _validate(abstract, summary, points)
    summary, points = _correct_eeg_tonic_phasic_translation(abstract, summary, points)
    summary, points = _correct_superego_translation(abstract, summary, points)
    return {"one_sentence_summary": summary, "key_points": [point.strip() for point in points][:7]}
