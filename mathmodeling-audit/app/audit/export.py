"""导出（md → docx/pdf）的 MCP 封装。

`md_2_docx` / `md_2_pdf` 是既有实现，依赖 pandoc（pypandoc 自带二进制）。
这里只做两件事：按 task_id 定位产物、**导出前后校验 res.md 没被改写**。

为什么要校验：`md_2_docx` 为 pandoc 转换会把 HTML 表格换成 `[TABLE_n]` 占位符，
历史上曾**写回 res.md 且不还原**，导致交付物永久丢表（约 9400 字符）。
现在主流程靠 artifact 内容重写恢复了，但那是编排层的事；这里直接调用，
不能假设上游一定做了恢复——所以自己兜一层。

延迟 import：`common_utils` 一上来就拉 pypandoc / 模板配置，
缺环境时不该让整个 MCP server 起不来。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def _work_dir(task_id: str) -> Path | None:
    try:
        from ..utils.common_utils import get_work_dir

        return Path(get_work_dir(task_id))
    except Exception:  # noqa: BLE001
        return None


def export_paper(task_id: str, fmt: str = "docx") -> dict[str, Any]:
    """把 work_dir 下的 res.md 导出为 docx 或 pdf。

    Returns:
        {"ok", "path", "md_restored", "error"?}
    """
    fmt = (fmt or "docx").lower()
    if fmt not in ("docx", "pdf"):
        return {"ok": False, "error": f"fmt 只支持 docx/pdf，收到 {fmt!r}"}

    wd = _work_dir(task_id)
    if wd is None:
        return {"ok": False, "error": f"取不到 task_id={task_id!r} 的工作目录"}
    md_path = wd / "res.md"
    if not md_path.exists():
        return {"ok": False, "error": f"找不到 {md_path}"}

    original = md_path.read_text(encoding="utf-8")

    try:
        from ..utils.common_utils import md_2_docx, md_2_pdf
    except Exception as e:  # noqa: BLE001 — 缺 pandoc / 依赖
        return {"ok": False, "error": f"导出模块不可用（缺 pandoc 或依赖）: {e}"}

    out: Any = None
    err: str = ""
    try:
        out = md_2_docx(task_id) if fmt == "docx" else md_2_pdf(task_id)
    except Exception as e:  # noqa: BLE001
        err = f"导出失败: {e}"

    # 无论成败，都检查 res.md 是否被上游改写；改了就从内存还原
    md_restored = False
    try:
        if md_path.read_text(encoding="utf-8") != original:
            md_path.write_text(original, encoding="utf-8")
            md_restored = True
    except OSError:
        pass

    if err:
        return {"ok": False, "error": err, "md_restored": md_restored}

    produced = wd / ("res.docx" if fmt == "docx" else "res.pdf")
    return {
        "ok": True,
        "path": str(produced if produced.exists() else (out or produced)),
        "md_restored": md_restored,
        "note": "md_restored=true 表示导出过程改写了 res.md，已还原",
    }
