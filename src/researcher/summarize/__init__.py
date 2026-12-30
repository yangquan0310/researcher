"""summarize/ - 单篇机械提取报告（基于规则分类 + 关键内容提取）

工具边界：返字段、返路径，不攥写 narrative。
"""

from researcher.summarize.summarizer import Summarizer

__all__ = ["Summarizer"]
