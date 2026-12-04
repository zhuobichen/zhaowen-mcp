"""scan_stale · 陈旧数值残留扫描。

论文里那些"改过一个数、但别处没改全"的残留，是数值一致性审计里最容易漏的一类：
正文写了新值，摘要或表注还留着旧值，两边都读得通，只有逐处扫才能发现。

但"旧值出现"不等于"错了"：订正叙述里必须提到旧值（"由 10064 订正为 8188"）。
本模块因此不替你判定，只做两件事：

1. 找出旧值的**每一处**出现，连上下文一起给出；
2. 命中 `allowed_patterns` 的标为"预期引用"，其余标为"意外残留"。

判定权仍在你：`allowed_patterns` 没有默认值，你不写，所有出现都算残留。
宁可多报一条让你看一眼，也不要默默放行。
"""

from __future__ import annotations

import re

from pydantic import BaseModel

from .result import CheckItem, CheckReport, Verdict

_NUM_RE = re.compile(r"^-?\d[\d,]*\.?\d*$")


class StalePair(BaseModel):
    """一个"旧值 → 新值"的替换关系。"""

    old: str
    new: str
    note: str = ""
    allowed_patterns: list[str] = []
    """上下文命中任一正则，视为预期引用（如订正叙述、对比表）。"""


def _is_number(s: str) -> bool:
    return bool(_NUM_RE.match(s.strip().replace(",", "")))


def _pattern(s: str) -> re.Pattern[str]:
    s = s.strip()
    if _is_number(s):
        body = re.escape(s.replace(",", ""))
        # 数字边界；同时容忍论文里的千分位写法
        return re.compile(rf"(?<![\d.]){body}(?![\d.])")
    return re.compile(re.escape(s))


def _context(paper: str, pos: int, span: int, window: int) -> str:
    lo = max(0, pos - window)
    hi = min(len(paper), pos + span + window)
    snippet = paper[lo:hi].replace("\n", " ")
    return re.sub(r"\s+", " ", snippet).strip()


def scan_stale(
    paper: str,
    pairs: list[StalePair],
    window: int = 40,
    max_show: int = 5,
) -> CheckReport:
    """扫旧值残留。"""
    report = CheckReport(tool="scan_stale")

    if not paper.strip():
        report.add(
            CheckItem(
                name="（论文正文）",
                verdict=Verdict.UNKNOWN,
                reason="论文为空或读不到，无法扫描残留",
            )
        )
        return report

    if not pairs:
        report.add(
            CheckItem(
                name="（旧值清单）",
                verdict=Verdict.UNKNOWN,
                reason="没有提供任何旧值→新值映射——这不是通过，是没检查",
            )
        )
        return report

    for p in pairs:
        pat = _pattern(p.old)
        hops = list(pat.finditer(paper))

        if not hops:
            report.add(
                CheckItem(
                    name=f"{p.old} → {p.new}",
                    verdict=Verdict.PASS,
                    actual="0 处",
                    detail=p.note,
                )
            )
            continue

        allow_res = [re.compile(a) for a in p.allowed_patterns]
        expected: list[str] = []
        leaked: list[str] = []
        for m in hops:
            ctx = _context(paper, m.start(), m.end() - m.start(), window)
            if any(r.search(ctx) for r in allow_res):
                expected.append(ctx)
            else:
                leaked.append(ctx)

        if leaked:
            shown = " ｜ ".join(leaked[:max_show])
            more = f"（另有 {len(leaked) - max_show} 处未列出）" if len(leaked) > max_show else ""
            report.add(
                CheckItem(
                    name=f"{p.old} → {p.new}",
                    verdict=Verdict.FAIL,
                    expected=p.new,
                    actual=f"残留 {len(leaked)} 处",
                    detail=f"{shown}{more}",
                    reason=p.note,
                )
            )
        else:
            report.add(
                CheckItem(
                    name=f"{p.old} → {p.new}",
                    verdict=Verdict.PASS,
                    expected=p.new,
                    actual="0 处残留",
                    detail=f"另有 {len(expected)} 处为预期引用（订正叙述/对比表）",
                    reason=p.note,
                )
            )

    return report
