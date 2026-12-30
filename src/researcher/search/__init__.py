"""文献检索统一入口，支持万方、Semantic Scholar 和 arXiv。"""

from researcher.search.base import BaseSearcher, Paper
from researcher.search.semantic_scholar import SemanticScholarSearcher
from researcher.search.wanfang import WanfangSearcher
from researcher.search.arxiv import ArxivSearcher
from researcher.search.manager import SearchManager

__all__ = [
    "BaseSearcher",
    "Paper",
    "SemanticScholarSearcher",
    "WanfangSearcher",
    "ArxivSearcher",
    "SearchManager",
]