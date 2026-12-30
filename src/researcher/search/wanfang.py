"""万方数据检索。关键词和详情返回题录，向量检索返回可追溯的命中句。"""

from __future__ import annotations

from dataclasses import dataclass

import requests

from researcher.search.base import BaseSearcher, Paper


_COLLECTIONS = {
    "OpenPeriodical", "OpenPeriodicalChi", "OpenPeriodicalEng", "OpenThesis",
    "OpenConference", "OpenPatent", "OpenClaw", "OpenCstad", "OpenStandard",
    "OpenMagazine", "OpenMeeting", "OpenNstr", "OpenVideo", "OpenFZLocalChronicle",
    "OpenFZLocalChronicleItem",
}
_FULLTEXT = {
    "OpenPeriodicalFulltext": "OpenPeriodical",
    "OpenThesisFulltext": "OpenThesis",
    "OpenConferenceFulltext": "OpenConference",
    "OpenPatentFulltext": "OpenPatent",
    "OpenClawFulltext": "OpenClaw",
    "OpenStandardFulltext": "OpenStandard",
    "OpenLocalchronicleFulltext": "OpenFZLocalChronicle",
}


@dataclass
class _SentenceHit(Paper):
    sentence_id: str = ""
    matched_sentence: str = ""

    def to_dict(self) -> dict:
        return {
            **super().to_dict(),
            "sentenceId": self.sentence_id,
            "matchedSentence": self.matched_sentence,
        }


def _unpack(value):
    """解开详情和全文接口返回的带类型字段，保留多值的原有顺序。"""
    if isinstance(value, dict):
        for key in ("stringValue", "numberValue", "listValue", "values"):
            if key in value:
                return _unpack(value[key])
        return None
    if isinstance(value, list):
        return [_unpack(v) for v in value]
    return value


def _texts(value) -> list[str]:
    values = value if isinstance(value, list) else [value]
    return [str(v).strip() for v in values if isinstance(v, (str, int, float)) and str(v).strip()]


def _first(value) -> str:
    return next(iter(_texts(value)), "")


def _integer(value) -> int | None:
    try:
        return int(value)
    except (ValueError, TypeError, OverflowError):
        return None


def _collection(resource: str, collections: list[str]) -> str:
    """把全文库、期刊子库及方志类型映射至详情库，并检查来源是否匹配。"""
    candidates = {_FULLTEXT.get(name, name) for name in collections}
    if not resource and len(candidates) == 1:
        return next(iter(candidates))
    aliases = {
        "localchronicle": "OpenFZLocalChronicle",
        "localchronicleitem": "OpenFZLocalChronicleItem",
    }
    expected = aliases.get(resource.lower(), "Open" + resource)
    if expected == "OpenPeriodical" and candidates.intersection({"OpenPeriodicalChi", "OpenPeriodicalEng"}):
        return next(iter(candidates)) if len(candidates) == 1 else expected
    if expected not in candidates:
        raise ValueError("万方文献类型与请求的资源库不符")
    return expected


def _paper(doc: dict, collections: list[str], *, vector: bool = False) -> Paper:
    if not isinstance(doc, dict):
        raise ValueError("万方文献记录格式异常")
    kind = doc.get("resourceType") or doc.get("resource_type") or ""
    # 关键词响应的 fields 可能为空，题录位于 Periodical、Thesis 等同名对象中。
    raw = doc.get(kind) or doc.get("fields")
    if not isinstance(raw, dict) or not raw:
        raise ValueError("万方文献记录缺少字段")
    fields = {name: _unpack(value) for name, value in raw.items()}
    resource = _first(fields.get("Type")) if vector else kind
    collection = _collection(resource or kind or _first(fields.get("Type")), collections)
    identifier = _first(fields.get("Id")) or _first(doc.get("id"))
    doc_id = identifier.split("^", 1)[0] if vector else identifier
    if not doc_id:
        raise ValueError("万方文献记录缺少文献 ID")
    ids = {"Wanfang": doc_id, "WanfangCollection": collection}
    year = _integer(fields.get("PublishYear"))
    if vector:
        sentence = _first(fields.get("__sentence__"))
        if not sentence:
            raise ValueError("万方语义检索记录缺少命中句")
        return _SentenceHit(
            source="wanfang", paper_id=doc_id, external_ids=ids, year=year,
            sentence_id=identifier, matched_sentence=sentence,
        )
    title = _first(fields.get("Title"))
    if not title:
        raise ValueError("万方文献记录缺少题名")
    venue = _first(fields.get("PeriodicalTitle")) or _first(fields.get("MeetingTitle"))
    if collection == "OpenThesis":
        venue = _first(fields.get("OriginalOrganization"))
    doi = _first(fields.get("DOI"))
    if doi:
        ids["DOI"] = doi
    url = _first(fields.get("ThirdPartyUrl"))
    return Paper(
        source="wanfang", paper_id=doc_id, external_ids=ids,
        title=title, authors=_texts(fields.get("Creator")), year=year, venue=venue,
        abstract=_first(fields.get("Abstract")), doi=doi,
        url=url if url.startswith(("https://", "http://")) else "",
        citation_count=_integer(fields.get("CitedCount")) or 0,
    )


class WanfangSearcher(BaseSearcher):
    """用万方应用密钥访问指定接口，禁止自动重定向及隐式的详情请求。"""

    name = "wanfang"
    API_URL = "https://api.wfdata.com"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self.settings = cfg.get("search", cfg).get(self.name, {})
        self.session = requests.Session()

    @property
    def default_limit(self) -> int:
        rows = self.settings.get("rows")
        if type(rows) is not int or not 1 <= rows <= 50:
            raise ValueError("search.wanfang.rows 须为 1 至 50 的整数")
        return rows

    def _check_key(self) -> str:
        key = self.settings.get("app_key", "").strip()
        if not key:
            raise ValueError("万方检索需要配置 WFDATA_APP_KEY")
        return key

    def _post(self, path: str, payload: dict) -> dict:
        key = self._check_key()
        timeout = self.settings.get("timeout")
        if type(timeout) not in (int, float) or timeout <= 0:
            raise ValueError("search.wanfang.timeout 须为正数")
        try:
            response = self.session.post(
                self.API_URL + path, json=payload, headers={"X-App-Key": key},
                timeout=timeout, allow_redirects=False,
            )
        except requests.RequestException:
            raise RuntimeError("万方请求失败，请检查网络或超时设置") from None
        # 错误响应可能回显应用密钥和账户信息，仅保留状态和已知的错误类别。
        if not 200 <= response.status_code < 300:
            reason = ""
            if response.status_code == 403:
                try:
                    error = response.json()
                except ValueError:
                    error = None
                if isinstance(error, dict) and error.get("code") == "AUTH_PAYMENT_FAILED":
                    reason = "，AUTH_PAYMENT_FAILED，请检查万方账户的计费状态"
            raise RuntimeError(f"万方请求失败（HTTP {response.status_code}{reason}）")
        try:
            data = response.json()
        except ValueError:
            raise RuntimeError("万方返回了无效的 JSON") from None
        if (not isinstance(data, dict) or data.get("success") is False or data.get("error")
                or data.get("code") not in (None, 0, "0", 200, "200")):
            raise RuntimeError("万方接口返回错误")
        return data

    def get_doc(self, collection: str, doc_id: str) -> Paper:
        """查询单条文献，不接受句子编号。"""
        if collection not in _COLLECTIONS or not doc_id.strip() or "^" in doc_id:
            raise ValueError("请提供有效的万方资源库及文献 ID")
        doc = self._post("/openwanfang/getDoc", {"collection": collection, "id": doc_id})
        paper = _paper(doc, [collection])
        if paper.paper_id != doc_id:
            raise ValueError("万方返回的文献 ID 与请求不符")
        return paper

    def search(self, **kwargs) -> list[Paper]:
        if kwargs.get("doc_id") is not None:
            return [self.get_doc(kwargs.get("collection"), kwargs["doc_id"])]
        keyword = (kwargs.get("keyword") or "").strip()
        if not keyword:
            raise ValueError("万方检索需要关键词")
        self._check_key()
        vector = kwargs.get("vector", False)
        setting = "vector_collections" if vector else "collections"
        collections = kwargs.get("collections", self.settings.get(setting))
        allowed = _FULLTEXT if vector else _COLLECTIONS
        if (not isinstance(collections, list) or not collections
                or any(c not in allowed for c in collections)):
            raise ValueError("万方资源库名无效或与检索方式不匹配")
        limit = min(kwargs["limit"] if "limit" in kwargs else self.default_limit, 50)
        if limit < 1:
            raise ValueError("万方检索结果数必须为正整数")
        if vector:
            path = "/vectorsearch/query"
            payload = {
                "collections": collections,
                "vectorParameter": {
                    "vector_field": "SentenceVec", "vector_value": keyword, "top_n": limit,
                },
            }
        else:
            path = "/openwanfang/getQuery"
            start = kwargs.get("start", 0)
            if start < 0:
                raise ValueError("万方起始位置不能为负数")
            low, high = kwargs.get("year_min"), kwargs.get("year_max")
            if low is not None or high is not None:
                keyword = f"({keyword}) AND PublishYear:[{low or '*'} TO {high or '*'}]"
            payload = {"collections": collections, "query": keyword, "rows": limit, "start": start}
        data = self._post(path, payload)
        docs = data.get("documents")
        if not isinstance(docs, list):
            raise ValueError("万方检索响应缺少文献列表")
        return [_paper(doc, collections, vector=vector) for doc in docs[:limit]]
