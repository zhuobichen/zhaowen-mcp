"""文本渲染辅助：中英文混排的列宽对齐。

不是装饰。校验报告是要逐行核对的，列错位会让人漏看一行。
"""

from __future__ import annotations

import unicodedata


def _width(ch: str) -> int:
    """单字符显示宽度：东亚宽字符占 2 列。"""
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def text_width(s: str) -> int:
    return sum(_width(ch) for ch in s)


def pad(s: str, width: int) -> str:
    """右侧补空格到指定显示宽度；超宽不截断。"""
    gap = width - text_width(s)
    return s + " " * gap if gap > 0 else s
