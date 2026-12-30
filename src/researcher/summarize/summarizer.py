"""summarizer.py - 从 Zotero 条目生成可追溯的结构化单篇摘要。"""

from __future__ import annotations

import json
import os
import re
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from researcher.utils import WIKI_REPORTS, WIKI_SOURCES, config, frontmatter
from researcher.manage import WikiSourceManager


class Summarizer:
    """读取 Zotero 条目，并以 DeepSeek 生成 source 页面所需的结构化摘要。"""

    PDF_ABSTRACT_SCAN_PAGES = 12
    TEXT_ABSTRACT_SCAN_CHARS = 1_000_000
    XML_ABSTRACT_MAX_BYTES = 10 * 1024 * 1024
    BRIEF_ZOTERO_ABSTRACT_MAX_CHARS = 180
    RICHER_SOURCE_ABSTRACT_MIN_CHARS = 160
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
    ENGLISH_NAME_PARTICLES = {"al", "da", "de", "del", "den", "der", "di", "du", "la", "le", "van", "von"}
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

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or config()
        wiki_root = self.cfg.get("manage", self.cfg).get("wiki_root")
        if not wiki_root or str(wiki_root).startswith("${"):
            self.sources_dir = WIKI_SOURCES
            self.reports_dir = WIKI_REPORTS
        else:
            root = Path(wiki_root).expanduser()
            self.sources_dir = root / "sources"
            self.reports_dir = root / "reports"

    @staticmethod
    def _authors(creators: list[dict]) -> list[str]:
        """将 Zotero creators 转为 source 页题录使用的稳定显示格式。"""
        authors = []
        for creator in creators:
            if not isinstance(creator, dict) or creator.get("creatorType") != "author":
                continue
            authors.extend(Summarizer._creator_author_names(creator))
        return authors

    @staticmethod
    def _creator_author_names(creator: dict) -> list[str]:
        """修复单个 Zotero creator 中显式合并的两位作者姓名。"""
        given = str(creator.get("firstName") or "").strip()
        family = str(creator.get("lastName") or "").strip()
        if family and given.count(",") == 1:
            first_given, second_given = (part.strip() for part in given.split(",", 1))
            first_parts = first_given.split()
            second_parts = second_given.split()
            if len(first_parts) >= 2 and 1 <= len(second_parts) <= 3:
                first_family = first_parts[-1]
                first_name = ", ".join((first_family, " ".join(first_parts[:-1])))
                second_name = ", ".join((family, second_given))
                return [first_name, second_name]
        name = Summarizer._creator_name(creator)
        return [name] if name else []

    @staticmethod
    def _creator_name(creator: dict) -> str:
        name = str(creator.get("name") or "").strip()
        if name:
            return name
        family = str(creator.get("lastName") or "").strip()
        given = str(creator.get("firstName") or "").strip()
        return ", ".join(part for part in (family, given) if part)

    @staticmethod
    def _other_contributors(creators: list[dict]) -> list[dict[str, str]]:
        result = []
        for creator in creators:
            if not isinstance(creator, dict) or creator.get("creatorType") == "author":
                continue
            name = Summarizer._creator_name(creator)
            if name:
                result.append({"role": str(creator.get("creatorType") or "contributor"), "name": name})
        return result

    @staticmethod
    def _year(value: object) -> str | None:
        match = re.search(r"(?:18|19|20)\d{2}", str(value or ""))
        return match.group(0) if match else None

    @staticmethod
    def _source_type(item_type: str, title: str = "", abstract: str = "") -> str | None:
        mapping = {
            "journalArticle": "paper",
            "conferencePaper": "paper",
            "book": "book",
            "bookSection": "book-chapter",
            "preprint": "preprint",
            "manuscript": "preprint",
            "report": "report",
            "thesis": "thesis",
        }
        source_type = mapping.get(item_type)
        if source_type is None:
            return None
        if item_type != "journalArticle":
            return source_type

        normalize = lambda value: re.sub(r"[‐‑‒–—−]", "-", str(value or "").casefold())
        title_text = normalize(title)
        abstract_text = normalize(abstract)
        combined = f"{title_text}\n{abstract_text}"
        if re.search(r"\bmeta[- ]anal(?:ysis|yses|ytic|ytical)\b|荟萃分析|元分析", combined):
            return "meta-analysis"
        if re.search(r"\breview\b|综述", title_text) or re.search(
            r"\b(systematic|scoping|narrative|literature) review\b|\breview article\b|系统综述|范围综述|叙述性综述",
            abstract_text,
        ):
            return "review"
        return source_type

    @staticmethod
    def _source_id(item_key: str, title: str) -> str:
        """生成无需写盘即可预览的 source ID；非拉丁题名回退到 item key。"""
        title_slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48]
        suffix = title_slug or item_key.lower()
        return f"source.zotero-{item_key.lower()}-{suffix}" if title_slug else f"source.zotero-{suffix}"

    @staticmethod
    def _safe_bibliography_url(value: object) -> str | None:
        """移除题录 URL 中的认证信息，避免将短期访问凭据返回给调用方。"""
        raw = str(value or "").strip()
        if not raw:
            return None
        try:
            parsed = urlsplit(raw)
        except ValueError:
            return None

        netloc = parsed.netloc.rsplit("@", 1)[-1]
        signature_keys = {
            "signature", "sig", "awsaccesskeyid", "xamzsignature", "xamzcredential",
            "xamzalgorithm", "xamzdate", "xamzexpires", "xamzsignedheaders",
            "xgoogsignature", "xgoogcredential", "xgoogdate", "xgoogexpires",
            "xgoogsignedheaders", "googleaccessid",
        }
        credential_keys = {
            "accesstoken", "auth", "authorization", "bearer", "clientsecret",
            "credential", "password", "passwd", "secret", "token", "apikey",
            "xamzsecuritytoken",
        }
        query_parts = parsed.query.split("&") if parsed.query else []
        normalized_keys = [
            re.sub(r"[^a-z0-9]", "", unquote_plus(part.partition("=")[0]).casefold())
            for part in query_parts
        ]
        if any(key in signature_keys for key in normalized_keys):
            query = ""
        else:
            query = "&".join(
                part for part, key in zip(query_parts, normalized_keys)
                if key not in credential_keys
            )

        fragment = parsed.fragment
        normalized_fragment = re.sub(r"[^a-z0-9]", "", unquote_plus(fragment).casefold())
        if any(key in normalized_fragment for key in credential_keys | signature_keys):
            fragment = ""
        return urlunsplit((parsed.scheme, netloc, parsed.path, query, fragment))

    def _bibliography(self, item: dict) -> dict:
        data = item.get("data") or {}
        identifiers = item.get("identifiers") or {}
        venue = (
            data.get("publicationTitle")
            or data.get("conferenceName")
            or data.get("bookTitle")
            or data.get("university")
            or data.get("publisher")
            or None
        )
        return {
            "title": str(data.get("title") or item.get("title") or "").strip() or None,
            "authors": self._authors(data.get("creators") or []),
            "other_contributors": self._other_contributors(data.get("creators") or []),
            "year": self._year(data.get("date")),
            "venue": str(venue).strip() if venue else None,
            "volume": str(data.get("volume") or "").strip() or None,
            "issue": str(data.get("issue") or "").strip() or None,
            "pages": str(data.get("pages") or "").strip() or None,
            "doi": identifiers.get("doi") or None,
            "isbn": str(data.get("ISBN") or identifiers.get("isbn") or "").strip() or None,
            "arxiv": identifiers.get("arxiv") or None,
            "pmid": identifiers.get("pmid") or None,
            "url": self._safe_bibliography_url(data.get("url")),
            "thesis_type": str(data.get("thesisType") or "").strip() or None,
            "zotero_item_key": item.get("key") or None,
            "zotero_citekey": item.get("citekey") or None,
            "zotero_item_type": data.get("itemType") or None,
        }

    def _yaml(
        self,
        item: dict,
        bibliography: dict,
        attachment: dict | None,
        abstract: str = "",
    ) -> dict:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        item_type = str(bibliography["zotero_item_type"] or "")
        source_type = self._source_type(item_type, bibliography.get("title") or "", abstract)
        item_key = str(item.get("key") or "")
        existing = self._existing_source_metadata(item_key)
        existing_type = self._existing_source_type(item_key, item_type)
        if existing_type:
            source_type = existing_type
        yaml_data = {
            "title": bibliography["title"],
            "pageType": "source",
            "id": existing.get("id") or self._source_id(item_key, bibliography["title"] or ""),
            "createdAt": existing.get("createdAt") or now,
            "updatedAt": now,
            "zotero_item_key": item_key,
            "zotero_type": source_type,
        }
        reserved = {
            "title", "pageType", "id", "createdAt", "updatedAt", "zotero_item_key",
            "zotero_type", "raw_path", "zotero_citekey", "aliases",
            "zotero_attachment_key", "sourceIds",
        }
        raw_path = self._valid_raw_path(existing.get("raw_path"))
        if raw_path:
            yaml_data["raw_path"] = raw_path
        yaml_data.update({key: value for key, value in existing.items() if key not in reserved})
        citekey = bibliography["zotero_citekey"] or existing.get("zotero_citekey")
        if citekey:
            yaml_data["zotero_citekey"] = citekey
        aliases = existing.get("aliases")
        aliases = list(aliases) if isinstance(aliases, list) else ([aliases] if aliases else [])
        title = bibliography["title"]
        if title and title not in aliases:
            aliases.append(title)
        if aliases:
            yaml_data["aliases"] = aliases
        if attachment:
            yaml_data["zotero_attachment_key"] = attachment.get("key")
        return yaml_data

    def _existing_source_metadata(self, item_key: str) -> dict:
        if not item_key or not self.sources_dir.exists():
            return {}

        matches = []
        for path in self.sources_dir.rglob("*.md"):
            if path.name.startswith("_"):
                continue
            metadata, _ = frontmatter(path.read_text(encoding="utf-8"))
            if str(metadata.get("zotero_item_key") or "").upper() == item_key.upper():
                matches.append(metadata)
        return matches[0] if len(matches) == 1 else {}

    @staticmethod
    def _valid_raw_path(value: object) -> str | None:
        raw_path = str(value or "").strip()
        path = Path(raw_path)
        if not raw_path or path.is_absolute() or ".." in path.parts:
            return None
        return path.as_posix()

    def _existing_source_raw_path(self, item_key: str) -> str | None:
        return self._valid_raw_path(self._existing_source_metadata(item_key).get("raw_path"))

    def _existing_source_type(self, item_key: str, item_type: str) -> str | None:
        allowed = {
            "journalArticle": {"paper", "review", "meta-analysis"},
            "report": {"report", "lecture-notes"},
            "manuscript": {"paper", "review", "meta-analysis", "preprint", "lecture-notes", "report", "thesis"},
        }.get(item_type, set())
        if not item_key or not allowed:
            return None
        value = str(self._existing_source_metadata(item_key).get("zotero_type") or "").strip()
        return value if value in allowed else None

    def _call_deepseek(self, abstract: str) -> dict:
        settings = self.cfg.get("summarize") or self.cfg.get("deepseek") or {}
        api_key = str(settings.get("api_key") or os.environ.get("SUMMARIZE_API_KEY") or "").strip()
        if not api_key or api_key.startswith("${"):
            raise RuntimeError("未检测到摘要服务 API key；请配置 SUMMARIZE_API_KEY。")
        model = str(settings.get("model") or "").strip()
        if not model:
            raise RuntimeError("摘要模型未配置；请在 config.json 的 summarize.model 中设置模型名称。")

        base_url = str(settings.get("api_base") or "https://api.deepseek.com").rstrip("/")
        system_prompt = (
            "你是严谨的科研助手。只能依据提供的摘要文本，不得补充文本中没有的事实。"
            "摘要文本可能来自用户参数、Zotero 条目或 source raw PDF 中明确标记的摘要段。"
            "必须返回 JSON 对象，且仅含 one_sentence_summary 和 key_points。"
            f"one_sentence_summary 为中文 1-2 句，控制在 30-{self.SUMMARY_TARGET_CHARS} 字为宜，硬上限 {self.SUMMARY_MAX_CHARS} 字；key_points 为 3-7 条中文字符串。"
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
        payload = {
            "model": model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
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
        timeout = int(settings.get("timeout") or 60)
        raw = self._deepseek_completion_with_json_retry(base_url, api_key, timeout, payload)
        summary, points = self._parse_deepseek_summary(raw)
        summary, points = self._normalize_observational_mediation_effects(abstract, summary, points)
        summary, points = self._translate_known_statistical_terms(summary, points)
        language_repair_attempts = 0
        final_language_repair_attempts = 0
        time_quantity_repair_attempts = 0
        final_time_quantity_repair_attempts = 0
        causal_language_repair_attempts = 0
        final_causal_language_repair_attempts = 0
        compression_repair_attempts = 0
        final_compression_attempts = 0
        while True:
            needs_language_repair = self._has_untranslated_english_prose([summary, *points])
            needs_time_quantity_repair = self._has_unsupported_time_quantities(abstract, [summary, *points])
            needs_causal_language_repair = self._has_unsupported_causal_language(abstract, [summary, *points])
            needs_compression = self._summary_character_count(summary) > self.SUMMARY_MAX_CHARS
            if (
                not needs_language_repair
                and not needs_time_quantity_repair
                and not needs_causal_language_repair
                and not needs_compression
            ):
                break

            corrections = []
            if needs_language_repair and language_repair_attempts < self.LANGUAGE_REPAIR_RETRIES:
                corrections.append(
                    "只把 JSON 中夹杂的普通英文行文改为中文；保留人名、专名、模型名、缩写、数字和全部事实。"
                )
            elif (
                needs_language_repair
                and final_language_repair_attempts < self.LANGUAGE_FINAL_REPAIR_RETRIES
            ):
                corrections.append(
                    "这是最后一次语言修正。逐项检查 one_sentence_summary 和 key_points，把所有普通英文句子及解释性短语译为自然中文；只保留确有必要的人名、专名、模型名、缩写、方法标签和标识符。不得改变事实、结论、范围、数字或要点数量，也不得增加内容。"
                )
            if (
                needs_time_quantity_repair
                and time_quantity_repair_attempts < self.TIME_QUANTITY_REPAIR_RETRIES
            ):
                corrections.append(
                    "核对 one_sentence_summary 和 key_points 中每个明确的时长数值与原始摘要。只保留原摘要支持的数值及等值单位换算；不得把分钟改成小时、改变干预周期或凭常识补数值。"
                )
            elif (
                needs_time_quantity_repair
                and final_time_quantity_repair_attempts < self.TIME_QUANTITY_FINAL_REPAIR_RETRIES
            ):
                corrections.append(
                    "这是最后一次时长事实修正。逐项对照原始摘要，纠正所有不受支持或换算错误的时长数值；例如 30 minutes 只能写作 30 分钟，不能改成 4 小时。无法从摘要确认的时长应删除，不得猜测。"
                )
            if (
                needs_causal_language_repair
                and causal_language_repair_attempts < self.CAUSAL_LANGUAGE_REPAIR_RETRIES
            ):
                corrections.append(
                    "原始摘要属于问卷调查、观察性、相关性或横断面证据。将 one_sentence_summary 和 key_points 中的导致、降低、改善等因果措辞改为关联或预测表述；统计中介只描述为模型中的间接路径，不表述为因果机制。保留原文报告的路径与显著性，不改变其他事实。"
                )
            elif (
                needs_causal_language_repair
                and final_causal_language_repair_attempts < self.CAUSAL_LANGUAGE_FINAL_REPAIR_RETRIES
            ):
                corrections.append(
                    "这是最后一次因果边界修正。即使原摘要作者使用降低、减少、改善或影响等因果措辞，问卷调查/横断面设计本身不支持因果结论。必须将‘X降低Y’改为‘X与较低Y相关’，将‘X影响Y’改为‘X与Y相关/预测Y’；统计中介只称为模型中的间接关联路径。保留实际报告的显著性和路径结构，不添加事实。"
                )
            if needs_compression and compression_repair_attempts < self.SUMMARY_COMPRESSION_RETRIES:
                corrections.append(
                    f"重新组织 one_sentence_summary，目标不超过 {self.SUMMARY_TARGET_CHARS} 个非空白字符，绝对不得超过 {self.SUMMARY_MAX_CHARS} 个；每个汉字、字母、数字和标点各计 1 个字符。优先保留核心结论和必要限定，删除背景、设计细节、工具及一般倡议；不得直接截断或加入摘要没有的内容。"
                )
            elif needs_compression and final_compression_attempts < self.SUMMARY_FINAL_COMPRESSION_RETRIES:
                corrections.append(
                    f"这是最终压缩：将 one_sentence_summary 改写为尽可能简洁的单句，目标不超过 35 个非空白字符且绝对不得超过 {self.SUMMARY_MAX_CHARS} 个。只保留核心结论、必要对象与不可省略的限定；可删除次要结论、背景、方法和一般倡议。输出前逐字检查字符数，超过目标就继续缩短。不得逐项复述摘要、直接截断或加入新事实。"
                )
            if not corrections:
                break
            repair_payload = dict(payload)
            repair_payload["messages"] = [
                {
                    "role": "system",
                    "content": system_prompt
                    + "这次是输出修正：只修正用户指出的具体问题；若涉及观察性研究的因果边界，可按证据降低结论强度；其他事实、数值、路径和显著性保持不变。",
                },
                {
                    "role": "user",
                    "content": (
                        "请按要求修正下列 JSON，仍只返回规定结构的 JSON，不要解释：\n- "
                        + "\n- ".join(corrections)
                        + "\n\n原始摘要（唯一事实依据）：\n"
                        + abstract
                        + "\n\n"
                        + json.dumps({"one_sentence_summary": summary, "key_points": points}, ensure_ascii=False)
                    ),
                },
            ]
            raw = self._deepseek_completion_with_json_retry(base_url, api_key, timeout, repair_payload)
            summary, points = self._parse_deepseek_summary(raw)
            summary, points = self._normalize_observational_mediation_effects(abstract, summary, points)
            summary, points = self._translate_known_statistical_terms(summary, points)
            if needs_language_repair and language_repair_attempts < self.LANGUAGE_REPAIR_RETRIES:
                language_repair_attempts += 1
            elif needs_language_repair and final_language_repair_attempts < self.LANGUAGE_FINAL_REPAIR_RETRIES:
                final_language_repair_attempts += 1
            if needs_time_quantity_repair:
                if time_quantity_repair_attempts < self.TIME_QUANTITY_REPAIR_RETRIES:
                    time_quantity_repair_attempts += 1
                elif final_time_quantity_repair_attempts < self.TIME_QUANTITY_FINAL_REPAIR_RETRIES:
                    final_time_quantity_repair_attempts += 1
            if needs_causal_language_repair:
                if causal_language_repair_attempts < self.CAUSAL_LANGUAGE_REPAIR_RETRIES:
                    causal_language_repair_attempts += 1
                elif final_causal_language_repair_attempts < self.CAUSAL_LANGUAGE_FINAL_REPAIR_RETRIES:
                    final_causal_language_repair_attempts += 1
            if needs_compression:
                if compression_repair_attempts < self.SUMMARY_COMPRESSION_RETRIES:
                    compression_repair_attempts += 1
                elif final_compression_attempts < self.SUMMARY_FINAL_COMPRESSION_RETRIES:
                    final_compression_attempts += 1
        has_untranslated_english = self._has_untranslated_english_prose([summary, *points])
        has_unsupported_time_quantities = self._has_unsupported_time_quantities(abstract, [summary, *points])
        if has_untranslated_english or has_unsupported_time_quantities:
            final_corrections = []
            if has_untranslated_english:
                final_corrections.append(
                    "只把普通英文行文译成自然中文，不改变事实、结论或数字；必要专名和缩写可保留。"
                )
            if has_unsupported_time_quantities:
                final_corrections.append(
                    "逐项核对摘要里的明确时长，修正所有摘要不支持的数值和单位换算；无法确认的时长应删除，不得猜测。"
                )
            final_payload = dict(payload)
            final_payload["messages"] = [
                {
                    "role": "system",
                    "content": system_prompt + "这是最后一次字段级纠错，只允许翻译或纠正有原摘要依据的时长；不得增加、删改其他事实。",
                },
                {
                    "role": "user",
                    "content": (
                        "请只按以下要求修正现有 JSON，并只返回规定结构的 JSON：\n- "
                        + "\n- ".join(final_corrections)
                        + "\n\n原始摘要（唯一事实依据）：\n"
                        + abstract
                        + "\n\n待修正 JSON：\n"
                        + json.dumps({"one_sentence_summary": summary, "key_points": points}, ensure_ascii=False)
                    ),
                },
            ]
            raw = self._deepseek_completion_with_json_retry(base_url, api_key, timeout, final_payload)
            summary, points = self._parse_deepseek_summary(raw)
            summary, points = self._normalize_observational_mediation_effects(abstract, summary, points)
            summary, points = self._translate_known_statistical_terms(summary, points)

        if self._has_untranslated_english_prose([summary, *points]):
            translation_payload = dict(payload)
            translation_payload["messages"] = [
                {
                    "role": "system",
                    "content": (
                        "你是中文学术文本编辑。只将输入 JSON 中普通英文解释性文字译为自然中文；"
                        "不得改变、删除或增加事实、数字、限定条件及要点数量。"
                        "人名、专名、标题、量表、软件、模型名、缩写和标识符可保留。"
                        "必须仅返回字段结构不变的 JSON。"
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        "仅进行语言转换，不重做摘要、不补充原文未出现的信息：\n"
                        + json.dumps({"one_sentence_summary": summary, "key_points": points}, ensure_ascii=False)
                    ),
                },
            ]
            raw = self._deepseek_completion_with_json_retry(base_url, api_key, timeout, translation_payload)
            summary, points = self._parse_deepseek_summary(raw)
            summary, points = self._normalize_observational_mediation_effects(abstract, summary, points)
            summary, points = self._translate_known_statistical_terms(summary, points)

        if self._has_untranslated_english_prose([summary, *points]):
            detected_words = self._untranslated_english_words([summary, *points])[:12]
            raise RuntimeError(
                "DeepSeek summary still contains untranslated English prose after two regular, one final, one evidence-grounded, and one translation-only language retry; detected words: "
                + ", ".join(detected_words)
            )
        if self._has_unsupported_time_quantities(abstract, [summary, *points]):
            raise RuntimeError(
                "DeepSeek summary contains unsupported time quantities after two regular and one final evidence-grounded repair"
            )
        if self._has_unsupported_causal_language(abstract, [summary, *points]):
            raise RuntimeError(
                "DeepSeek summary contains causal wording unsupported by observational evidence after two regular and one final evidence-grounded repair"
            )
        if self._summary_character_count(summary) > self.SUMMARY_MAX_CHARS:
            last_count = self._summary_character_count(summary)
            raise RuntimeError(
                f"DeepSeek one_sentence_summary still exceeds {self.SUMMARY_MAX_CHARS} characters after "
                f"{self.SUMMARY_COMPRESSION_RETRIES} regular and {self.SUMMARY_FINAL_COMPRESSION_RETRIES} final "
                f"compression retries (last candidate: {last_count} characters)"
            )
        summary, points = self._correct_eeg_tonic_phasic_translation(abstract, summary, points)
        summary, points = self._correct_superego_translation(abstract, summary, points)
        return {"one_sentence_summary": summary, "key_points": [point.strip() for point in points][:7]}

    @staticmethod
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

    @staticmethod
    def _summary_character_count(summary: str) -> int:
        return sum(not character.isspace() for character in summary)

    @classmethod
    def _has_unsupported_time_quantities(cls, evidence: str, values: list[str]) -> bool:
        evidence_quantities = cls._extract_time_quantities(evidence)
        output_quantities = set()
        for value in values:
            output_quantities.update(cls._extract_time_quantities(value))
        return bool(output_quantities - evidence_quantities)

    @classmethod
    def _has_unsupported_causal_language(cls, evidence: str, values: list[str]) -> bool:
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

    @staticmethod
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

    @classmethod
    def _extract_time_quantities(cls, text: str) -> set[int]:
        quantities = set()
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
        # Negative values keep calendar years distinct from durations stored in seconds.
        quantities.update(-year for year in calendar_years)
        if re.search(r"\b(?:a|one|the\s+past|past|last|previous)\s+decade\b", text, re.IGNORECASE):
            quantities.add(10 * cls.TIME_UNIT_SECONDS["year"])
        if re.search(r"\b(?:the\s+)?year\s+prior\b", text, re.IGNORECASE):
            quantities.add(cls.TIME_UNIT_SECONDS["year"])
        if re.search(r"\bhalf(?:\s+an?)?[- ]hour\b|\bhalf\s+an?\s+hours?\b", text, re.IGNORECASE):
            quantities.add(1800)
        if "半小时" in text:
            quantities.add(1800)
        if "一刻钟" in text:
            quantities.add(900)
        english_units = "|".join(
            sorted(
                (re.escape(unit) for unit in cls.TIME_UNIT_SECONDS if unit.isascii()),
                key=len,
                reverse=True,
            )
        )
        english_numbers = "|".join(
            sorted((re.escape(number) for number in cls.ENGLISH_NUMBER_VALUES), key=len, reverse=True)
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
            amount = cls._parse_quantity_number(match.group("amount"))
            unit = match.group("unit").casefold()
            if amount is not None:
                if unit in {"year", "years"} and 1000 <= amount <= 2199 and amount.is_integer():
                    continue
                quantities.add(round(amount * cls.TIME_UNIT_SECONDS[unit]))
        for match in shared_english_unit_pattern.finditer(text):
            unit = match.group("unit").casefold()
            for amount_text in re.finditer(english_amount, match.group("amounts"), re.IGNORECASE):
                amount = cls._parse_quantity_number(amount_text.group())
                if amount is not None:
                    if unit in {"year", "years"} and 1000 <= amount <= 2199 and amount.is_integer():
                        continue
                    quantities.add(round(amount * cls.TIME_UNIT_SECONDS[unit]))
        for match in re.finditer(
            r"\b(?P<unit>second|minute|hour|day|week|month|year)\s+or\s+two\b",
            text,
            re.IGNORECASE,
        ):
            unit_seconds = cls.TIME_UNIT_SECONDS[match.group("unit").casefold()]
            quantities.update((unit_seconds, 2 * unit_seconds))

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
                unit_seconds = cls.TIME_UNIT_SECONDS[match.group("unit")]
                quantities.update(
                    round(cls._parse_quantity_number(digit) * unit_seconds)
                    for digit in match.group("amount")
                )
                continue
            amount = cls._parse_quantity_number(match.group("amount"))
            if match.group("unit") == "年" and amount is not None and 1000 <= amount <= 2199 and amount.is_integer():
                continue
            if amount is not None:
                quantities.add(round(amount * cls.TIME_UNIT_SECONDS[match.group("unit")]))
        return quantities

    @classmethod
    def _parse_quantity_number(cls, value: str) -> float | None:
        try:
            return float(value)
        except ValueError:
            pass
        english_value = cls.ENGLISH_NUMBER_VALUES.get(value.casefold())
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

    @staticmethod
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

    @staticmethod
    def _deepseek_completion(base_url: str, api_key: str, timeout: int, payload: dict) -> dict:
        request = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"DeepSeek request failed: HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"DeepSeek request failed: {exc.reason}") from exc

    def _deepseek_completion_with_json_retry(
        self, base_url: str, api_key: str, timeout: int, payload: dict
    ) -> dict:
        attempts = self.JSON_RESPONSE_RETRIES + 1
        last_error = "empty JSON content"
        for attempt in range(attempts):
            request_payload = dict(payload)
            request_payload["messages"] = list(payload.get("messages") or [])
            if attempt:
                if last_error == "finish_reason=length":
                    correction = "上一轮响应因输出长度限制被截断。请极简生成完整的 one_sentence_summary 和 key_points JSON，避免重复背景。"
                elif last_error == "empty JSON content":
                    correction = "上一轮响应内容为空。请根据原始摘要重新生成，并只返回包含 one_sentence_summary 和 key_points 的 JSON 对象。"
                elif last_error == "invalid JSON content":
                    correction = "上一轮响应不是语法有效的 JSON。请根据原始摘要重新生成完整 JSON 对象，不要添加 Markdown 代码围栏、解释文字或未转义换行。"
                else:
                    correction = "上一轮 JSON 缺少必需字段或字段类型不正确。请根据原始摘要重新生成 JSON，one_sentence_summary 必须是非空字符串，key_points 必须是字符串数组。"
                request_payload["messages"].append({"role": "user", "content": correction})

            raw = self._deepseek_completion(base_url, api_key, timeout, request_payload)
            choice = (raw.get("choices") or [{}])[0]
            content = ((choice.get("message") or {}).get("content") or "")
            content = str(content).strip()
            if choice.get("finish_reason") == "length":
                last_error = "finish_reason=length"
            elif not content:
                last_error = "empty JSON content"
            else:
                try:
                    json.loads(content)
                except json.JSONDecodeError:
                    last_error = "invalid JSON content"
                else:
                    try:
                        self._parse_deepseek_summary(raw)
                    except RuntimeError:
                        last_error = "JSON does not match the required summary structure"
                    else:
                        return raw
        raise RuntimeError(f"DeepSeek returned {last_error} after {attempts} attempts")

    @staticmethod
    def _parse_deepseek_summary(raw: dict) -> tuple[str, list[str]]:
        content = (((raw.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        if not content:
            raise RuntimeError("DeepSeek returned empty JSON content")
        try:
            result = json.loads(content)
        except json.JSONDecodeError as exc:
            raise RuntimeError("DeepSeek returned invalid JSON") from exc
        if not isinstance(result, dict):
            raise RuntimeError("DeepSeek JSON does not match the required summary structure")
        summary = result.get("one_sentence_summary")
        points = result.get("key_points")
        if (
            not isinstance(summary, str)
            or not summary.strip()
            or not isinstance(points, list)
            or not all(isinstance(point, str) and point.strip() for point in points)
        ):
            raise RuntimeError("DeepSeek JSON does not match the required summary structure")
        return summary.strip(), [point.strip() for point in points]

    @staticmethod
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

    @classmethod
    def _has_untranslated_english_prose(cls, values: list[str]) -> bool:
        return bool(cls._untranslated_english_words(values))

    @classmethod
    def _untranslated_english_words(cls, values: list[str]) -> list[str]:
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
        words = []
        for match in re.finditer(r"(?<![A-Za-z])[a-z][a-z'-]{2,}(?![A-Za-z])", text):
            starts_inside_latin_word = (
                match.start() > 0 and cls._is_unicode_latin_letter(text[match.start() - 1])
            )
            ends_inside_latin_word = (
                match.end() < len(text) and cls._is_unicode_latin_letter(text[match.end()])
            )
            if not starts_inside_latin_word and not ends_inside_latin_word:
                words.append(match.group())
        return list(dict.fromkeys(
            word.casefold() for word in words if word.casefold() not in cls.ENGLISH_NAME_PARTICLES
        ))

    @staticmethod
    def _is_unicode_latin_letter(character: str) -> bool:
        return character.isalpha() and "LATIN" in unicodedata.name(character, "")

    def _find_source(self, source_id: str) -> Path | None:
        if not self.sources_dir.exists():
            return None
        for f in self.sources_dir.rglob("*.md"):
            if f.name.startswith("_"):
                continue
            content = f.read_text(encoding="utf-8")
            meta, _ = frontmatter(content)
            if meta.get("id") == source_id:
                return f
        return None

    def _classify(self, content: str) -> str:
        c = content.lower()
        review_markers = (
            "综述",
            "系统综述",
            "文献综述",
            "meta-analysis",
            "systematic review",
            "scoping review",
            "literature review",
            "review article",
            "narrative review",
        )
        theory_markers = (
            "theorem",
            "conjecture",
            "lemma",
            "proposition",
            "corollary",
            "理论",
            "观点",
            "评论",
            "方法论",
            "推论",
        )
        empirical_markers = (
            "participants",
            "sample",
            "experiment",
            "study",
            "anova",
            "regression",
            "questionnaire",
            "survey",
            "interview",
            "trial",
            "cohort",
            "randomized",
            "method",
            "results",
            "discussion",
            "研究",
            "实验",
            "样本",
            "被试",
            "参与者",
            "问卷",
            "访谈",
            "回归",
            "结果",
            "讨论",
        )
        if any(k in c for k in review_markers):
            return "review"
        if any(k in c for k in theory_markers) and not any(k in c for k in empirical_markers):
            return "theory"
        if any(k in c for k in ("book chapter", "edited volume", "handbook", "monograph", "专著", "章节", "手册")):
            return "book"
        if any(k in c for k in ("preprint", "arxiv")):
            return "preprint"
        return "paper"

    def _rate(self, content: str) -> str:
        c = content.lower()
        if "meta-analysis" in c or "元分析" in c:
            return "5星"
        if "preregistered" in c or "预注册" in c:
            return "4星"
        return "3星"

    def _safe(self, value: object, fallback: str = "未提取") -> str:
        text = str(value).strip() if value is not None else ""
        return text if text else fallback

    @staticmethod
    def _abstract_text_quality(text: str) -> tuple[int, int, int]:
        latin_tokens = re.findall(r"[A-Za-z]+(?:['’\-][A-Za-z]+)*|\d+", text)
        cjk_characters = len(re.findall(r"[\u4e00-\u9fff]", text))
        long_token_penalty = sum(max(0, len(token) - 24) for token in latin_tokens)
        longest_token = max((len(token) for token in latin_tokens), default=0)
        return len(latin_tokens) + cjk_characters - long_token_penalty, len(text.split()), -longest_token

    @staticmethod
    def _isolated_latin_letter_count(text: str) -> int:
        return len(re.findall(r"(?<![A-Za-z])[A-Za-z](?![A-Za-z])", text))

    @staticmethod
    def _has_suspicious_latin_letter_spacing(text: str) -> bool:
        return bool(re.search(r"(?<![A-Za-z])(?:[A-Za-z]\s+){4,}[A-Za-z](?![A-Za-z])", text))

    @staticmethod
    def _is_future_plan_introduction(text: str) -> bool:
        future_plan = re.search(
            r"\b(?:in this paper|in the following pages)\s+we\s+shall\s+"
            r"(?:present|develop|discuss|examine|outline)\b",
            text,
            re.I,
        )
        outcome = re.search(
            r"\b(?:results?|findings?|we\s+(?:show|find|found)|"
            r"(?:experiments?|studies)\s+(?:show|indicate|demonstrate)|"
            r"the\s+authors?\s+(?:found|showed|demonstrated))\b",
            text,
            re.I,
        )
        return bool(future_plan and not outcome)

    @staticmethod
    def _pdf_text_abstract_candidate(page_texts: list[str]) -> tuple[int, str] | None:
        """Return the earliest valid page-local abstract candidate."""
        for page_index, page_text in enumerate(page_texts):
            candidate = Summarizer._abstract_section(page_text)
            if candidate:
                return page_index, candidate
        return None

    @staticmethod
    def _pdf_text_abstract(page_texts: list[str]) -> str | None:
        candidate = Summarizer._pdf_text_abstract_candidate(page_texts)
        return candidate[1] if candidate else None

    @classmethod
    def _select_pdf_text_abstract(
        cls,
        text_pages: list[str],
        layout_pages: list[str],
    ) -> str | None:
        text_result = cls._pdf_text_abstract_candidate(text_pages)
        layout_result = cls._pdf_text_abstract_candidate(layout_pages)
        if not text_result:
            return layout_result[1] if layout_result else None
        if not layout_result:
            return text_result[1]
        if text_result[0] < layout_result[0]:
            return text_result[1]
        if layout_result[0] < text_result[0]:
            return layout_result[1]
        return cls._select_pdf_abstract_candidate_pair(text_result[1], layout_result[1])

    @classmethod
    def _select_pdf_abstract_candidate_pair(
        cls,
        text_candidate: str | None,
        layout_candidate: str | None,
    ) -> str | None:
        if not text_candidate:
            return layout_candidate
        if not layout_candidate:
            return text_candidate
        text_corrupted = cls._abstract_appears_ocr_corrupted(text_candidate)
        layout_corrupted = cls._abstract_appears_ocr_corrupted(layout_candidate)
        if text_corrupted != layout_corrupted:
            return layout_candidate if text_corrupted else text_candidate
        shorter_length = min(len(text_candidate), len(layout_candidate))
        longer_length = max(len(text_candidate), len(layout_candidate))
        text_isolated = cls._isolated_latin_letter_count(text_candidate)
        layout_isolated = cls._isolated_latin_letter_count(layout_candidate)
        if longer_length and shorter_length / longer_length >= 0.75:
            noise_gap = abs(text_isolated - layout_isolated)
            noise_threshold = max(8, int(shorter_length * 0.01))
            if noise_gap >= noise_threshold:
                return text_candidate if text_isolated < layout_isolated else layout_candidate

        text_quality = cls._abstract_text_quality(text_candidate)
        layout_quality = cls._abstract_text_quality(layout_candidate)
        score_gap = text_quality[0] - layout_quality[0]
        close_margin = max(4, int(abs(text_quality[0]) * 0.05))
        if 0 <= score_gap <= close_margin:
            return layout_candidate
        return max(
            (text_candidate, layout_candidate),
            key=cls._abstract_text_quality,
        )

    @classmethod
    def _select_pdf_page_abstract(
        cls,
        text_pages: list[str],
        layout_pages: list[str],
        column_abstracts: list[str | None],
    ) -> str | None:
        page_count = max(len(text_pages), len(layout_pages), len(column_abstracts))
        for page_index in range(page_count):
            text = cls._abstract_section(text_pages[page_index]) if page_index < len(text_pages) else None
            layout = cls._abstract_section(layout_pages[page_index]) if page_index < len(layout_pages) else None
            column = column_abstracts[page_index] if page_index < len(column_abstracts) else None
            page_abstract = cls._select_pdf_abstract_candidate_pair(text, layout)
            if page_abstract and column:
                page_abstract = cls._select_pdf_abstract_candidate_pair(page_abstract, column)
            page_abstract = page_abstract or column

            page_variants = (text_pages, layout_pages)
            has_heading = any(
                page_index < len(pages) and cls._has_abstract_heading(pages[page_index])
                for pages in page_variants
            )
            if has_heading:
                cross_page_abstract = None
                for last_page in range(page_index + 1, min(page_count, page_index + 3)):
                    for pages in page_variants:
                        if page_index >= len(pages) or last_page >= len(pages):
                            continue
                        combined = "\n".join(pages[page_index:last_page + 1])
                        candidate = cls._abstract_section(combined)
                        cross_page_abstract = cls._select_pdf_abstract_candidate_pair(
                            cross_page_abstract, candidate
                        )
                if cross_page_abstract:
                    return cls._select_pdf_abstract_candidate_pair(page_abstract, cross_page_abstract)
            if page_abstract:
                return page_abstract
        return None

    @staticmethod
    def _has_abstract_heading(text: str) -> bool:
        repaired = Summarizer._repair_pdf_glyph_artifacts(text or "")
        return bool(re.search(
            r"(?im)^[ \t]*(?:abstract|[\[［【(（]?[ \t]*摘[ \t\u3000]*要[\]］】)）]?)[ \t]*:?[ \t]*$",
            repaired,
        ))

    @staticmethod
    def _pdf_column_abstract(page) -> str | None:
        """Extract a labeled abstract from its own column when page text interleaves columns."""
        try:
            words = page.extract_words(x_tolerance=1.5)
        except Exception:
            return None
        midpoint = float(page.width) / 2
        labels = [
            word for word in words
            if re.match(r"(?i)^abstract(?:[—–-].*)?$", str(word.get("text", "")).strip())
            and float(word.get("top", page.height)) < float(page.height) * 0.55
        ]
        spaced_letters = [
            word for word in words
            if len(str(word.get("text", "")).strip()) == 1
            and str(word.get("text", "")).strip().isalpha()
            and float(word.get("top", page.height)) < float(page.height) * 0.55
        ]
        rows: list[dict] = []
        for word in sorted(spaced_letters, key=lambda item: (float(item.get("top", 0)), float(item.get("x0", 0)))):
            word_top = float(word.get("top", 0))
            row = next((item for item in rows if abs(word_top - item["top"]) <= 2.5), None)
            if row is None:
                row = {"top": word_top, "words": []}
                rows.append(row)
            row["words"].append(word)
        for row in rows:
            row_words = sorted(row["words"], key=lambda item: float(item.get("x0", 0)))
            for start in range(len(row_words) - 7):
                sequence = row_words[start:start + 8]
                if "".join(str(word.get("text", "")).strip().casefold() for word in sequence) != "abstract":
                    continue
                if any(
                    float(current.get("x0", 0)) - float(previous.get("x1", 0)) > 20
                    for previous, current in zip(sequence, sequence[1:])
                ):
                    continue
                labels.append({
                    "text": "Abstract",
                    "x0": float(sequence[0].get("x0", 0)),
                    "top": min(float(word.get("top", 0)) for word in sequence),
                    "bottom": max(float(word.get("bottom", word.get("top", 0))) for word in sequence),
                    "spaced_label": True,
                })
                break
        for label in sorted(labels, key=lambda word: float(word.get("top", 0))):
            is_left = float(label.get("x0", 0)) < midpoint
            if label.get("spaced_label"):
                column_words = [
                    word for word in words
                    if float(word.get("x0", 0)) >= float(label.get("x0", 0)) - 2
                    and float(word.get("top", 0)) >= float(label.get("top", 0))
                ]
            else:
                column_words = [
                    word for word in words
                    if (float(word.get("x0", 0)) < midpoint) == is_left
                    and float(word.get("top", 0)) >= float(label.get("top", 0))
                ]
            keyword_words = [
                word for word in column_words
                if float(word.get("top", 0)) > float(label.get("top", 0))
                and re.fullmatch(
                    r"(?:keywords?|key\s+words?|key\s+points?)",
                    str(word.get("text", "")).strip().rstrip(":：").casefold(),
                )
            ]
            if not keyword_words:
                boundary = None
            else:
                boundary = min(keyword_words, key=lambda word: float(word.get("top", 0)))

            end_top = float(boundary.get("top", 0)) if boundary else float(page.height)
            abstract_words = [word for word in column_words if float(word.get("top", 0)) < end_top]
            line_tops: list[float] = []
            for word in sorted(abstract_words, key=lambda item: float(item.get("top", 0))):
                top = float(word.get("top", 0))
                if not line_tops or top - line_tops[-1] > 2.5:
                    line_tops.append(top)
            line_gaps = [
                current - previous
                for previous, current in zip(line_tops, line_tops[1:])
                if 2.5 < current - previous <= 24
            ]
            paragraph_top = None
            if line_gaps:
                typical_gap = sorted(line_gaps)[len(line_gaps) // 2]
                gap_threshold = max(16.0, typical_gap * 1.8)
                for previous, current in zip(line_tops, line_tops[1:]):
                    if current - previous <= gap_threshold:
                        continue
                    preceding = " ".join(
                        str(word.get("text", ""))
                        for word in abstract_words
                        if float(word.get("top", 0)) < current
                    )
                    word_count = len(re.findall(r"[A-Za-z]+", preceding))
                    sentence_count = len(re.findall(r"[.!?](?:\s|$)", preceding))
                    if word_count >= 40 and sentence_count >= 2:
                        paragraph_top = current
                        break

            if label.get("spaced_label"):
                x0, x1 = max(0, float(label.get("x0", 0)) - 2), float(page.width)
            else:
                x0, x1 = (0, midpoint) if is_left else (midpoint, float(page.width))
            top = max(0, float(label.get("top", 0)) - 1)
            if paragraph_top is not None:
                bottom = max(top + 1, paragraph_top - 1)
            elif boundary:
                bottom = min(float(page.height), float(boundary.get("bottom", boundary.get("top", 0))) + 1)
            elif label.get("spaced_label"):
                bottom = float(page.height)
            else:
                continue
            try:
                text = page.crop((x0, top, x1, bottom)).extract_text(x_tolerance=1.5) or ""
            except Exception:
                continue
            abstract = Summarizer._abstract_section(
                text + ("\nKeywords:" if paragraph_top is not None else "")
            )
            if abstract:
                return abstract
        return None

    @staticmethod
    def _repair_pdf_glyph_artifacts(text: str) -> str:
        marker = r"(?:\(cid:\d+\)|/?C\d{3,8}|\x01)"
        text = re.sub(r"\bN\s*!\s*(?=\d)", "N=", text)
        text = re.sub(
            rf"\b([A-Za-z]+)\s*{marker}\s*(s)\b",
            r"\1'\2",
            text,
        )
        return re.sub(
            rf"\b([A-Za-z]*s)\s*{marker}\s*(?=[A-Za-z])",
            r"\1' ",
            text,
        )

    def _extract_pdf(self, pdf_path: str, ocr: bool = False, max_pages: int | None = None) -> dict:
        p = Path(pdf_path)
        if not p.exists():
            return {"success": False, "error": f"PDF not found: {pdf_path}"}
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(p))
            pages = reader.pages[:max_pages] if max_pages is not None else reader.pages
            page_texts = [page.extract_text() or "" for page in pages]
            result = {
                "success": True,
                "page_count": len(page_texts),
                "file_size_kb": p.stat().st_size / 1024,
                "page_texts": page_texts,
                "pdfplumber_page_texts": [],
                "image_ocr": [],
                "column_page_abstracts": [],
            }
            try:
                import pdfplumber

                with pdfplumber.open(p) as pdf:
                    layout_pages = pdf.pages[:max_pages] if max_pages is not None else pdf.pages
                    result["pdfplumber_page_texts"] = [
                        page.extract_text(x_tolerance=1.5) or "" for page in layout_pages
                    ]
                    result["layout_page_texts"] = [
                        page.extract_text(layout=True) or "" for page in layout_pages
                    ]
                    result["column_page_abstracts"] = [
                        self._pdf_column_abstract(page) for page in layout_pages
                    ]
            except Exception:
                result["pdfplumber_page_texts"] = []
                result["layout_page_texts"] = []
                result["column_page_abstracts"] = []
            if ocr and page_texts:
                try:
                    import shutil
                    import subprocess
                    import tempfile

                    tesseract_executable = shutil.which("tesseract")
                    if not tesseract_executable:
                        result["image_ocr_error"] = (
                            "未找到 Tesseract OCR 可执行文件；请安装 Tesseract，"
                            "或传入已核验的 --abstract。"
                        )
                        return result

                    import pypdfium2 as pdfium

                    languages_result = subprocess.run(
                        [tesseract_executable, "--list-langs"],
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    if languages_result.returncode != 0:
                        message = languages_result.stderr.strip() or "无法读取 Tesseract 语言包"
                        raise RuntimeError(message)
                    available_languages = {
                        line.strip()
                        for line in languages_result.stdout.splitlines()
                        if re.fullmatch(r"[A-Za-z0-9_]+", line.strip())
                    }
                    languages = [
                        language for language in ("chi_sim", "eng")
                        if language in available_languages
                    ]
                    if not languages:
                        raise RuntimeError("Tesseract 未安装 chi_sim 或 eng 语言数据")
                    ocr_language = "+".join(languages)

                    pdf = pdfium.PdfDocument(str(p))
                    page_limit = min(len(pdf), max_pages) if max_pages is not None else len(pdf)
                    for page_idx in range(page_limit):
                        page = pdf[page_idx]
                        bitmap = page.render(scale=1.5)
                        img = bitmap.to_pil()
                        with tempfile.TemporaryDirectory() as temp_dir:
                            image_path = Path(temp_dir) / "page.png"
                            img.save(image_path)
                            proc = subprocess.run(
                                [tesseract_executable, str(image_path), "stdout", "-l", ocr_language],
                                capture_output=True,
                                text=True,
                                timeout=30,
                            )
                            if proc.returncode != 0:
                                raise RuntimeError(proc.stderr.strip() or "Tesseract OCR 失败")
                            if proc.stdout.strip():
                                result["image_ocr"].append(
                                    {"page": page_idx + 1, "text": proc.stdout.strip()[:2000]}
                                )
                except FileNotFoundError as e:
                    missing = Path(str(e.filename or "")).name.lower()
                    if missing in {"tesseract", "tesseract.exe"}:
                        result["image_ocr_error"] = (
                            "未找到 Tesseract OCR 可执行文件；请安装 Tesseract，"
                            "或传入已核验的 --abstract。"
                        )
                    else:
                        result["image_ocr_error"] = str(e)
                except Exception as e:
                    result["image_ocr_error"] = str(e)
            return result
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def _abstract_section(text: str) -> str | None:
        text = Summarizer._repair_pdf_glyph_artifacts(text)
        text = re.sub(
            r"(?m)^[ \t]*摘[ \t]*\r?\n(?:[ \t]*\r?\n)?[ \t]*要[^\r\n]{0,24}\r?$",
            "摘要",
            text,
            count=1,
        )
        lines = text.splitlines()
        for index, line in enumerate(lines):
            label = line.strip().split()
            if len(label) >= 6 and all(len(part) == 1 for part in label):
                if "".join(label).casefold() == "abstract":
                    lines[index] = line[:len(line) - len(line.lstrip())] + "Abstract"
        text = "\n".join(lines)
        published_as_abstract = re.search(
            r"(?im)^[ \t]*Published as:[^\r\n]*\b(?:19|20)\d{2}\b[^\r\n]*"
            r"\b\d{1,4}\s*[–—-]\s*\d{1,4}\.[ \t]+Abstract\b[ \t]*",
            text,
        )
        annual_reviews_start = re.search(r"(?im)^[^\r\n]{0,240}\bAbstract[ \t]*$", text)
        annual_reviews_context = (
            text[max(0, annual_reviews_start.start() - 500):annual_reviews_start.start()]
            if annual_reviews_start
            else ""
        )
        if published_as_abstract:
            body = text[published_as_abstract.end():]
        elif annual_reviews_start and re.search(
            r"(?:\bdoi\b|10\.\d{4,9}/)",
            annual_reviews_context + annual_reviews_start.group(0),
            re.I,
        ):
            body = text[annual_reviews_start.end():]
            body = re.sub(
                r"(?im)^[ \t]*Copyright\s*©?\s*\d{4}\s+by\s+Annual Reviews\.\s*",
                "",
                body,
            )
            body = re.sub(r"(?im)^[ \t]*All rights reserved\.?[ \t]*$", "", body)
        else:
            inline_start = re.search(
                r"^[ \t]*(?:(?-i:Abstract)[—–-][ \t]*|"
                r"(?:(?-i:Abstract)[ \t]+(?=(?-i:[A-Z])\S)|abstract[ \t]*[:：][ \t]*))"
                r"(?P<english_inline>\S.*)$|"
                r"^[ \t]*[\[［【(（]?[ \t]*摘[ \t\u3000]*要[\]］】)）]?[ \t]*"
                r"(?::|：|[ \t\u3000]+)(?P<chinese_inline>\S.*)$",
                text,
                re.I | re.M,
            )
            if inline_start:
                body = (inline_start.group("english_inline") or inline_start.group("chinese_inline")) + "\n" + text[inline_start.end():]
            else:
                start = re.search(r"(?im)^[ \t]*(?:abstract|[\[［【(（]?[ \t]*摘[ \t\u3000]*要[\]］】)）]?)[ \t]*:?\s*$", text)
                if not start:
                    return Summarizer._structured_abstract_section(text)
                body = text[start.end():]
        end_pattern = re.compile(
            r"(?im)(?P<label>^\s*(?:keywords?|key\s+words?|key\s+points?)\b\s*:?.*$|"
            r"^\s*[\[［【(（]?\s*(?:关键词|关键字)\s*[\]］】)）]?\s*:?.*$|"
            r"(?<=[。！？.!?])[ \t\u3000]*[\[［【(（]?\s*(?:关键词|关键字)\s*[\]］】)）]?\s*(?::|：)?[^\r\n]*|"
            r"^\s*/?C?\d{4,8}\s+[^\r\n]{1,160}\bPublished by\b[^\r\n]*$|"
            r"^\s*Review\s+in\s+Advance\s+first\s+posted\s+on\b.*$|"
            r"^\s*Review\s+in\s+Advance\s+first\s+posted\s+on\b.*$|"
            r"^\s*(?:(?:[©Ó]|\(C\)|\(c\)|\(cid:\d+\)|\x01)\s*)?(?:19|20)\d{2}\s+"
            r"The Authors?\.\s+Published by\b.*$|"
            r"^\s*(?:/?C?\d{4,8}|(?:[©Ó]|\(C\)|\(c\)|\(cid:\d+\)|\x01)?\s*(?:19|20)\d{2})\s+"
            r"[^\r\n]{1,120}\ball rights reserved\.?\s*$|"
            r"^\s*(?:\d+(?:\.\d+)*[.)]?\s+)?introduction\b.*$|"
            r"^\s*[一二三四五六七八九十]+[、.．]\s*引言.*$)|"
            r"(?P<pipe_keywords>^\s*[^|\r\n]{1,60}(?:\s*\|\s*[^|\r\n]{1,60}){2,8}\s*$)",
            re.I | re.M,
        )
        end = None
        for match in end_pattern.finditer(body):
            if match.lastgroup == "pipe_keywords":
                preceding_words = re.findall(r"\b[A-Za-z]+\b", body[:match.start()])
                preceding_cjk = re.findall(r"[\u4e00-\u9fff]", body[:match.start()])
                if len(preceding_words) < 40 and len(preceding_cjk) < 40:
                    continue
            end = match
            break
        if not end:
            # Some extracted full-text files place the abstract in its own
            # paragraph but omit keywords, copyright, and section headings.
            paragraph_end = re.search(r"\n\s*\n", body)
            if not paragraph_end:
                candidate = body.strip()
                if not published_as_abstract or len(candidate) > 4000:
                    return None
            else:
                candidate = body[:paragraph_end.start()].strip()
            words = re.findall(r"\b[A-Za-z]+\b", candidate)
            cjk = re.findall(r"[\u4e00-\u9fff]", candidate)
            sentences = re.findall(r"[.!?。！？](?:\s|$)", candidate)
            if len(words) < 40 and len(cjk) < 40 or len(sentences) < 2:
                return None
            abstract = candidate
        else:
            abstract = body[:end.start()]
        if end and re.match(r"(?i)^\s*Review\s+in\s+Advance\b", end.group(0)):
            abstract = re.sub(r"(?m)(?:^|\n)[ \t]*\d+(?:\.\d+)?[ \t]*$", "", abstract)
        if end and re.match(r"(?i)^\s*Review\s+in\s+Advance\b", end.group(0)):
            abstract = re.sub(r"(?m)(?:^|\n)[ \t]*\d+(?:\.\d+)?[ \t]*$", "", abstract)
        abstract = re.sub(r"/?C?\d{4,8}\s+Elsevier Inc\.\s*All rights reserved\.?", "", abstract, flags=re.I)
        abstract = re.sub(
            r"(?im)^[ \t]*(?:硕士|博士)学位论文[ \t]*\n[ \t]*[IVXLCDM]+[ \t]*$",
            "",
            abstract,
        )
        abstract = re.sub(r"(?<=\w)-\s+(?=\w)", "", abstract)
        abstract = re.sub(r"(?<=[,;:])(?=[A-Za-z])", " ", abstract)
        abstract = abstract.translate(str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}))
        abstract = re.sub(r"\s+", " ", abstract).strip()
        return abstract or None

    @staticmethod
    def _structured_abstract_section(text: str) -> str | None:
        """Extract a structured abstract whose section labels replace an Abstract heading."""
        headings = re.compile(
            r"(?im)(?:^|(?<=[.!?])\s+)[ \t]*(?P<label>Introduction|Background|Objectives?|Purpose|Aims?|"
            r"Materials\s+and\s+Methods?|Methods?|Methodology|Design|Participants?|"
            r"Results?|Findings?|Discussion|Conclusions?|Implications?|Clinical\s+Relevance|"
            r"研究背景|背景|研究目的|目的|研究方法|材料与方法|对象与方法|方法|"
            r"研究结果|结果|讨论|研究结论|结论)[ \t]*[:：][ \t]*"
        )
        keywords = re.search(r"(?im)^\s*(?:keywords?|key\s+words?|关键词)\s*[:：]?.*$", text)
        body = text[:keywords.start()] if keywords else text
        matches = list(headings.finditer(body))
        if len(matches) < 3 or matches[0].start() > 3000:
            return None

        labels = [re.sub(r"[^a-z\u4e00-\u9fff]", "", match.group("label").casefold()) for match in matches]
        has_results = any(label in {"result", "results", "finding", "findings", "研究结果", "结果"} for label in labels)
        has_context_or_method = any(
            label in {
                "introduction", "background", "objective", "objectives", "purpose", "aim", "aims",
                "method", "methods", "methodology", "materialsandmethod", "materialsandmethods",
                "design", "participants", "研究背景", "背景", "研究目的", "目的", "研究方法",
                "材料与方法", "对象与方法", "方法",
            }
            for label in labels
        )
        if not has_results or not has_context_or_method:
            return None

        sections = []
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
            section_text = body[match.end():end].strip()
            if section_text:
                sections.append(f"{match.group('label').strip()}: {section_text}")
        abstract = " ".join(sections)
        abstract = re.sub(r"(?<=\w)-\s+(?=\w)", "", abstract)
        abstract = abstract.translate(str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}))
        abstract = re.sub(r"\s+", " ", abstract).strip()
        word_count = len(re.findall(r"\b[A-Za-z]+\b", abstract))
        cjk_count = len(re.findall(r"[\u4e00-\u9fff]", abstract))
        if word_count < 40 and cjk_count < 80:
            return None
        return abstract or None

    @staticmethod
    def _labeled_layout_abstract(text_layer: str, layout_text: str) -> str | None:
        """Extract a labeled abstract ending at the first clear two-column transition."""
        layout_lines = (layout_text or "").splitlines()
        start = next(
            (
                index for index, line in enumerate(layout_lines)
                if re.fullmatch(r"\s*abstract\s*", line, re.I)
            ),
            None,
        )
        if start is None:
            return None

        layout_line_count = 0
        for line in layout_lines[start + 1:]:
            stripped = line.strip()
            if not stripped:
                continue
            columns = [part.strip() for part in re.split(r"\s{3,}", stripped) if part.strip()]
            if len(columns) >= 2 and min(map(len, columns[:2])) >= 12:
                break
            if re.match(
                r"(?i)^(?:keywords?|key\s+words?|introduction|background|methods?|results?|discussion|conclusions?)\b",
                stripped,
            ):
                break
            layout_line_count += 1
        if layout_line_count == 0:
            return None

        text_lines = (text_layer or "").splitlines()
        text_start = next(
            (index for index, line in enumerate(text_lines) if re.fullmatch(r"\s*abstract\s*", line, re.I)),
            None,
        )
        if text_start is None:
            return None
        body_lines = []
        for line in text_lines[text_start + 1:]:
            if line.strip():
                body_lines.append(line.strip())
            if len(body_lines) >= layout_line_count:
                break
        if len(body_lines) != layout_line_count:
            return None

        abstract = " ".join(body_lines)
        abstract = re.sub(r"(?<=\w)-\s+(?=\w)", "", abstract)
        abstract = re.sub(r"\s+", " ", abstract).strip()
        words = re.findall(r"\b[A-Za-z]+\b", abstract)
        cjk = re.findall(r"[\u4e00-\u9fff]", abstract)
        sentences = re.findall(r"[.!?。！？](?:\s|$)", abstract)
        adequate_length = 40 <= len(words) <= 250 or 80 <= len(cjk) <= 600
        if not (adequate_length and len(sentences) >= 2):
            return None
        if not re.search(
            r"\b(?:study|studies|participants?|results?|findings?|we\s+(?:show|find|found|report|argue|propose)|suggests?|indicates?)\b|研究|参与者|结果|发现|表明|提出",
            abstract,
            re.I,
        ):
            return None
        return abstract

    @staticmethod
    def _unlabelled_text_front_page_abstract(text: str, title: str) -> str | None:
        """Extract a front-page abstract bounded by the title and first body heading."""
        lines = (text or "").splitlines()
        normalize = lambda value: re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", value.casefold())
        normalized_title = normalize(title)
        if not normalized_title:
            return None

        post_abstract_heading = re.compile(
            r"(?i)^\s*(?:public\s+signi(?:fi|ﬁ)cance\s+statement|impact\s+statement|"
            r"plain\s+language\s+summary)\b"
        )
        front_boundary = re.compile(
            r"(?i)^\s*(?:(?:keywords?|key\s+words?|key\s+points?)\b.*|关键词.*|关键字.*|"
            r"(?:public\s+signi(?:fi|ﬁ)cance\s+statement|impact\s+statement|plain\s+language\s+summary)\b.*|"
            r"(?:\d{1,2}(?:\.\d+)*[.)]?\s*)?"
            r"(?:introduction|background|literature\s+review|method(?:s|ology)?|results?|discussion|conclusions?)\s*:?\s*$)"
        )
        keyword_line = re.compile(
            r"(?i)^\s*(?:(?:keywords?|key\s+words?|key\s+points?)\b|关键词|关键字)\s*[:：]?.*$|"
            r"^\s*[^|\r\n]{1,60}(?:\s*\|\s*[^|\r\n]{1,60}){2,8}\s*$"
        )
        front_page_end = min(len(lines), 100)
        first_front_boundary = next(
            (index for index, line in enumerate(lines[:front_page_end]) if front_boundary.match(line)),
            None,
        )
        title_ends = []
        title_matches = []
        for start in range(front_page_end):
            parts = []
            for end in range(start, min(start + 12, front_page_end)):
                if lines[end].strip():
                    parts.append(lines[end].strip())
                candidate = normalize(" ".join(parts))
                if normalized_title in candidate:
                    title_ends.append(end)
                    title_matches.append((start, end))
                    break
                if len(candidate) > len(normalized_title) + 40:
                    break
        if not title_ends:
            return None
        titles_before_boundary = (
            [index for index in title_ends if index < first_front_boundary]
            if first_front_boundary is not None
            else title_ends
        )
        if titles_before_boundary:
            # APA full-text exports may repeat the title after citation and copyright metadata.
            title_end = max(titles_before_boundary)
            if first_front_boundary is not None:
                front_page_end = first_front_boundary + 1
        elif first_front_boundary is not None:
            # Some APA exports put an INTRODUCTION banner before the article title.
            titles_after_boundary = [index for index in title_ends if index > first_front_boundary]
            if not titles_after_boundary:
                return None
            title_end = min(titles_after_boundary)
            front_page_end = next(
                (
                    index + 1
                    for index in range(title_end + 1, front_page_end)
                    if front_boundary.match(lines[index])
                ),
                front_page_end,
            )
        else:
            title_end = max(title_ends)

        non_abstract_heading = re.compile(
            r"(?i)^\s*(?:glossary|contents|table\s+of\s+contents|further\s+reading|"
            r"references?|reference\s+list|bibliography)\s*:?\s*$"
        )
        if any(
            non_abstract_heading.fullmatch(lines[index].strip())
            for index in range(title_end + 1, front_page_end)
        ):
            return None

        affiliation = re.compile(
            r"\b(?:university|department|school|institute|college|faculty|laboratory|ministry|"
            r"research\s+cent(?:er|re)|email|orcid)\b|大学|学院|研究所|电子邮箱|通讯地址",
            re.I,
        )
        location_line = re.compile(r"^[A-Z][A-Za-z.'’ -]{1,40},\s*[A-Z][A-Za-z.'’ -]{1,40}$")
        author_line = re.compile(r"\b[A-Z][A-Za-z]+(?:[-'][A-Z][A-Za-z]+)*\d*\b")
        individual_author = re.compile(
            r"^[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+(?:\s+(?:[A-Z]\.?|[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+)){1,4}$"
        )
        front_matter = re.compile(
            r"(?i)^\s*(?:doi\b|received\b|accepted\b|published\b|copyright\b|issn\b|"
            r"volume\b|issue\b|corresponding\s+author\b|keywords?\b)",
        )

        def looks_like_author_line(value: str) -> bool:
            cleaned = re.sub(r"[\u2000-\u200f\u202a-\u202e\u2060\ufeff]", "", value)
            particles = "|".join(sorted(Summarizer.ENGLISH_NAME_PARTICLES, key=len, reverse=True))
            family_name = rf"(?:(?:{particles})\s+)*[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+"
            person_name = (
                r"[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+"
                r"(?:\s+[A-Z]\.?)?"
                rf"(?:\s+{family_name})?"
            )
            multiple_author_line = re.fullmatch(
                rf"{person_name}(?:\s+(?:and|&)\s+|,\s*(?:and\s+)?){person_name}"
                rf"(?:(?:,\s*(?:and\s+)?|\s+(?:and|&)\s+){person_name})*",
                cleaned,
            )
            author_name = re.sub(r"\s+\d{1,2}\s*$", "", cleaned)
            author_name = re.sub(r"[*†‡∗]", "", author_name)
            author_name = re.sub(r"\band\b", " ", author_name, flags=re.I)
            author_name = re.sub(r"\s+", " ", author_name).strip()
            compact_cjk = re.sub(r"\s+", "", cleaned)
            author_tokens = author_line.findall(cleaned)
            word_tokens = re.findall(r"\b[A-Za-z]+\b", cleaned)
            spaced_cjk_name = (
                2 <= len(compact_cjk) <= 4
                and re.fullmatch(r"[\u4e00-\u9fff]+", compact_cjk)
                and re.search(r"[\u4e00-\u9fff]\s+[\u4e00-\u9fff]", cleaned)
            )
            return (
                len(cleaned) <= 300
                and not re.search(r"[.!?。！？]$", cleaned)
                and not affiliation.search(cleaned)
                and (
                    spaced_cjk_name
                    or multiple_author_line
                    or
                    (
                        len(author_tokens) >= 4
                        and len(author_tokens) / max(1, len(word_tokens)) >= 0.6
                        and ("," in cleaned or "&" in cleaned or re.search(r"\band\b", cleaned, re.I))
                    )
                    or individual_author.fullmatch(author_name)
                )
            )

        # Some JSTOR text exports place the abstract on the next page before
        # repeating the article title. Require both the page break and a
        # recognizable author line before considering this alternate order.
        matching_title_starts = [start for start, end in title_matches if end == title_end]
        title_start = max(matching_title_starts, default=title_end)
        raw_lines = (text or "").splitlines(keepends=True)
        page_break_lines = [
            index for index, line in enumerate(raw_lines[:front_page_end])
            if "\f" in line
        ]
        prior_page_breaks = [index for index in page_break_lines if index < title_start]
        if prior_page_breaks:
            page_break_line = prior_page_breaks[-1]
            pre_title_lines = lines[page_break_line + 1:title_start]
            author_seen = False
            candidate_started = False
            candidate_lines = []
            for raw_line in pre_title_lines:
                line = raw_line.strip()
                if not line:
                    continue
                if not author_seen:
                    all_caps_author = (
                        len(line) <= 300
                        and len(re.findall(r"[A-Za-z]", line)) >= 5
                        and line.upper() == line
                        and not re.search(r"[.!?]$", line)
                    )
                    if looks_like_author_line(line) or all_caps_author:
                        author_seen = True
                        continue
                    if front_matter.match(line) or affiliation.search(line) or location_line.fullmatch(line):
                        continue
                if author_seen and not candidate_started and (
                    looks_like_author_line(line)
                    or front_matter.match(line)
                    or affiliation.search(line)
                    or location_line.fullmatch(line)
                ):
                    continue
                candidate_started = True
                candidate_lines.append(line)

            if author_seen and candidate_lines and any(
                line.strip() for line in lines[title_end + 1:]
            ):
                candidate = " ".join(candidate_lines)
                candidate = re.sub(r"(?<=\w)-\s+(?=\w)", "", candidate)
                candidate = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", candidate)
                candidate = re.sub(r"\s+", " ", candidate).strip()
                latin_words = re.findall(r"\b[A-Za-z]+\b", candidate)
                cjk_count = len(re.findall(r"[\u4e00-\u9fff]", candidate))
                sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", candidate))
                has_scope = re.search(
                    r"\b(?:participants?|sample|data|results?\s+of\s+\w+\s+experiments?|"
                    r"statistical\s+tests?\s+used\s+in|this\s+(?:study|paper|article)|"
                    r"the\s+authors?\s+(?:examin\w*|investigat\w*|develop\w*|propose\w*))\b|"
                    r"参与者|样本|数据|本研究|本文",
                    candidate,
                    re.I,
                )
                has_outcome = re.search(
                    r"\b(?:findings?|results?|risk\s+of|authors?\s+(?:develop\w*|apply|propose|show|find)|"
                    r"we\s+(?:show|find|report|argue|propose))\b|结果|发现|表明|提出|结论",
                    candidate,
                    re.I,
                )
                adequate_length = 60 <= len(latin_words) <= 250 or 100 <= cjk_count <= 600
                if adequate_length and sentence_count >= 3 and has_scope and has_outcome:
                    return candidate

        first_paragraph = []
        paragraph_end = None
        reviewer_metadata = False
        correspondence_metadata = False
        for index in range(title_end + 1, front_page_end):
            line = lines[index].strip()
            if re.match(r"(?i)^\s*edited\s+by\s*:", line):
                reviewer_metadata = True
                continue
            if reviewer_metadata:
                if re.match(r"(?i)^\s*\*?correspondence\s*:", line):
                    reviewer_metadata = False
                    correspondence_metadata = True
                elif not line:
                    reviewer_metadata = False
                continue
            if re.match(r"(?i)^\s*reviewed\s+by\s*:", line):
                reviewer_metadata = True
                continue
            if correspondence_metadata:
                if re.match(r"(?i)^\s*e-?mail\s*:", line):
                    correspondence_metadata = False
                continue
            if re.match(r"(?i)^[*∗†‡]?\s*correspondence\b", line):
                if first_paragraph:
                    paragraph_end = index
                    break
                correspondence_metadata = True
                continue
            split_body_initial = (
                bool(re.fullmatch(r"[A-Z]", line))
                and index + 1 < front_page_end
                and bool(re.match(r"^[a-z]", lines[index + 1].strip()))
            )
            split_word = re.match(r"^([A-Z])\s+([a-z]{3,})\b", line)
            preceding_text = " ".join(first_paragraph)
            split_word_boundary = bool(
                split_word
                and (split_word.group(1) + split_word.group(2)).casefold()
                in {"fifteen", "however", "internet", "research", "researchers", "results", "the"}
                and len(re.findall(r"\b[A-Za-z]+\b", preceding_text)) >= 60
                and len(re.findall(r"[.!?。！？](?:\s|$)", preceding_text)) >= 3
                and re.search(r"\b(?:results?|findings?|we\s+(?:show|find|found|report)|implications?)\b|结果|发现|表明", preceding_text, re.I)
            )
            if first_paragraph and (
                front_boundary.match(line) or keyword_line.match(line) or split_body_initial or split_word_boundary
            ):
                paragraph_end = index
                break
            if not line:
                if first_paragraph:
                    paragraph_end = index
                    break
                continue
            if not first_paragraph and (
                looks_like_author_line(line)
                or affiliation.search(line)
                or location_line.fullmatch(line)
                or front_matter.search(line)
            ):
                continue
            first_paragraph.append(line)

        if first_paragraph and paragraph_end is not None:
            paragraph_text = " ".join(first_paragraph)
            paragraph_text = re.sub(r"(?<=\w)-\s+(?=\w)", "", paragraph_text)
            paragraph_text = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", paragraph_text)
            paragraph_text = re.sub(r"\s+", " ", paragraph_text).strip()
            latin_words = re.findall(r"\b[A-Za-z]+\b", paragraph_text)
            cjk_count = len(re.findall(r"[\u4e00-\u9fff]", paragraph_text))
            sentences = len(re.findall(r"[.!?。！？](?:\s|$)", paragraph_text))
            scope_signal = re.search(
                r"\b(?:comprehensive\s+)?survey\s+of\s+(?:empirical\s+)?research\b|"
                r"\b(?:the\s+)?results?\s+of\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|several|multiple)\s+(?:experiments?|studies)\b|"
                r"\b(?:participants?|volunteers?|sample|dataset|data|"
                r"we\s+(?:present|use|used|train|trained|examin\w*|investigat\w*|"
                r"propose|argue|review|report|show|find)|this\s+(?:study|research|article|paper))\b|"
                r"参与者|志愿者|样本|数据|本研究|本文",
                paragraph_text,
                re.I,
            )
            outcome_signal = re.search(
                r"\b(?:results?|findings?|correlat\w*|effect\s+sizes?|accuracy|"
                r"predict\w*|demonstrat\w*|support\w*|indicat\w*|conclud\w*|"
                r"we\s+(?:show|find|found|report|argue|propose)|propos\w*)\b|"
                r"结果|发现|相关|效应|准确|预测|表明|指出|支持|提出|结论",
                paragraph_text,
                re.I,
            )
            review_signal = re.search(
                r"\b(?:we\s+(?:review|outline|discuss|examine|describe|present|introduce|"
                r"develop|propose|argue|illustrate|synthesize|organize|use)|"
                r"(?:this|the\s+present)\s+(?:article|paper|review)\s+"
                r"(?:reviews?|outlines?|discusses?|examines?|describes?|presents?|"
                r"introduces?|develops?|proposes?|argues?|illustrates?|synthesizes?|organizes?|uses?))\b",
                paragraph_text,
                re.I,
            )
            adequate_length = 60 <= len(latin_words) <= 250 or 100 <= cjk_count <= 600
            chinese_compound_abstract = (
                cjk_count >= 100
                and len(re.findall(r"[；;]", paragraph_text)) >= 2
            )
            next_body_text = any(
                line.strip()
                for line in lines[paragraph_end + 1:min(len(lines), paragraph_end + 20)]
            )
            if (
                adequate_length
                and (sentences >= 3 or chinese_compound_abstract)
                and scope_signal
                and (outcome_signal or review_signal)
                and next_body_text
            ):
                if (
                    Summarizer._is_future_plan_introduction(paragraph_text)
                    and not keyword_line.match(lines[paragraph_end])
                ):
                    return None
                return paragraph_text
            # Do not fall back to a larger title-to-heading block when a clear
            # first prose paragraph failed the stricter abstract checks.
            return None

        heading = re.compile(
            r"(?i)^\s*(?:(?:[ivxlcdm]+|\d+(?:\.\d+)*)[.)]?\s+)?"
            r"(?:introduction|background|literature\s+review|method(?:s|ology)?|"
            r"materials\s+and\s+methods?|results?|discussion|conclusions?|"
            r"引言|绪论|研究背景|研究方法|方法|研究结果|结果|讨论|结论)\s*\.?\s*$"
        )
        body_heading = next(
            (
                index for index in range(title_end + 1, front_page_end)
                if heading.match(lines[index]) or post_abstract_heading.match(lines[index])
            ),
            None,
        )
        generic_body_heading_found = False
        if body_heading is None:
            preceding_words = 0
            preceding_sentences = 0
            for index in range(title_end + 1, front_page_end):
                candidate_heading = lines[index].strip()
                heading_words = re.findall(r"[A-Za-z]+|[\u4e00-\u9fff]+", candidate_heading)
                heading_connectors = {
                    "a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with"
                }
                title_case_heading = all(
                    word[0].isupper() or word.casefold() in heading_connectors
                    for word in heading_words if word
                )
                prose_starters = {
                    "although", "because", "however", "our", "these", "they", "this", "those", "we"
                }
                dangling_words = heading_connectors | {
                    "are", "be", "been", "being", "can", "could", "has", "have", "is", "may", "might", "was", "were", "will", "would"
                }
                sentence_case_heading = (
                    bool(heading_words)
                    and heading_words[0].casefold() not in prose_starters
                    and heading_words[-1].casefold() not in dangling_words
                )
                heading_case = candidate_heading.isupper() or title_case_heading or sentence_case_heading
                if (
                    2 <= len(heading_words) <= 12
                    and len(candidate_heading) <= 100
                    and not re.search(r"[0-9,;:!?。！？@]", candidate_heading)
                    and not re.search(r"[.!?。！？]$", candidate_heading)
                    and re.match(r"^[A-Z\u4e00-\u9fff]", candidate_heading)
                    and heading_case
                    and preceding_words >= 60
                    and preceding_sentences >= 2
                ):
                    body_heading = index
                    generic_body_heading_found = True
                    break
                preceding_words += len(re.findall(r"\b[A-Za-z]+\b", lines[index]))
                preceding_sentences += len(re.findall(r"[.!?。！？](?:\s|$)", lines[index]))
        keyword_end = next(
            (index for index in range(title_end + 1, len(lines)) if keyword_line.match(lines[index])),
            None,
        )
        boundaries = [index for index in (body_heading, keyword_end) if index is not None]
        if not boundaries:
            return None

        block_end = min(boundaries)
        block = [line.strip() for line in lines[title_end + 1:block_end] if line.strip()]
        while block:
            first = block[0]
            words = re.findall(r"[A-Za-z]+", first)
            author_tokens = [
                token.strip(",;*†‡∗") for token in first.replace("&", " and ").split()
                if token.casefold() != "and"
                and not re.fullmatch(r"[0-9¹²³⁴⁵⁶⁷⁸⁹⁰]+", token.strip(",;*"))
            ]
            looks_like_author = (
                2 <= len(author_tokens) <= 14
                and not re.search(r"[.!?。！？]$", first)
                and all(
                    re.fullmatch(r"(?:[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)*\d*|[A-Z]\.\d*|[A-Z]{2,}\d*)", token)
                    for token in author_tokens
                )
            )
            looks_like_affiliation = (
                (len(first) < 500 and len(words) <= 80)
                and (
                    affiliation.search(first)
                    or re.search(r"\bkey\s+laboratory\b", first, re.I)
                )
                and not re.search(r"[.!?。！？]$", first)
            )
            if looks_like_author or looks_like_affiliation:
                block.pop(0)
                continue
            break
        if not block:
            return None

        abstract = " ".join(block)
        abstract = re.sub(r"(?<=\w)-\s+(?=\w)", "", abstract)
        abstract = abstract.translate(str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}))
        abstract = re.sub(r"\s+", " ", abstract).strip()
        words = re.findall(r"\b[A-Za-z]+\b", abstract)
        cjk_chars = re.findall(r"[\u4e00-\u9fff]", abstract)
        sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", abstract))
        markers = re.search(
            r"\b(?:research|study|studies|article|paper|investigat\w*|examin\w*|"
            r"we\s+(?:show|find|report|argue|propose|enumerate|discuss)|propos\w*|model|framework|results?)\b|"
            r"研究|实验|结果|发现|显示|提出|模型",
            abstract,
            re.I,
        )
        adequate_length = 60 <= len(words) <= 250 or 100 <= len(cjk_chars) <= 600
        if not (adequate_length and sentence_count >= 2 and (markers or generic_body_heading_found)):
            return None
        has_keyword_boundary = any(
            keyword_line.match(line) for line in lines[title_end + 1:]
        )
        if Summarizer._is_future_plan_introduction(abstract) and not has_keyword_boundary:
            return None
        return abstract

    @staticmethod
    def _unlabelled_pdf_abstract_with_continuation(
        first_page_text: str,
        next_page_text: str,
        next_page_layout: str,
        title: str,
    ) -> str | None:
        """Join an unlabelled abstract only across a clear page continuation."""
        abstract = Summarizer._unlabelled_text_front_page_abstract(first_page_text, title)
        if not abstract or re.search(r"[.!?。！？][\"'’”）)\]]?\s*$", abstract):
            return abstract

        lines = (next_page_layout or "").splitlines()
        first = next((index for index, line in enumerate(lines) if line.strip()), None)
        if first is None:
            return None

        if re.match(r"^\d{1,3}\s+[A-Z][A-Za-z,.'’& -]{4,}$", lines[first].strip()):
            first += 1
        while first < len(lines) and not lines[first].strip():
            first += 1
        if first >= len(lines) or not re.match(r"^[\"'“‘(]*[a-z]", lines[first].strip()):
            return None

        continuation_layout_lines = []
        index = first
        while index < len(lines) and lines[index].strip():
            continuation_layout_lines.append(lines[index].strip())
            index += 1
        if index >= len(lines) or not any(line.strip() for line in lines[index + 1:]):
            return None

        text_lines = (next_page_text or "").splitlines()
        text_first = next((i for i, line in enumerate(text_lines) if line.strip()), None)
        if text_first is None:
            return None
        if re.match(r"^\d{1,3}\s+[A-Z][A-Za-z,.'’& -]{4,}$", text_lines[text_first].strip()):
            text_first += 1
        text_continuation_lines = []
        for line in text_lines[text_first:]:
            if line.strip():
                text_continuation_lines.append(line.strip())
            if len(text_continuation_lines) == len(continuation_layout_lines):
                break
        if len(text_continuation_lines) != len(continuation_layout_lines):
            return None

        continuation = " ".join(text_continuation_lines)
        continuation = re.sub(r"(?<=\w)-\s+(?=\w)", "", continuation)
        if not re.search(r"[.!?。！？][\"'’”）)\]]?\s*$", continuation):
            return None

        combined = re.sub(r"\s+", " ", f"{abstract.rstrip()} {continuation}").strip()
        words = re.findall(r"\b[A-Za-z]+\b", combined)
        cjk_count = len(re.findall(r"[\u4e00-\u9fff]", combined))
        sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", combined))
        if not (60 <= len(words) <= 250 or 100 <= cjk_count <= 600) or sentence_count < 3:
            return None
        return combined

    @staticmethod
    def _unlabelled_front_page_abstract(layout_text: str, title: str) -> str | None:
        """Accept a long abstract block only when layout marks a clear body transition."""
        lines = (layout_text or "").splitlines()
        normalize = lambda value: re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", value.casefold())
        normalized_title = normalize(title)
        if not normalized_title:
            return None

        title_ends = []
        for start in range(len(lines)):
            candidate_lines = []
            for end in range(start, min(start + 12, len(lines))):
                if lines[end].strip():
                    candidate_lines.append(lines[end].strip())
                candidate = normalize(" ".join(candidate_lines))
                if normalized_title in candidate:
                    title_ends.append(end)
                    break
                if len(candidate) > len(normalized_title) + 40:
                    break
        if not title_ends:
            return None
        # A running header may repeat the title before references carried over
        # from the previous entry; use the later title block on the first page.
        title_end = max(title_ends)

        non_abstract_heading = re.compile(
            r"(?i)^\s*(?:glossary|contents|table\s+of\s+contents|further\s+reading|"
            r"references?|reference\s+list|bibliography)\s*:?\s*$"
        )
        abstract_start = None
        abstract_markers = re.compile(
            r"\b(?:investigat\w*|examin\w*|stud(?:y|ies)|experiments?|participants?|results?|findings?|"
            r"we (?:show|find|report|argue|propose)|propos\w*|present\w*|develop\w*|formulat\w*|"
            r"theor\w*|model|framework|this (?:paper|article))\b|研究|实验|参与者|结果|发现|显示|提出|理论|模型",
            re.I,
        )
        for index in range(title_end + 1, len(lines)):
            line = lines[index].strip()
            if non_abstract_heading.fullmatch(line):
                return None
            words = re.findall(r"[A-Za-z]+", line)
            cjk_chars = re.findall(r"[\u4e00-\u9fff]", line)
            marker_line = next(
                (i for i in range(index, min(index + 4, len(lines))) if abstract_markers.search(lines[i])),
                None,
            )
            if marker_line is not None:
                line_indent = len(lines[index]) - len(lines[index].lstrip())
                marker_indent = len(lines[marker_line]) - len(lines[marker_line].lstrip())
                has_enough_text = len(words) >= 10 or len(cjk_chars) >= 30
                if len(line) >= 70 and has_enough_text and abs(line_indent - marker_indent) <= 2:
                    abstract_start = index
                    break
        if abstract_start is None:
            return None

        abstract_indent = len(lines[abstract_start]) - len(lines[abstract_start].lstrip())
        body_start = None
        for index in range(abstract_start + 1, len(lines) - 1):
            if lines[index].strip() or lines[index + 1].strip():
                continue
            candidate = " ".join(
                line.strip() for line in lines[abstract_start:index] if line.strip()
            )
            candidate = re.sub(r"(?<=\w)-\s+(?=\w)", "", candidate)
            candidate = re.sub(r"\s+", " ", candidate).strip()
            words = re.findall(r"\b[A-Za-z]+\b", candidate)
            cjk_chars = re.findall(r"[\u4e00-\u9fff]", candidate)
            sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", candidate))
            if (60 <= len(words) <= 250 or 100 <= len(cjk_chars) <= 600) and sentence_count >= 2:
                body_start = index
                break
        if body_start is None:
            for index in range(abstract_start + 1, len(lines) - 1):
                fragment = re.sub(r"[^A-Za-z]", "", lines[index].strip())
                following = lines[index + 1].strip()
                candidate = " ".join(
                    line.strip() for line in lines[abstract_start:index] if line.strip()
                )
                candidate = re.sub(r"(?<=\w)-\s+(?=\w)", "", candidate)
                words = re.findall(r"\b[A-Za-z]+\b", candidate)
                sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", candidate))
                if (
                    len(fragment) <= 2
                    and following[:1].islower()
                    and 60 <= len(words) <= 250
                    and sentence_count >= 2
                ):
                    body_start = index
                    break
        for index in range(abstract_start + 1, len(lines)):
            if body_start is not None:
                break
            line = lines[index]
            indent = len(line) - len(line.lstrip())
            columns = [part.strip() for part in re.split(r"\s{3,}", line.strip())]
            two_column_line = len([part for part in columns if len(part) >= 20]) >= 2
            if indent <= abstract_indent - 3 and (len(line.strip()) >= 80 or two_column_line):
                body_start = index
                break
        if body_start is None:
            return None

        candidate_lines = lines[abstract_start:body_start]
        if any(
            len([part for part in re.split(r"\s{3,}", line.strip()) if len(part) >= 20]) >= 2
            for line in candidate_lines
        ):
            return None
        if any(
            line.strip()
            and len(line) - len(line.lstrip()) > abstract_indent + 12
            for line in candidate_lines
        ):
            return None
        abstract = " ".join(line.strip() for line in candidate_lines if line.strip())
        abstract = re.sub(r"(?<=\w)-\s+(?=\w)", "", abstract)
        abstract = abstract.translate(str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}))
        abstract = re.sub(r"\s+", " ", abstract).strip()
        words = re.findall(r"\b[A-Za-z]+\b", abstract)
        cjk_chars = re.findall(r"[\u4e00-\u9fff]", abstract)
        markers = re.search(
            r"\b(?:investigat\w*|examin\w*|stud(?:y|ies)|experiments?|participants?|results?|findings?|"
            r"we (?:show|find|report|argue|propose)|propos\w*|present\w*|develop\w*|formulat\w*|"
            r"theor\w*|model|framework|this (?:paper|article))\b",
            abstract,
            re.I,
        ) or re.search(r"研究|实验|参与者|结果|发现|显示|提出|理论|模型", abstract)
        adequate_length = 60 <= len(words) <= 250 or 100 <= len(cjk_chars) <= 600
        sentence_count = len(re.findall(r"[.!?。！？](?:\s|$)", abstract))
        if not (adequate_length and sentence_count >= 2 and markers):
            return None
        has_keyword_boundary = any(
            re.match(r"(?i)^\s*(?:keywords?|key\s+words|关键词|关键字)\s*[:：]", line)
            for line in lines[abstract_start:body_start]
        )
        if Summarizer._is_future_plan_introduction(abstract) and not has_keyword_boundary:
            return None
        return abstract

    def _text_file_abstract(
        self, text_path: Path, raw_path: str, titles: list[str], allow_unlabelled: bool = True
    ) -> dict[str, str | None]:
        try:
            with text_path.open("rb") as source_file:
                raw_text = source_file.read(self.TEXT_ABSTRACT_SCAN_CHARS)
            text = None
            for encoding in ("utf-8-sig", "utf-16", "gb18030"):
                try:
                    text = raw_text.decode(encoding)
                    break
                except (UnicodeError, LookupError):
                    continue
            if text is None:
                text = raw_text.decode("utf-8", errors="replace")
        except OSError as exc:
            return {
                "abstract": None,
                "path": raw_path,
                "error": str(exc),
                "error_code": "source-text-extraction-failed",
            }

        abstract = self._abstract_section(text)
        if not abstract and allow_unlabelled:
            for title in titles:
                abstract = self._unlabelled_text_front_page_abstract(text, title)
                if abstract:
                    break
        if abstract:
            if not self._abstract_meets_minimum(abstract):
                abstract = None
        if not abstract:
            return {
                "abstract": None,
                "path": Path(raw_path).as_posix(),
                "error": "全文 TXT 中没有找到满足边界与长度校验的摘要",
                "error_code": "source-text-abstract-not-found",
            }
        return {
            "abstract": abstract,
            "path": Path(raw_path).as_posix(),
            "error": None,
            "source_type": "text",
        }

    @staticmethod
    def _abstract_meets_minimum(abstract: str) -> bool:
        word_count = len(re.findall(r"\b[A-Za-z]+\b", abstract))
        cjk_count = len(re.findall(r"[\u4e00-\u9fff]", abstract))
        sentence_count = len(re.findall(r"[.!?。！？]", abstract))
        return (word_count >= 40 or cjk_count >= 40) and sentence_count >= 2

    @staticmethod
    def _xml_local_name(tag: object) -> str:
        return str(tag or "").rsplit("}", 1)[-1].casefold()

    def _xml_file_abstract(self, xml_path: Path, raw_path: str) -> dict[str, str | None]:
        try:
            with xml_path.open("rb") as source_file:
                raw_xml = source_file.read(self.XML_ABSTRACT_MAX_BYTES + 1)
        except OSError as exc:
            return {
                "abstract": None,
                "path": raw_path,
                "error": str(exc),
                "error_code": "source-xml-extraction-failed",
            }

        if len(raw_xml) > self.XML_ABSTRACT_MAX_BYTES:
            return {
                "abstract": None,
                "path": raw_path,
                "error": f"XML 超过摘要解析大小上限（{self.XML_ABSTRACT_MAX_BYTES} 字节）",
                "error_code": "source-xml-too-large",
            }
        try:
            xml_text = raw_xml.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            return {
                "abstract": None,
                "path": raw_path,
                "error": f"XML 仅接受有效 UTF-8 编码：{exc}",
                "error_code": "source-xml-encoding-unsupported",
            }
        if re.search(r"<!\s*ENTITY\b", xml_text, re.IGNORECASE):
            return {
                "abstract": None,
                "path": raw_path,
                "error": "XML 含实体声明，已拒绝解析",
                "error_code": "source-xml-unsafe-declaration",
            }
        safe_doctype = re.compile(
            r"<!DOCTYPE\s+[\w:.-]+(?:\s+SYSTEM\s+(?:'[^']*'|\"[^\"]*\")"
            r"|\s+PUBLIC\s+(?:'[^']*'|\"[^\"]*\")\s+(?:'[^']*'|\"[^\"]*\"))?\s*>",
            re.IGNORECASE,
        )
        xml_text = safe_doctype.sub("", xml_text)
        if re.search(r"<!\s*DOCTYPE\b", xml_text, re.IGNORECASE):
            return {
                "abstract": None,
                "path": raw_path,
                "error": "XML 含无法安全处理的 DTD 声明，已拒绝解析",
                "error_code": "source-xml-unsafe-declaration",
            }
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            return {
                "abstract": None,
                "path": raw_path,
                "error": f"XML 格式无效：{exc}",
                "error_code": "source-xml-parse-failed",
            }

        candidates: list[str] = []
        bioc_passages = []
        for element in root.iter():
            if self._xml_local_name(element.tag) != "passage":
                continue
            infons = {
                child.attrib.get("key", "").casefold(): " ".join("".join(child.itertext()).split())
                for child in element
                if self._xml_local_name(child.tag) == "infon"
            }
            if (
                infons.get("type", "").casefold() == "abstract"
                or infons.get("section_type", "").casefold() == "abstract"
            ):
                passage_text = next(
                    (" ".join("".join(child.itertext()).split()) for child in element
                     if self._xml_local_name(child.tag) == "text"),
                    "",
                )
                if passage_text:
                    bioc_passages.append(passage_text)
        if bioc_passages:
            candidates.append(" ".join(bioc_passages))

        for element in root.iter():
            if self._xml_local_name(element.tag) != "abstract":
                continue
            abstract_type = str(element.attrib.get("abstract-type") or "").casefold()
            if abstract_type in {"graphical", "toc", "teaser"}:
                continue
            paragraphs = [
                " ".join("".join(child.itertext()).split())
                for child in element.iter()
                if self._xml_local_name(child.tag) in {"title", "p"}
            ]
            abstract = " ".join(part for part in paragraphs if part)
            if abstract:
                candidates.append(abstract)

        for abstract in candidates:
            if self._abstract_meets_minimum(abstract):
                return {
                    "abstract": abstract,
                    "path": Path(raw_path).as_posix(),
                    "error": None,
                    "source_type": "xml",
                }
        return {
            "abstract": None,
            "path": Path(raw_path).as_posix(),
            "error": "XML 中没有找到通过长度和句数校验的明确摘要节点",
            "error_code": "source-xml-abstract-not-found",
        }

    def _companion_source_text_abstract(
        self,
        source: dict,
        metadata: dict,
        root: Path,
        titles: list[str],
        allow_unlabelled: bool = True,
    ) -> dict[str, str | None] | None:
        source_id = str(metadata.get("id") or source.get("id") or "").strip()
        if source_id.startswith("source."):
            source_slug = source_id.removeprefix("source.")
        else:
            source_slug = Path(str(source.get("file") or "")).stem
        if not source_slug:
            return None

        relative_paths = (
            Path("raw") / f"{source_slug}-zotero-fulltext.txt",
            Path("raw/papers") / f"{source_slug}-zotero-fulltext.txt",
        )
        for raw_path in relative_paths:
            text_path = (root / raw_path).resolve()
            try:
                text_path.relative_to(root)
            except ValueError:
                continue
            if not text_path.is_file():
                continue
            result = self._text_file_abstract(
                text_path, raw_path.as_posix(), titles, allow_unlabelled=allow_unlabelled
            )
            if result.get("abstract"):
                return result
        return None

    def _bound_source_abstract(
        self,
        manager: WikiSourceManager,
        item_key: str,
        allow_unlabelled: bool = True,
    ) -> dict[str, str | None] | None:
        matches = [
            source for source in manager.list()
            if str(source.get("zotero_item_key") or "").upper() == item_key.upper()
        ]
        if len(matches) != 1:
            return None

        source_path = manager.sources_dir / matches[0]["file"]
        metadata, _ = frontmatter(source_path.read_text(encoding="utf-8"))
        title_candidates = [metadata.get("title"), matches[0].get("title")]
        aliases = metadata.get("aliases") or []
        title_candidates.extend(aliases if isinstance(aliases, list) else [aliases])
        titles = list(dict.fromkeys(
            str(title).strip() for title in title_candidates if str(title or "").strip()
        ))
        raw_path = str(metadata.get("raw_path") or "").strip()
        suffix = Path(raw_path).suffix.lower()
        if not raw_path or suffix not in {".pdf", ".txt", ".xml", ".nxml", ".jats"}:
            return None

        root = manager.wiki_root.resolve()
        source_file = (root / raw_path).resolve()
        try:
            source_file.relative_to(root)
        except ValueError:
            return None
        if not source_file.is_file():
            return None

        if suffix == ".txt":
            return self._text_file_abstract(
                source_file, raw_path, titles, allow_unlabelled=allow_unlabelled
            )
        if suffix in {".xml", ".nxml", ".jats"}:
            return self._xml_file_abstract(source_file, raw_path)

        mapping_corrupted = False

        def discard_mapping_artifact(candidate: str | None) -> str | None:
            nonlocal mapping_corrupted
            if candidate and self._abstract_appears_ocr_corrupted(candidate):
                mapping_corrupted = True
                return None
            return candidate

        extracted = self._extract_pdf(
            str(source_file), max_pages=self.PDF_ABSTRACT_SCAN_PAGES
        )
        if not extracted.get("success"):
            text_fallback = self._companion_source_text_abstract(
                matches[0], metadata, root, titles, allow_unlabelled=allow_unlabelled
            )
            if text_fallback and text_fallback.get("abstract"):
                return text_fallback
            return {
                "abstract": None,
                "path": raw_path,
                "error": str(extracted.get("error") or "PDF 文本提取失败"),
                "error_code": "source-pdf-extraction-failed",
            }
        spacing_corrupted = False
        text_layer_pages = [
            *(extracted.get("page_texts") or []),
            *(extracted.get("pdfplumber_page_texts") or []),
            *(extracted.get("layout_page_texts") or []),
        ]
        has_readable_text_layer = any(
            len(re.findall(r"[A-Za-z0-9]", str(page))) >= 40
            or len(re.findall(r"[\u4e00-\u9fff]", str(page))) >= 20
            for page in text_layer_pages
        )
        abstract = self._select_pdf_page_abstract(
            extracted.get("page_texts") or [],
            extracted.get("pdfplumber_page_texts") or [],
            extracted.get("column_page_abstracts") or [],
        )
        abstract = discard_mapping_artifact(abstract)
        if abstract and self._has_suspicious_latin_letter_spacing(abstract):
            spacing_corrupted = True
            abstract = None
        if not abstract:
            layout_pages = extracted.get("layout_page_texts") or []
            text_pages = extracted.get("pdfplumber_page_texts") or extracted.get("page_texts") or []
            if layout_pages and text_pages:
                abstract = self._labeled_layout_abstract(text_pages[0], layout_pages[0])
                abstract = discard_mapping_artifact(abstract)
        if abstract and self._has_suspicious_latin_letter_spacing(abstract):
            spacing_corrupted = True
            abstract = None
        if not abstract and allow_unlabelled:
            page_texts = extracted.get("page_texts") or []
            layout_pages = extracted.get("layout_page_texts") or []
            for page_index, page_text in enumerate(page_texts):
                for title in titles:
                    abstract = self._unlabelled_text_front_page_abstract(page_text, title)
                    if abstract and not re.search(r"[.!?。！？][\"'’”）)\]]?\s*$", abstract):
                        if page_index + 1 < len(layout_pages):
                            abstract = self._unlabelled_pdf_abstract_with_continuation(
                                page_text,
                                page_texts[page_index + 1],
                                layout_pages[page_index + 1],
                                title,
                            )
                        else:
                            abstract = None
                    abstract = discard_mapping_artifact(abstract)
                    if abstract:
                        break
                if abstract:
                    break
        if abstract and self._has_suspicious_latin_letter_spacing(abstract):
            spacing_corrupted = True
            abstract = None
        if not abstract and allow_unlabelled:
            layout_pages = extracted.get("layout_page_texts") or []
            if layout_pages:
                for title in titles:
                    abstract = self._unlabelled_front_page_abstract(layout_pages[0], title)
                    abstract = discard_mapping_artifact(abstract)
                    if abstract:
                        break
        if abstract and self._has_suspicious_latin_letter_spacing(abstract):
            spacing_corrupted = True
            abstract = None
        ocr_result = None
        if not abstract:
            text_fallback = self._companion_source_text_abstract(
                matches[0], metadata, root, titles, allow_unlabelled=allow_unlabelled
            )
            if text_fallback and text_fallback.get("abstract"):
                clean_fallback = discard_mapping_artifact(text_fallback.get("abstract"))
                if clean_fallback:
                    return text_fallback

        if not abstract and (spacing_corrupted or mapping_corrupted or not has_readable_text_layer):
            ocr_result = self._extract_pdf(
                str(source_file), ocr=True, max_pages=self.PDF_ABSTRACT_SCAN_PAGES
            )
            if not ocr_result.get("success"):
                error_code = "source-pdf-text-mapping-corrupted" if mapping_corrupted else "source-pdf-ocr-failed"
                error_message = str(ocr_result.get("error") or "PDF OCR 失败")
                if mapping_corrupted:
                    error_message = f"PDF 摘要文本疑似含有字体映射数字残留，OCR 回退失败：{error_message}"
                return {
                    "abstract": None,
                    "path": raw_path,
                    "error": error_message,
                    "error_code": error_code,
                }
            ocr_pages = [
                str(page.get("text") or "") for page in ocr_result.get("image_ocr") or []
            ]
            abstract = self._pdf_text_abstract(ocr_pages)
            abstract = discard_mapping_artifact(abstract)
            if abstract and self._has_suspicious_latin_letter_spacing(abstract):
                spacing_corrupted = True
                abstract = None
        if not abstract:
            if mapping_corrupted:
                ocr_note = str((ocr_result or {}).get("image_ocr_error") or "")
                message = "PDF 摘要文本疑似含有字体映射数字残留；未将损坏候选交给模型。"
                if ocr_note:
                    message = f"{message} OCR 回退不可用：{ocr_note}"
                return {
                    "abstract": None,
                    "path": Path(raw_path).as_posix(),
                    "error": message,
                    "error_code": "source-pdf-text-mapping-corrupted",
                }
            if spacing_corrupted:
                ocr_note = str((ocr_result or {}).get("image_ocr_error") or "")
                message = "PDF 摘要文本存在连续孤立拉丁字母，疑似词内空格损坏；该候选未作为模型证据。"
                if ocr_note:
                    message = f"{message} OCR 回退不可用：{ocr_note}"
                return {
                    "abstract": None,
                    "path": Path(raw_path).as_posix(),
                    "error": message,
                    "error_code": "source-pdf-text-spacing-corrupted",
                }
            return {
                "abstract": None,
                "path": Path(raw_path).as_posix(),
                "error": str((ocr_result or {}).get("image_ocr_error") or "前几页未识别到可用摘要"),
                "error_code": "source-pdf-ocr-failed" if (ocr_result or {}).get("image_ocr_error") else "source-pdf-abstract-not-found",
            }
        return {
            "abstract": abstract,
            "path": Path(raw_path).as_posix(),
            "error": None,
            "source_type": "pdf",
        }

    def _basic_info_rows(self, meta: dict, source_id: str, title: str, paper_type: str, importance: str) -> list[str]:
        authors = meta.get("author") or meta.get("authors")
        year = meta.get("year") or meta.get("date")
        venue = meta.get("journal") or meta.get("container_title") or meta.get("book_title") or meta.get("publisher")
        doi = meta.get("doi") or meta.get("DOI")
        pmid = meta.get("pmid") or meta.get("PMID")
        url = meta.get("url") or meta.get("URL")
        keywords = meta.get("keywords") or meta.get("tags")
        zk = meta.get("zotero_item_key") or ""
        return [
            f"| 题名 | {self._safe(title, source_id)} |",
            f"| 作者 | {self._safe(authors)} |",
            f"| 年份 | {self._safe(year)} |",
            f"| 来源 | {self._safe(venue)} |",
            f"| DOI | {self._safe(doi)} |",
            f"| PMID | {self._safe(pmid)} |",
            f"| URL | {self._safe(url)} |",
            f"| Zotero item key | `{zk or '未提取'}` |",
            f"| 自动类型线索 | **{paper_type}** |",
            f"| 自动优先级线索 | **{importance}** |",
            f"| 关键词 | {self._safe(keywords)} |",
        ]

    def _sections_for_type(self, paper_type: str) -> list[str]:
        if paper_type == "review":
            return ["科学问题", "主要发现", "结果解释"]
        if paper_type in {"theory", "book"}:
            return ["科学问题", "主要观点"]
        return ["科学问题", "研究方法", "主要发现", "结果解释"]

    def summarize(
        self,
        item_key: str,
        abstract: str | None = None,
    ) -> dict:
        requested_key = str(item_key or "").strip().upper()
        if not requested_key:
            return {"success": False, "action": "summarize", "error": "Zotero item key is required"}

        manager = WikiSourceManager(self.cfg)
        item = manager.zotero_item(requested_key)
        if not item:
            return {
                "success": False,
                "action": "summarize",
                "item_key": requested_key,
                "error": f"Zotero item not found or unavailable: {requested_key}",
            }

        bibliography = self._bibliography(item)
        item_type = bibliography.get("zotero_item_type") or "unknown"
        if self._source_type(str(item_type), bibliography.get("title") or "") is None:
            return {
                "success": False,
                "action": "summarize",
                "item_key": item["key"],
                "bibliography": bibliography,
                "error": f"unsupported Zotero item type for academic source summary: {item_type}",
                "errors": [{"code": "unsupported-zotero-item-type", "message": "该 Zotero 原生类型不支持生成学术 source 摘要"}],
            }
        attachment = manager.pdf(item["key"])
        argument_abstract = self._normalize_abstract(abstract)
        raw_zotero_abstract = (item.get("data") or {}).get("abstractNote")
        zotero_abstract_missing_sentinel = self._is_abstract_sentinel(raw_zotero_abstract)
        zotero_abstract = self._normalize_abstract(raw_zotero_abstract)
        zotero_abstract_truncated = self._abstract_appears_truncated(zotero_abstract)
        zotero_abstract_ocr_corrupted = self._abstract_appears_ocr_corrupted(zotero_abstract)
        zotero_abstract_non_substantive = self._is_non_substantive_abstract(
            zotero_abstract,
            title=bibliography.get("title"),
        )
        usable_zotero_abstract = (
            zotero_abstract
            if not zotero_abstract_truncated and not zotero_abstract_ocr_corrupted
            and not zotero_abstract_non_substantive
            else ""
        )
        zotero_abstract_brief = self._is_brief_abstract(usable_zotero_abstract)
        source_evidence = None
        if not argument_abstract and (
            not zotero_abstract or zotero_abstract_truncated or zotero_abstract_ocr_corrupted
            or zotero_abstract_non_substantive or zotero_abstract_brief
        ):
            source_evidence = self._bound_source_abstract(
                manager,
                item["key"],
                allow_unlabelled=True,
            )
        source_abstract = source_evidence.get("abstract") if source_evidence else None
        source_abstract_ocr_corrupted = bool(
            self._abstract_appears_ocr_corrupted(source_abstract or "")
            or (source_evidence or {}).get("error_code") == "source-pdf-text-mapping-corrupted"
        )
        if source_abstract_ocr_corrupted and source_evidence:
            source_evidence = {
                **source_evidence,
                "abstract": None,
                "error": "绑定来源文件中的摘要文本疑似含有 PDF 提取损坏，未将其用于生成摘要",
                "error_code": "source-abstract-ocr-corrupted",
            }
            source_abstract = None
        zotero_abstract_incomplete_vs_source = bool(
            not argument_abstract
            and usable_zotero_abstract
            and zotero_abstract_brief
            and source_abstract
            and self._source_abstract_is_materially_richer(source_abstract, usable_zotero_abstract)
        )
        use_source_abstract = bool(source_abstract and (not usable_zotero_abstract or zotero_abstract_incomplete_vs_source))
        evidence = argument_abstract or (source_abstract if use_source_abstract else usable_zotero_abstract) or ""
        abstract_source = (
            "argument_abstract" if argument_abstract else
            f"source_{source_evidence.get('source_type', 'pdf')}_abstract" if use_source_abstract and source_evidence else
            "zotero_abstract" if usable_zotero_abstract else
            f"source_{source_evidence.get('source_type', 'pdf')}_abstract" if source_abstract and source_evidence else None
        )
        result = {
            "success": False,
            "action": "summarize",
            "item_key": item["key"],
            "input_priority": ["argument_abstract", "zotero_abstract", "bound_source_pdf_text_or_xml_abstract"],
            "abstract_source": abstract_source,
            "zotero_abstract": zotero_abstract or None,
            "zotero_abstract_truncated": zotero_abstract_truncated,
            "zotero_abstract_ocr_corrupted": zotero_abstract_ocr_corrupted,
            "source_abstract_ocr_corrupted": source_abstract_ocr_corrupted,
            "zotero_abstract_non_substantive": zotero_abstract_non_substantive,
            "zotero_abstract_incomplete_vs_source": zotero_abstract_incomplete_vs_source,
            "abstract_evidence_path": source_evidence.get("path") if use_source_abstract and source_evidence else None,
            "yaml": self._yaml(item, bibliography, attachment, evidence),
            "bibliography": bibliography,
            "abstract": evidence or None,
            "zotero_attachment": attachment,
            "deepseek": {"model": (self.cfg.get("summarize") or self.cfg.get("deepseek") or {}).get("model"), "success": False},
            "one_sentence_summary": None,
            "key_points": [],
            "errors": [],
        }
        if not evidence:
            if zotero_abstract_truncated:
                result["error"] = (
                    "Zotero abstract appears truncated and no complete abstract was found in the uniquely bound source PDF, TXT, or XML; provide a verified --abstract"
                )
            elif zotero_abstract_ocr_corrupted:
                result["error"] = (
                    "Zotero abstract appears OCR-corrupted and no clean abstract was found in the uniquely bound source PDF, TXT, or XML; provide a verified --abstract"
                )
            elif zotero_abstract_non_substantive:
                result["error"] = (
                    "Zotero abstract is bibliographic or otherwise non-substantive and no substantive abstract was found in the uniquely bound source PDF, TXT, or XML; provide a verified --abstract"
                )
            else:
                result["error"] = "No abstract found in Zotero or the uniquely bound source PDF/TXT/XML; provide --abstract to summarize"
            result["errors"].append(result["error"])
            if zotero_abstract_truncated:
                result["errors"].append({
                    "code": "zotero-abstract-truncated",
                    "message": "Zotero abstract appears truncated; it was not used as complete evidence.",
                })
            if zotero_abstract_ocr_corrupted:
                result["errors"].append({
                    "code": "zotero-abstract-ocr-corrupted",
                    "message": "Zotero abstract appears OCR-corrupted; it was not used as complete evidence.",
                })
            if zotero_abstract_non_substantive:
                result["errors"].append({
                    "code": "zotero-abstract-non-substantive",
                    "message": "Zotero abstract is a section listing, publisher blurb, or otherwise non-substantive text rather than summary evidence.",
                })
            if zotero_abstract_missing_sentinel:
                result["errors"].append({
                    "code": "zotero-abstract-missing-sentinel",
                    "message": "Zotero abstract contains a null-like sentinel rather than summary text.",
                })
            if source_evidence and source_evidence.get("error"):
                result["errors"].append({
                    "code": source_evidence.get("error_code") or "source-file-abstract-not-found",
                    "message": source_evidence["error"],
                })
            return result

        try:
            generated = self._call_deepseek(evidence)
        except RuntimeError as exc:
            result["error"] = str(exc)
            result["errors"].append(str(exc))
            return result

        result.update(generated)
        result["deepseek"]["success"] = True
        result["success"] = True
        return result

    @staticmethod
    def _normalize_abstract(value: object) -> str:
        """Treat common serialized null markers as missing abstract values."""
        text = str(value or "").strip()
        if Summarizer._is_abstract_sentinel(text):
            return ""
        return text

    @staticmethod
    def _abstract_appears_truncated(text: str) -> bool:
        if not text:
            return False
        if re.search(r"(?:展开全部|显示全部|阅读全文|继续阅读)", text, re.IGNORECASE):
            return True
        if re.search(r"(?:\.{3,}|…+|⋯+)\s*$", text):
            return True

        pairs = {"(": ")", "[": "]", "{": "}", "（": "）", "［": "］", "【": "】"}
        reverse_pairs = {closer: opener for opener, closer in pairs.items()}
        openers = []
        for char in text:
            if char in pairs:
                openers.append(char)
            elif char in reverse_pairs and openers and openers[-1] == reverse_pairs[char]:
                openers.pop()
        if openers:
            return True

        # A one-letter suffix after a hyphen is a common mid-word truncation.
        if re.search(r"\b[A-Za-z]{2,}[-‐‑–][A-Za-z]\s*$", text):
            return True

        # Zotero previews can cut off in the middle of an English word.
        if len(text) >= 100 and re.search(r"\s+[a-z]\s*$", text):
            return True

        # Common Chinese conjunctions and unfinished phrase heads signal a cut-off abstract.
        return bool(re.search(r"(?:共同|并且|以及|包括|例如|其中|及其|或者|和|与|及|或|但|而|当|在|对|为|是|的)\s*$", text))

    @staticmethod
    def _is_abstract_sentinel(value: object) -> bool:
        return str(value or "").strip().casefold() in {"null", "none", "undefined", "n/a", "na", "nil"}

    @staticmethod
    def _is_non_substantive_abstract(text: str, title: str | None = None) -> bool:
        normalized = " ".join(str(text or "").split())
        link_only_patterns = (
            r"(?:https?://|www\.)[^\s<>]+",
            r"\[[^\]]{1,300}\]\((?:https?://|www\.)[^)\s]+\)",
            r"<a\b[^>]*>.*?</a>",
        )
        if any(re.fullmatch(pattern, normalized, re.IGNORECASE) for pattern in link_only_patterns):
            return True

        compact_text = re.sub(r"[^a-z0-9]", "", normalized.casefold())
        compact_title = re.sub(r"[^a-z0-9]", "", str(title or "").casefold())
        if compact_title and re.fullmatch(re.escape(compact_title) + r"\d{1,3}", compact_text):
            return True
        if re.match(
            r"^(?:this\s+)?(?:chapter|book|article|report)\s+contains\s+(?:sections?|chapters?)\s+titled\s*:",
            normalized,
            re.IGNORECASE,
        ):
            return True
        if re.fullmatch(
            r"[\"“]?.{3,240}?[\"”]?\s+published\s+on\s+by\s+[^.!?]{2,120}[.!]?",
            normalized,
            re.IGNORECASE,
        ):
            return True

        title_text = " ".join(str(title or "").casefold().split())
        if any(term in title_text for term in ("biography", "autobiography", "memoir", "传记", "自传", "回忆录")):
            return False

        chinese_biography_markers = (
            r"(?:出生于|生于)",
            r"毕业于",
            r"获[^。；]{0,24}(?:博士|硕士)学位",
            r"(?:曾任|现任|任)[^。；]{0,32}(?:教授|研究员|主席|主任|院长)",
            r"\b\d{4}\s*[—–-]\s*\d{4}\b",
            r"(?:社会学家|心理学家|历史学家|教育学家|作家)",
        )
        if sum(bool(re.search(pattern, normalized)) for pattern in chinese_biography_markers) >= 3:
            return True

        english_biography_markers = (
            r"\bborn\s+(?:in|on)\b",
            r"\bgraduated\s+from\b",
            r"\b(?:received|earned)\s+(?:his|her|their)\s+(?:ph\.?d\.?|doctorate|master'?s degree)\b",
            r"\b(?:served|worked)\s+as\s+(?:a|an)\s+(?:professor|researcher|chair|president)\b",
            r"\bprofessor\s+at\b",
            r"\b\d{4}\s*[—–-]\s*\d{4}\b",
        )
        return sum(bool(re.search(pattern, normalized, re.IGNORECASE)) for pattern in english_biography_markers) >= 3

    @staticmethod
    def _abstract_sentence_count(text: str) -> int:
        return len(re.findall(r"[.!?。！？](?:\s|$)", str(text or "").strip()))

    @classmethod
    def _is_brief_abstract(cls, text: str) -> bool:
        return bool(text) and len(text) <= cls.BRIEF_ZOTERO_ABSTRACT_MAX_CHARS and cls._abstract_sentence_count(text) <= 2

    @classmethod
    def _source_abstract_is_materially_richer(cls, candidate: str, zotero_abstract: str) -> bool:
        if len(candidate) < cls.RICHER_SOURCE_ABSTRACT_MIN_CHARS:
            return False
        if len(candidate) < len(zotero_abstract) * 2:
            return False
        return cls._abstract_sentence_count(candidate) >= cls._abstract_sentence_count(zotero_abstract) + 2

    @staticmethod
    def _abstract_appears_ocr_corrupted(text: str) -> bool:
        normalized = " ".join(str(text or "").split())
        if len(normalized) < 80:
            return False
        if re.search(r"/H\d{3,}\b", normalized):
            return True
        known_compounds = {"alpha", "beta", "covid", "delta", "gamma", "model", "phase", "study", "version"}
        candidates = re.findall(r"\b([a-z]{3,})\d+([a-z]{2,})\b", normalized)
        return any(prefix.casefold() not in known_compounds for prefix, _suffix in candidates)


def _first(content: str, key: str) -> str | None:
    meta, _ = frontmatter(content)
    return meta.get(key)
