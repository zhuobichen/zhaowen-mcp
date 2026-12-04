"""scan_orphan_numbers · 孤立数值扫描。

`audit_claims` 只能查"某个数在不在"。它查不了反方向的问题：
**论文里冒出来一个数，而它根本不该存在。**

这类错误的典型形态：算子改动后旧结果没删干净、把某个中间值手抄进正文、
把"约"写成精确值。它们不会让任何断言失败，只会安静地多出一个数。

原项目 D 题用 `logs/num_scan.txt` 做这件事（284 行，逐个数给出现次数与上下文）。
本模块把它通用化。

**这个工具只挑刺，不判生死。** 孤立数值可以合法（推导中间值、引用、常数），
所以默认把它们标为提示（`allowed_skip=True`），不阻塞；
要严格模式就传 `strict=True`，那时它们算没验（按不通过处理）。
"""

from __future__ import annotations

import re

from pydantic import BaseModel

from .claims import _TOKEN_RE, _to_float
from .result import CheckItem, CheckReport, Verdict


class Orphan(BaseModel):
    raw: str
    count: int
    first_pos: int
    context: str


def _extract(
    paper: str,
    known: set[float],
    min_value: float,
    ignore_res: list[re.Pattern[str]],
    context_len: int,
) -> list[Orphan]:
    seen: dict[str, dict] = {}

    for m in _TOKEN_RE.finditer(paper):
        raw = m.group()
        v = _to_float(raw)
        if v is None:
            continue
        if abs(v) < min_value:
            continue
        if any(abs(v - k) <= 1e-9 * max(1.0, abs(v), abs(k)) for k in known):
            continue

        lo = max(0, m.start() - context_len)
        hi = min(len(paper), m.end() + context_len)
        ctx = re.sub(r"\s+", " ", paper[lo:hi]).strip()
        if any(r.search(ctx) for r in ignore_res):
            continue

        key = raw.replace(",", "")
        if key in seen:
            seen[key]["count"] += 1
        else:
            seen[key] = {"raw": raw, "count": 1, "first_pos": m.start(), "context": ctx}

    return [Orphan(**d) for d in seen.values()]


def scan_orphan_numbers(
    paper: str,
    known_values: list[str],
    min_value: float = 100.0,
    min_occurrences: int = 1,
    ignore_patterns: list[str] = [],
    context_len: int = 30,
    strict: bool = False,
    max_show: int = 15,
) -> CheckReport:
    """扫出没有权威来源的数值。"""
    report = CheckReport(tool="scan_orphan_numbers")

    if not paper.strip():
        report.add(
            CheckItem(
                name="（论文正文）",
                verdict=Verdict.UNKNOWN,
                reason="论文为空或读不到，无法扫描",
            )
        )
        return report

    if not known_values:
        report.add(
            CheckItem(
                name="（权威值集合）",
                verdict=Verdict.UNKNOWN,
                reason="没给任何权威值——全篇数字都会被判为孤立，这不是检查",
            )
        )
        return report

    known = {v for v in (_to_float(x) for x in known_values) if v is not None}
    orphans = _extract(paper, known, min_value, [re.compile(p) for p in ignore_patterns], context_len)
    orphans = [o for o in orphans if o.count >= min_occurrences]
    orphans.sort(key=lambda o: (-o.count, o.first_pos))

    if not orphans:
        report.add(
            CheckItem(
                name=f"孤立数值（|值| ≥ {min_value:g}）",
                verdict=Verdict.PASS,
                actual="0 个",
                detail="扫描范围内每个数都能在权威值集合里找到",
            )
        )
        return report

    for o in orphans:
        report.add(
            CheckItem(
                name=f"{o.raw} ×{o.count}",
                verdict=Verdict.UNKNOWN,
                actual=f"首见第 {o.first_pos} 字符",
                detail=o.context,
                reason="论文里出现、但不在给定的权威值集合中——请确认它的来源",
                allowed_skip=not strict,
            )
        )

    if len(orphans) > max_show:
        report.add(
            CheckItem(
                name=f"（另有 {len(orphans) - max_show} 个未列出）",
                verdict=Verdict.PASS,
                actual="",
                detail="缩小 min_value 或补全 known_values 后再扫",
            )
        )

    return report
