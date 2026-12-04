"""三态校验结果。

这是从原 `gate.py` 里保留下来的唯一一个哲学：**没检查成 ≠ 检查通过**。

一个校验项只有四种真实结局：

===============  ==========================================  ==============
结局             含义                                        旧式二值实现
===============  ==========================================  ==============
PASS             有证据支持                                  通过
FAIL             有证据反对                                  不通过
UNKNOWN          没能检查（文件读不到 / 权威值缺失 / 解析失败）  **静默当成通过**
UNKNOWN+skip     合法空集（本题就没有这张表）                  同上
===============  ==========================================  ==============

`UNKNOWN` 默认按不通过处理（fail-closed）。只有明确标记 `allowed_skip=True`
的合法空集才放行，但它仍然是 `UNKNOWN`，不会被伪装成 `PASS`。
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class Verdict(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


class CheckItem(BaseModel):
    """一个校验项。"""

    name: str
    verdict: Verdict = Verdict.PASS
    expected: str = ""
    actual: str = ""
    detail: str = ""
    reason: str = ""
    allowed_skip: bool = False

    def __str__(self) -> str:
        mark = {
            Verdict.PASS: "PASS",
            Verdict.FAIL: "FAIL",
            Verdict.UNKNOWN: "SKIP" if self.allowed_skip else "UNKNOWN",
        }[self.verdict]
        body = self.detail or self.actual
        return f"  [{mark:7}] {self.name}" + (f" — {body}" if body else "")


class CheckReport(BaseModel):
    """一次工具调用的完整结论。"""

    tool: str
    subject: str = ""
    items: list[CheckItem] = Field(default_factory=list)

    def add(self, item: CheckItem) -> None:
        self.items.append(item)

    def count(self, verdict: Verdict) -> int:
        return sum(1 for i in self.items if i.verdict is verdict)

    @property
    def blocked(self) -> list[CheckItem]:
        """真正阻塞的项：FAIL，以及非合法空集的 UNKNOWN。"""
        return [
            i
            for i in self.items
            if i.verdict is Verdict.FAIL
            or (i.verdict is Verdict.UNKNOWN and not i.allowed_skip)
        ]

    @property
    def overall(self) -> Verdict:
        """整体结论。宁可报 UNKNOWN，也不把"没检查"说成"通过"。"""
        if not self.items:
            return Verdict.UNKNOWN
        if any(i.verdict is Verdict.FAIL for i in self.items):
            return Verdict.FAIL
        if any(i.verdict is Verdict.UNKNOWN and not i.allowed_skip for i in self.items):
            return Verdict.UNKNOWN
        return Verdict.PASS

    def render(self) -> str:
        """给他看的报告。格式贴近 D 题 `logs/audit_paper.txt` 的观感。"""
        from .formatting import pad

        lines = [f"=== {self.tool} · {self.subject} ==="]
        if not self.items:
            lines.append("  （无检查项）")
            return "\n".join(lines)

        name_w = min(28, max(len(i.name) for i in self.items) + 2)
        for i in self.items:
            lines.append(f"  {pad(i.name, name_w)} {pad(i.actual, 16)} {i.verdict.value}")
            # 上下文/说明是要逐行核对的，不能被吞掉
            if i.detail:
                d = i.detail if len(i.detail) <= 110 else i.detail[:110] + "…"
                lines.append(f"  {'':{name_w}}   {d}")
            if i.verdict is Verdict.UNKNOWN and i.reason:
                lines.append(f"  {'':{name_w}}   原因: {i.reason}")
        lines.append("")
        lines.append(
            f"总体： {self.overall.value}"
            f"（PASS {self.count(Verdict.PASS)} / "
            f"FAIL {self.count(Verdict.FAIL)} / "
            f"UNKNOWN {self.count(Verdict.UNKNOWN)}）"
        )
        return "\n".join(lines)
