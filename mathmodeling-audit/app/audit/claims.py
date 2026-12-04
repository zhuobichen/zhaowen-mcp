"""audit_claims · 论文数值与权威来源的一致性审计。

原实现是 `测试_研赛2026D/_交付/程序/d_audit_paper.py`：345 行 Python，
28 个检查项硬编码在 `(论文里该怎么写, 权威值, 说明)` 三元组里。

本模块把**机制**抽出来，**判据**交给输入：

    claim = {"label": "问题二架次数", "expect": "36", "authority": "36"}

这样同一份代码能审计 A 题、B 题、D 题，判据由 skill 或题目的
`claims.json` 提供。数字匹配带边界，避免 `36` 命中 `136` / `3600` / `3.6`。
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel

from .result import CheckItem, CheckReport, Verdict

MatchMode = Literal["auto", "number", "substring", "regex"]

_NUM_RE = re.compile(r"^-?\d[\d,]*\.?\d*$")
# 论文里的一个数值 token：支持千分位与负号，前后不得紧邻数字或小数点
_TOKEN_RE = re.compile(r"(?<![\d.])-?\d[\d,]*(?:\.\d+)?(?![\d.])")


def _normalize_number(s: str) -> str:
    """去掉千分位逗号与尾随 `.0`，便于 `36` 与 `36.0` 相等。"""
    t = s.strip().replace(",", "")
    if re.fullmatch(r"-?\d+\.0+", t):
        t = t.split(".")[0]
    return t


def _to_float(s: str) -> float | None:
    try:
        return float(s.strip().replace(",", ""))
    except (TypeError, ValueError):
        return None


def _num_equal(a: str, b: str, tolerance: float = 0.0) -> bool:
    """数值等价：`7.280` 与 `7.28`、`36` 与 `36.0` 都算相等。

    `tolerance` 是相对容差。权威值常常是全精度（`229.3339398384599`），
    论文里是四舍五入（`229.334`），这时需要给一点容差才比得上。
    """
    fa, fb = _to_float(a), _to_float(b)
    if fa is not None and fb is not None:
        tol = tolerance if tolerance > 0 else 1e-9
        return abs(fa - fb) <= tol * max(1.0, abs(fa), abs(fb))
    return a.strip() == b.strip()


class Claim(BaseModel):
    """一条待核对的断言。"""

    label: str
    expect: str
    """论文里应当出现的表述。"""
    authority: str = ""
    """权威值（来自 out_*.json / logs / 手算）。留空则只检查 expect 是否出现。"""
    match: MatchMode = "auto"
    tolerance: float = 0.0
    """相对容差（0.001 = 0.1%）。权威值全精度、论文里四舍五入时给一点。"""
    note: str = ""


def _mode(c: Claim) -> MatchMode:
    if c.match != "auto":
        return c.match
    return "number" if _NUM_RE.match(_normalize_number(c.expect)) else "substring"


def _find(paper: str, needle: str, mode: MatchMode, tolerance: float = 0.0) -> list[int]:
    """返回命中位置列表。"""
    if mode == "regex":
        return [m.start() for m in re.finditer(needle, paper)]

    if mode == "substring":
        return [m.start() for m in re.finditer(re.escape(needle), paper)]

    # number：按**数值**比较，而不是按字面量。
    # 论文写 7.28、清单写 7.280，是同一个数；写 36 与 36.0 同理。
    target = _to_float(needle)
    if target is None:
        return [m.start() for m in re.finditer(re.escape(needle), paper)]

    tol = tolerance if tolerance > 0 else 1e-9
    hits: list[int] = []
    for m in _TOKEN_RE.finditer(paper):
        tok = m.group().replace(",", "")
        try:
            v = float(tok)
        except ValueError:
            continue
        if abs(v - target) <= tol * max(1.0, abs(v), abs(target)):
            hits.append(m.start())
    return hits


def audit_claims(paper: str, claims: list[Claim], subject: str = "") -> CheckReport:
    """逐条核对。"""
    report = CheckReport(tool="audit_claims", subject=subject)

    if not paper.strip():
        report.add(
            CheckItem(
                name="（论文正文）",
                verdict=Verdict.UNKNOWN,
                reason="论文为空或读不到，无法核对任何数值",
            )
        )
        return report

    if not claims:
        report.add(
            CheckItem(
                name="（claims 清单）",
                verdict=Verdict.UNKNOWN,
                reason="没有提供任何待核对项——这不是通过，是没检查",
            )
        )
        return report

    for c in claims:
        mode = _mode(c)
        hits = _find(paper, c.expect, mode, c.tolerance)

        if not hits:
            report.add(
                CheckItem(
                    name=c.label,
                    verdict=Verdict.FAIL,
                    expected=c.expect,
                    actual="（未出现）",
                    detail=f"论文中找不到 {c.expect!r}",
                    reason=c.note,
                )
            )
            continue

        authority = (c.authority or "").strip()
        if not authority:
            report.add(
                CheckItem(
                    name=c.label,
                    verdict=Verdict.PASS,
                    expected=c.expect,
                    actual=f"{c.expect}（{len(hits)} 处）",
                )
            )
            continue

        if _num_equal(authority, c.expect, c.tolerance):
            report.add(
                CheckItem(
                    name=c.label,
                    verdict=Verdict.PASS,
                    expected=c.expect,
                    actual=f"{c.expect}（{len(hits)} 处）",
                    detail=c.note,
                )
            )
        else:
            # 论文里写的是 expect，但权威值是 authority —— 两边打架
            report.add(
                CheckItem(
                    name=c.label,
                    verdict=Verdict.FAIL,
                    expected=authority,
                    actual=c.expect,
                    detail=f"论文写 {c.expect}，权威值 {authority}",
                    reason=c.note,
                )
            )

    return report
