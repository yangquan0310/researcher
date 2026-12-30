"""文献检索统一入口，支持万方、Semantic Scholar 和 arXiv。"""

from scripts.search.base import BaseSearcher, Paper
from scripts.search.semantic_scholar import SemanticScholarSearcher
from scripts.search.wanfang import WanfangSearcher
from scripts.search.arxiv import ArxivSearcher
from scripts.search.manager import SearchManager

__all__ = [
    "BaseSearcher",
    "Paper",
    "SemanticScholarSearcher",
    "WanfangSearcher",
    "ArxivSearcher",
    "SearchManager",
]