"""verify_tables · 结果提交表的声明式反算校验。

D 题的 `程序/` 里有一整套逐表校验脚本（`check_table_internal.py`、`cross_check.py`、
以及 `logs/verify.txt` 里那 22 项）。它们每一项的形态其实相同：

    读一张表 → 对某几列套一条约束 → 报"违反 N 行"

差异只在约束本身。所以这里把约束变成数据（JSON 规则），把"读、套、报"变成机制。
七种规则覆盖了现有全部校验项：

==================  ============================================================
type                检查什么
==================  ============================================================
coverage            某列取值覆盖全集，且不重复
unique              某列（或多列组合）无重复
row_bound           逐行比较两列，或列与常量
cross_ref           某列取值都存在于另一张表的某列
count               行数（或某列非空数）等于指定值
enum                某列取值都在允许集合内
sum_bound           按某列分组求和，不超过上限（上限可为字典，逐组不同）
==================  ============================================================

**表不存在 / 列不存在** 一律报 `UNKNOWN` 而不是 `PASS`：名字写错和题目没这问，
在检查层面无法区分，宁可让人确认一次。
"""

from __future__ import annotations

from typing import Any

from openpyxl import load_workbook

from .result import CheckItem, CheckReport, Verdict

_OPS = {
    "<=": lambda a, b: a <= b,
    "<": lambda a, b: a < b,
    ">=": lambda a, b: a >= b,
    ">": lambda a, b: a > b,
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
}

DEFAULT_HEADER_ROW = 1


def _num(v: Any) -> float | None:
    """尽量转成 float；转不了返回 None（不猜）。"""
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip().replace(",", ""))
    except (TypeError, ValueError):
        return None


def _s(v: Any) -> str:
    return "" if v is None else str(v).strip()


class Sheet:
    """一张已读入内存的表。"""

    def __init__(self, header: list[str], rows: list[tuple[Any, ...]]) -> None:
        self.header = header
        self.rows = rows
        self.index = {h: i for i, h in enumerate(header) if h}

    def col(self, name: str) -> list[Any]:
        if name not in self.index:
            raise KeyError(name)
        i = self.index[name]
        return [r[i] if i < len(r) else None for r in self.rows]

    def has(self, name: str) -> bool:
        return name in self.index


def _load(path: str, sheet: str, header_row: int) -> Sheet:
    wb = load_workbook(path, data_only=True, read_only=True)
    try:
        if sheet not in wb.sheetnames:
            raise KeyError(f"工作表 {sheet!r} 不存在，现有: {wb.sheetnames}")
        ws = wb[sheet]
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()
    if not rows:
        return Sheet([], [])
    header = [_s(c) for c in rows[header_row - 1]]
    return Sheet(header, rows[header_row:])


def verify_tables(
    path: str,
    rules: list[dict[str, Any]],
    header_row: int = DEFAULT_HEADER_ROW,
    max_show: int = 3,
) -> CheckReport:
    """按规则逐条校验工作簿。"""
    report = CheckReport(tool="verify_tables", subject=path)

    if not rules:
        report.add(
            CheckItem(
                name="（规则清单）",
                verdict=Verdict.UNKNOWN,
                reason="没有提供任何校验规则——这不是通过，是没检查",
            )
        )
        return report

    cache: dict[tuple[str, int], Sheet] = {}

    def sheet_of(name: str) -> Sheet:
        key = (name, header_row)
        if key not in cache:
            cache[key] = _load(path, name, header_row)
        return cache[key]

    for i, rule in enumerate(rules):
        raw = {**rule, "_path": path}
        rtype = _s(raw.get("type"))
        sname = _s(raw.get("sheet"))
        label = _s(raw.get("name")) or f"[{i + 1}] {rtype} · {sname}"
        optional = bool(raw.get("optional"))

        try:
            sh = sheet_of(sname)
        except Exception as e:  # noqa: BLE001 — 表读不到就是没检查成
            report.add(
                CheckItem(
                    name=label,
                    verdict=Verdict.UNKNOWN,
                    reason=f"读表失败: {e}",
                    allowed_skip=optional,
                )
            )
            continue

        try:
            item = _dispatch(rtype, raw, sh, label, max_show)
        except KeyError as e:
            report.add(
                CheckItem(
                    name=label,
                    verdict=Verdict.UNKNOWN,
                    reason=f"列不存在: {e}",
                    allowed_skip=optional,
                )
            )
            continue
        except Exception as e:  # noqa: BLE001
            report.add(
                CheckItem(name=label, verdict=Verdict.UNKNOWN, reason=f"规则执行失败: {e}")
            )
            continue

        report.add(item)

    return report


def _dispatch(
    rtype: str, r: dict[str, Any], sh: Sheet, label: str, max_show: int
) -> CheckItem:
    fn = {
        "coverage": _coverage,
        "unique": _unique,
        "row_bound": _row_bound,
        "cross_ref": _cross_ref,
        "count": _count,
        "enum": _enum,
        "sum_bound": _sum_bound,
    }.get(rtype)
    if fn is None:
        raise ValueError(f"未知规则类型 {rtype!r}，可用: coverage/unique/row_bound/cross_ref/count/enum/sum_bound")
    return fn(r, sh, label, max_show)


# ── 各规则实现 ───────────────────────────────────────────────


def _coverage(r, sh: Sheet, label: str, _show: int) -> CheckItem:
    got = [_s(v) for v in sh.col(_s(r["column"])) if _s(v)]
    universe = r.get("universe")
    uniq = set(got)

    if isinstance(universe, list):
        want = {_s(v) for v in universe}
        miss = sorted(want - uniq)
        extra = sorted(uniq - want)
        if miss or extra:
            detail = []
            if miss:
                detail.append(f"缺 {len(miss)}: {miss[:5]}")
            if extra:
                detail.append(f"多 {len(extra)}: {extra[:5]}")
            return CheckItem(
                name=label, verdict=Verdict.FAIL, expected=f"{len(want)} 个",
                actual=f"{len(uniq)} 个", detail="；".join(detail),
            )
        return CheckItem(
            name=label, verdict=Verdict.PASS,
            expected=f"{len(want)} 个", actual=f"{len(uniq)} 个，无缺无多",
        )

    want_n = r.get("universe_count")
    if want_n is None:
        raise ValueError("coverage 需要 universe（列表）或 universe_count（整数）")
    want_n = int(want_n)
    dup = len(got) - len(uniq)
    if len(uniq) != want_n or dup:
        return CheckItem(
            name=label, verdict=Verdict.FAIL, expected=f"{want_n} 个唯一值",
            actual=f"{len(uniq)} 个唯一值，重复 {dup} 行",
        )
    return CheckItem(
        name=label, verdict=Verdict.PASS, expected=f"{want_n} 个唯一值",
        actual=f"{len(uniq)} 个，重复 0 行",
    )


def _unique(r, sh: Sheet, label: str, _show: int) -> CheckItem:
    cols = r.get("columns") or [_s(r["column"])]
    keys = [tuple(_s(v) for v in row) for row in zip(*[sh.col(c) for c in cols])]
    blank = sum(1 for k in keys if not any(k))
    dup = len(keys) - len(set(keys))
    if dup:
        seen: dict[tuple, int] = {}
        examples = []
        for k in keys:
            seen[k] = seen.get(k, 0) + 1
        for k, n in seen.items():
            if n > 1:
                examples.append(f"{k} ×{n}")
            if len(examples) >= 3:
                break
        return CheckItem(
            name=label, verdict=Verdict.FAIL, expected="0 重复",
            actual=f"重复 {dup} 行", detail=" ｜ ".join(examples),
        )
    return CheckItem(
        name=label, verdict=Verdict.PASS, expected="0 重复",
        actual=f"{len(keys)} 行，重复 0" + (f"（空键 {blank}）" if blank else ""),
    )


def _row_bound(r, sh: Sheet, label: str, max_show: int) -> CheckItem:
    op = _s(r.get("op") or "<=")
    if op not in _OPS:
        raise ValueError(f"op 不支持 {op!r}，可用: {'/'.join(_OPS)}")
    cmp = _OPS[op]

    lhs = sh.col(_s(r["lhs"]))
    rhs_col = _s(r.get("rhs"))
    rhs_const = r.get("rhs_value")

    if rhs_col:
        rhs = sh.col(rhs_col)
        expected = f"{r['lhs']} {op} {rhs_col}"
    elif rhs_const is not None:
        rhs = [rhs_const] * len(lhs)
        expected = f"{r['lhs']} {op} {rhs_const}"
    else:
        raise ValueError("row_bound 需要 rhs（列名）或 rhs_value（常量）")

    bad: list[str] = []
    skipped = 0
    for i, (a_raw, b_raw) in enumerate(zip(lhs, rhs), start=2):
        a, b = _num(a_raw), _num(b_raw)
        if a is None or b is None:
            skipped += 1
            continue
        if not cmp(a, b):
            bad.append(f"行{i}: {a:g} {op} {b:g} 不成立")

    if bad:
        more = f"（另有 {len(bad) - max_show} 行）" if len(bad) > max_show else ""
        return CheckItem(
            name=label, verdict=Verdict.FAIL, expected=expected,
            actual=f"违反 {len(bad)} 行", detail="；".join(bad[:max_show]) + more,
        )
    note = f"（{skipped} 行非数值已跳过）" if skipped else ""
    return CheckItem(
        name=label, verdict=Verdict.PASS, expected=expected,
        actual=f"违反 0 行{note}",
    )


def _cross_ref(r, sh: Sheet, label: str, max_show: int) -> CheckItem:
    mine = [_s(v) for v in sh.col(_s(r["column"])) if _s(v)]
    ref_sheet = _s(r["ref_sheet"])
    ref_col = _s(r["ref_column"])

    # 同簿的另一张表
    ref = _load(
        str(r["_path"]), ref_sheet, int(r.get("header_row", DEFAULT_HEADER_ROW))
    )
    pool = {_s(v) for v in ref.col(ref_col) if _s(v)}

    missing = sorted({v for v in mine if v not in pool})
    if missing:
        more = f"（另有 {len(missing) - max_show} 个）" if len(missing) > max_show else ""
        return CheckItem(
            name=label, verdict=Verdict.FAIL,
            expected=f"都存在于 {ref_sheet}.{ref_col}",
            actual=f"缺失 {len(missing)} 个",
            detail=", ".join(missing[:max_show]) + more,
        )
    return CheckItem(
        name=label, verdict=Verdict.PASS,
        expected=f"都存在于 {ref_sheet}.{ref_col}",
        actual=f"{len(mine)} 条全部命中",
    )


def _count(r, sh: Sheet, label: str, _show: int) -> CheckItem:
    col = _s(r.get("column"))
    if col:
        vals = [_s(v) for v in sh.col(col)]
        n = sum(1 for v in vals if v)
        what = f"{col} 非空"
    else:
        n = len(sh.rows)
        what = "行数"
    want = int(r["expect"])
    if n != want:
        return CheckItem(
            name=label, verdict=Verdict.FAIL, expected=f"{what} = {want}",
            actual=f"{what} = {n}",
        )
    return CheckItem(
        name=label, verdict=Verdict.PASS, expected=f"{what} = {want}", actual=f"{n}",
    )


def _enum(r, sh: Sheet, label: str, max_show: int) -> CheckItem:
    allowed = {_s(v) for v in r["allowed"]}
    got = [_s(v) for v in sh.col(_s(r["column"])) if _s(v)]
    bad = sorted({v for v in got if v not in allowed})
    if bad:
        return CheckItem(
            name=label, verdict=Verdict.FAIL,
            expected=f"⊆ {sorted(allowed)}",
            actual=f"越界 {len(bad)} 个",
            detail=", ".join(bad[:max_show]),
        )
    return CheckItem(
        name=label, verdict=Verdict.PASS,
        expected=f"⊆ {sorted(allowed)}", actual=f"{len(got)} 条全部合法",
    )


def _sum_bound(r, sh: Sheet, label: str, _show: int) -> CheckItem:
    group_col = _s(r["group_by"])
    val_col = _s(r["column"])
    bound = r["bound"]

    groups = [_s(v) for v in sh.col(group_col)]
    values = [_num(v) for v in sh.col(val_col)]

    totals: dict[str, float] = {}
    for g, v in zip(groups, values):
        if v is None:
            continue
        totals[g] = totals.get(g, 0.0) + v

    if isinstance(bound, dict):
        limits = {_s(k): float(v) for k, v in bound.items()}
        over = {g: (totals.get(g, 0.0), lim) for g, lim in limits.items() if totals.get(g, 0.0) > lim}
        expected = "；".join(f"{g}≤{lim:g}" for g, lim in sorted(limits.items()))
    else:
        lim = float(bound)
        over = {g: (t, lim) for g, t in totals.items() if t > lim}
        expected = f"每组 ≤ {lim:g}"

    shown = "；".join(f"{g} 实得 {a:g} > 上限 {b:g}" for g, (a, b) in sorted(over.items()))
    if over:
        return CheckItem(
            name=label, verdict=Verdict.FAIL, expected=expected,
            actual=f"超限 {len(over)} 组", detail=shown,
        )
    return CheckItem(
        name=label, verdict=Verdict.PASS, expected=expected,
        actual="；".join(f"{g}={t:g}" for g, t in sorted(totals.items())),
    )
