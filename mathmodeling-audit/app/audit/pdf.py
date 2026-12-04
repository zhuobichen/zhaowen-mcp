"""PDF 题目抽取的 MCP 封装。

原来的 `app/utils/pdf_parser.py` 有两件事：抽文本、抽图片并用多模态识别。
这里先只暴露**文本抽取**：它是纯函数、可测、不依赖模型 key。
图片识别需要 VLM（`recognize_images`），缺 key 时会失败，不适合做成
"看起来能用、实际没配"的工具——那正是这个项目反复强调的
「没检查成 ≠ 检查通过」要避免的形态。

模块级不 import `pdf_parser`：它一上来就 `from app.config.setting import settings`，
没有 .env 时会在这里就炸。延迟到函数内 import，让"没装依赖/没配环境"变成
一个可读的错误，而不是整个 MCP server 起不来。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def extract_pdf_text(pdf_path: str) -> dict[str, Any]:
    """抽 PDF 的文字层，返回正文与字数。

    注意：**公式常常是图片**，文字层抽不到。缺的公式要靠多模态识别补，
    本工具不做（见模块说明）。
    """
    p = Path(pdf_path).expanduser()
    if not p.exists():
        return {"ok": False, "error": f"文件不存在: {pdf_path}"}
    if not p.is_file():
        return {"ok": False, "error": f"不是普通文件: {pdf_path}"}

    try:
        from ..utils.pdf_parser import extract_text_from_pdf
    except Exception as e:  # noqa: BLE001 — 缺依赖或 settings 未配置
        return {"ok": False, "error": f"pdf_parser 不可用（缺依赖或未配置环境）: {e}"}

    try:
        text = extract_text_from_pdf(str(p))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"抽取失败: {e}"}

    return {
        "ok": True,
        "path": str(p),
        "chars": len(text),
        "text": text,
        "note": "只包含文字层；公式/图表若为图片，此处抽不到",
    }
