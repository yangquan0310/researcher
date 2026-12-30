"""manager.py - SearchManager（编排器：选 source + 调 searcher 检索）"""

from __future__ import annotations

import re
from typing import List

from researcher.search.base import BaseSearcher, Paper
from researcher.search.semantic_scholar import SemanticScholarSearcher
from researcher.search.wanfang import WanfangSearcher
from researcher.search.arxiv import ArxivSearcher


class SearchManager:
    """搜索 source 编排器：选 source，不调 API

    真正的检索文献由 BaseSearcher 子类的 search(**kwargs) 完成。
    """

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.sources: dict[str, BaseSearcher] = {
            "semantic_scholar": SemanticScholarSearcher(cfg),
            "wanfang": WanfangSearcher(cfg),
            "arxiv": ArxivSearcher(cfg),
        }

    def pick(self, source: str | None = None, **kwargs) -> BaseSearcher:
        """选 source

        Args:
            source: 指定 source 名（如 "wanfang"）；None 则自动路由
            **kwargs: 用于自动路由的辅助参数（keyword）

        Returns:
            BaseSearcher 实例
        """
        if source:
            if source not in self.sources:
                raise ValueError(f"未知 source: {source}（可选: {list(self.sources.keys())}）")
            return self.sources[source]
        primary, _ = self._route(kwargs.get("keyword", ""))
        return primary

    def search(self, **kwargs) -> dict:
        """统一入口：自动路由 + fallback，不读取或写入本地 wiki。

        kwargs:
            keyword: 检索关键词
            source: 指定 source（可选，覆盖自动路由）
            sources: 多源列表（可选）
            limit: 最大结果数
            year_min / year_max: 年份范围
        """
        if "source" in kwargs:
            # 单源
            source = kwargs.pop("source")
            papers, removed = self.deduplicate(self.pick(source).search(**kwargs))
            return {
                "success": True,
                "primary_engine": source,
                "fallback_used": None,
                "deduplicated_count": removed,
                "papers": [p.to_dict() for p in papers],
            }

        if "sources" in kwargs:
            # 发出请求前先核对全部来源，避免部分检索后才发现无效来源。
            sources = kwargs.pop("sources")
            if not sources or any(not name for name in sources):
                raise ValueError("检索来源不能为空")
            searchers = [self.pick(name) for name in dict.fromkeys(sources)]
            all_papers = []
            for searcher in searchers:
                all_papers.extend(searcher.search(**kwargs))
            unique, removed = self.deduplicate(all_papers)
            return {
                "success": True,
                "primary_engine": "multi",
                "fallback_used": None,
                "deduplicated_count": removed,
                "papers": [p.to_dict() for p in unique],
            }

        # 自动路由 + fallback
        keyword = kwargs.get("keyword", "")
        primary, fallback = self._route(keyword)
        papers = primary.search(**kwargs)
        limit = kwargs.get("limit")
        if limit is None:
            limit = primary.default_limit if isinstance(primary, WanfangSearcher) else 20
        fallback_used = None
        if fallback and len(papers) < limit:
            extra = fallback.search(**{**kwargs, "limit": limit - len(papers)})
            papers.extend(extra)
            fallback_used = fallback.name

        papers, removed = self.deduplicate(papers)

        return {
            "success": True,
            "primary_engine": primary.name,
            "fallback_used": fallback_used,
            "papers_count": len(papers),
            "deduplicated_count": removed,
            "papers": [p.to_dict() for p in papers],
        }

    # === 内部方法 ===

    def deduplicate(self, papers: List[Paper]) -> tuple[List[Paper], int]:
        """按 DOI、稳定 ID、规范化题名依序去重，保留首次获得的结果。"""
        unique: list[Paper] = []
        seen: set[str] = set()
        for paper in papers:
            key = self._paper_identity(paper)
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            unique.append(paper)
        return unique, len(papers) - len(unique)

    def _paper_identity(self, paper: Paper) -> str:
        doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", (paper.doi or "").strip(), flags=re.I)
        if doi:
            return f"doi:{doi.lower()}"
        if paper.paper_id:
            collection = paper.external_ids.get("WanfangCollection", "")
            return f"id:{paper.source}:{collection}:{paper.paper_id.strip().lower()}"
        title = re.sub(r"[^\w\u4e00-\u9fff]+", "", (paper.title or "").lower())
        return f"title:{title}" if title else ""

    def _route(self, keyword: str) -> tuple[BaseSearcher, BaseSearcher | None]:
        """中文先查万方，数理或预印本词先查 arXiv，其他英文只查 Semantic Scholar。"""
        scholar = self.sources["semantic_scholar"]
        if self._chinese(keyword):
            return self.sources["wanfang"], scholar
        if self._arxiv(keyword):
            return self.sources["arxiv"], scholar
        return scholar, None

    def _chinese(self, text: str) -> bool:
        return bool(re.search(r"[\u4e00-\u9fff]", text))

    _ARXIV_PATTERNS = [
        r"\btheorem\b", r"\bconjecture\b", r"\bmanifold\b", r"\btopology\b",
        r"\bhomotopy\b", r"\bgroup\s+theory\b", r"\bquantum\b",
        r"\bhamiltonian\b", r"\bschroedinger\b", r"\bschrödinger\b",
        r"\barxiv\b", r"\bpreprint\b", r"\bcosmology\b", r"\bmanifold\s+learning\b",
        r"\bgeometric\s+deep\s+learning\b", r"\btopological\s+data\s+analysis\b",
    ]

    def _arxiv(self, keyword: str) -> bool:
        if self._chinese(keyword):
            return False
        kw = keyword.lower()
        return any(re.search(p, kw) for p in self._ARXIV_PATTERNS)
