"""论文规范化与格式校验的 MCP 封装。

这两个能力本来就在 `app/utils/` 里（`PaperNormalizer` / `PaperValidator`），
组件化改造时它们被埋在 `postprocess` 和 `paper_post` 阶段里。
这里把入口提出来，让 Agent 不跑整条流水线也能单独用。

**与审计工具的区别**：`audit_paper_structure` 是"查"，这里两个是"改"和"判格式"。
规范化（改）默认只返回结果、不落盘——写文件是不可逆动作，由调用方决定。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..utils.paper_normalizer import PaperNormalizer
from ..utils.paper_validator import PaperValidator
from .result import CheckItem, CheckReport, Verdict


def validate_paper_format(md: str, work_dir: str | None = None) -> tuple[CheckReport, dict[str, Any]]:
    """跑 `PaperValidator`，把结果转成三态报告。

    `work_dir` 用于检查图片文件是否存在；不传时按当前目录算，
    此时图片缺失类错误可能会出现假阴性（图在别处），报告里会注明。
    """
    report = CheckReport(tool="validate_paper_format")
    if not md.strip():
        report.add(
            CheckItem(name="（正文）", verdict=Verdict.UNKNOWN, reason="正文为空，无法校验格式")
        )
        return report, {"score": None}

    base = Path(work_dir) if work_dir else Path.cwd()
    try:
        res = PaperValidator(base).validate(md)
    except Exception as e:  # noqa: BLE001 — 校验器自己崩了，是没检查成
        report.add(
            CheckItem(name="（校验器）", verdict=Verdict.UNKNOWN, reason=f"校验器执行失败: {e}")
        )
        return report, {"score": None}

    for err in res.errors:
        report.add(
            CheckItem(
                name=f"{err.section or '（全局）'} · {err.error_type}",
                verdict=Verdict.FAIL,
                actual=err.message,
                detail=err.fix_suggestion,
            )
        )

    # 警告合成一条：25 条各占一行会把报告冲得没法看，而不阻塞的项本来也不需要逐行核对
    if res.warnings:
        shown = "；".join(res.warnings[:5])
        more = f"（另有 {len(res.warnings) - 5} 条）" if len(res.warnings) > 5 else ""
        report.add(
            CheckItem(
                name=f"格式警告 ×{len(res.warnings)}",
                verdict=Verdict.UNKNOWN,
                actual="不阻塞",
                detail=f"{shown}{more}",
                reason="格式校验的警告项：不阻塞，但需人看一眼",
                allowed_skip=True,
            )
        )

    if not res.errors and not res.warnings:
        report.add(
            CheckItem(
                name="格式完整性",
                verdict=Verdict.PASS,
                actual=f"评分 {res.score:.0f}/100",
                detail="无错误、无警告",
            )
        )

    meta = {
        "score": res.score,
        "errors": res.error_count,
        "warnings": res.warning_count,
        "work_dir_used": str(base),
        "image_check_reliable": bool(work_dir),
    }
    return report, meta


def normalize_paper(md: str) -> dict[str, Any]:
    """跑 `PaperNormalizer`，返回规范化后的内容与改动清单。

    **不写文件**：调用方拿到 `normalized` 后自己决定是否落盘。
    """
    if not md.strip():
        return {"ok": False, "error": "正文为空", "normalized": md, "fixes": []}
    try:
        res = PaperNormalizer().normalize(md)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"规范化失败: {e}", "normalized": md, "fixes": []}

    return {
        "ok": True,
        "changed": res.has_changes,
        "normalized": res.normalized_content,
        "fixes": list(res.fixes_applied),
        "warnings": list(res.warnings),
    }
