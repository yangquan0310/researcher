"""manage/ - researcher wiki 工作台

只动 wiki 这一侧，不调 Zotero 或外部同步服务。
"""

from scripts.manage.manager import WikiSourceManager

__all__ = ["WikiSourceManager"]
