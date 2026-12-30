"""semantic_scholar.py - Semantic Scholar 检索器"""

from __future__ import annotations

from http import HTTPStatus
import time
from typing import List

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from researcher.search.base import BaseSearcher, Paper


class SemanticScholarSearcher(BaseSearcher):
    """英文文献检索器（Semantic Scholar API）"""

    name = "semantic_scholar"

    SEARCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
    BATCH_URL = "https://api.semanticscholar.org/graph/v1/paper/batch"
    FIELDS = (
        "paperId,authors,year,title,venue,citationCount,"
        "journal,externalIds,url,abstract"
    )

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        sem_cfg = cfg.get("search", cfg).get("semantic_scholar", {})
        self.request_interval = sem_cfg.get("request_interval", 0.5)
        self.api_key = str(sem_cfg.get("api_key") or "").strip()
        self.fields = sem_cfg.get("fields", self.FIELDS)

        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        retry = Retry(
            total=3, backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504],
        )
        self.session.mount("https://", HTTPAdapter(max_retries=retry))

    def search(self, **kwargs) -> List[Paper]:
        """检索 Semantic Scholar

        kwargs:
            keyword: 关键词
            limit: 最大结果数（默认 20）
            year_min / year_max: 年份范围
            title / author / venue / doi: 暂未直接用（SemSch API 主要支持 keyword + year）
        """
        keyword = kwargs.get("keyword", "")
        limit = kwargs.get("limit", 20)
        year_min = kwargs.get("year_min")
        year_max = kwargs.get("year_max")
        if not keyword:
            return []

        if not self.api_key or self.api_key.startswith("${"):
            raise RuntimeError("Semantic Scholar 检索需要 SEMANTIC_SCHOLAR_API_KEY")

        params = {
            "query": keyword,
            "limit": min(limit, 100),
            "fields": self.fields,
        }
        if year_min or year_max:
            y_low = year_min or ""
            y_high = year_max or ""
            params["year"] = f"{y_low}-{y_high}"

        try:
            resp = self.session.get(
                self.SEARCH_URL, params=params, headers={"x-api-key": self.api_key},
                timeout=30, allow_redirects=False,
            )
            if not 200 <= resp.status_code < 300:
                try:
                    phrase = HTTPStatus(resp.status_code).phrase
                except ValueError:
                    phrase = ""
                raise RuntimeError(f"Semantic Scholar API 请求失败（HTTP {resp.status_code} {phrase}）")
            data = resp.json()
        except (requests.RequestException, ValueError):
            raise RuntimeError("Semantic Scholar API 请求或响应解析失败") from None
        if not isinstance(data, dict) or not isinstance(data.get("data"), list) or data.get("error"):
            raise RuntimeError("Semantic Scholar API 未返回文献列表")

        time.sleep(self.request_interval)
        papers = []
        for item in data.get("data", []):
            if not isinstance(item, dict):
                raise RuntimeError("Semantic Scholar 返回的题录格式错误")
            creators = item.get("authors") or []
            ext = item.get("externalIds") or {}
            if not isinstance(ext, dict) or not isinstance(creators, list) or any(not isinstance(a, dict) for a in creators):
                raise RuntimeError("Semantic Scholar 返回的题录格式错误")
            authors = [a["name"] for a in creators if a.get("name")]
            papers.append(Paper(
                title=item.get("title", ""),
                authors=authors,
                year=item.get("year"),
                venue=item.get("venue") or item.get("journal", ""),
                doi=ext.get("DOI", ""),
                url=item.get("url", ""),
                abstract=item.get("abstract", "") or "",
                citation_count=item.get("citationCount", 0) or 0,
                source=self.name,
                paper_id=item.get("paperId", ""),
                external_ids=ext,
            ))
        return papers
