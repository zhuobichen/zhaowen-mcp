"""audit_paper_structure · 论文结构完整性审计。

覆盖的是交付链路上那批"不报错、但产物是残废的"缺陷：

* 占位符残留 —— 导出时为 pandoc 把表格换成 `[TABLE_n]` 后没还原
* 图注数与图数不等 —— 漏写、重复插入、或把正文引用当成了题注
* 表注重复 —— 规范化器不判"已存在"就再插一条
* 标题编号重复 —— 两个小节撞同一个号
* 表格列数超出目标版式 —— A4 纵向放 8 列会被截断

**判据写在这里，为什么这么判写在 skills/mathmodeling/ 里。**

题注与正文引用的区分是这个工具最容易做错的地方：
`**图 3: 问题 2 的调度结果**` 是题注，`架次分布见图 4` 是引用。
只认**行首**的题注，否则每篇论文都会被误报。
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

from .result import CheckItem, CheckReport, Verdict

_PLACEHOLDER = re.compile(r"\[TABLE_\d+\]")
_IMG = re.compile(r"!\[[^\]]*\]\([^)]+\)")
# 题注必须**从行首开始**（允许加粗标记），排除"见图 4"这种正文引用
_FIG_CAPTION = re.compile(r"^[ \t]*(?:\*\*)?图\s*(\d+)\s*[:：]", re.M)
_TAB_CAPTION = re.compile(r"^[ \t]*(?:\*\*)?表\s*(\d+)\s*[:：]", re.M)
_HEADING_NUM = re.compile(r"^(#{1,6})[ \t]+(\d+(?:\.\d+)*)", re.M)
_HTML_TABLE = re.compile(r"<table\b.*?</table>", re.S | re.I)
_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
_CELL = re.compile(r"<t[dh]\b([^>]*)>", re.I)
_COLSPAN = re.compile(r"colspan\s*=\s*[\"']?(\d+)", re.I)


def _table_cols(block: str) -> int:
    """单张 HTML 表的最大列数（计入 colspan）。"""
    widest = 0
    for row in _ROW.finditer(block):
        width = 0
        for attrs in _CELL.findall(row.group(1)):
            m = _COLSPAN.search(attrs)
            width += int(m.group(1)) if m else 1
        widest = max(widest, width)
    return widest


def count_docx_tables(path: str | Path) -> int:
    """数 docx 里的表格数（直接读 XML，不引 python-docx）。"""
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    return len(re.findall(r"<w:tbl[ >]", xml))


def audit_paper_structure(
    md: str,
    docx_path: str | None = None,
    max_table_cols: int = 7,
) -> CheckReport:
    """检查论文结构。"""
    report = CheckReport(tool="audit_paper_structure")

    if not md.strip():
        report.add(CheckItem(name="（正文）", verdict=Verdict.UNKNOWN, reason="正文为空"))
        return report

    # 1. 占位符残留：交付物被破坏
    holes = _PLACEHOLDER.findall(md)
    if holes:
        report.add(
            CheckItem(
                name="表格占位符残留",
                verdict=Verdict.FAIL,
                expected="0 处",
                actual=f"{len(holes)} 处",
                detail="导出时表格被换成占位符且未还原，交付物已损坏",
            )
        )
    else:
        report.add(CheckItem(name="表格占位符残留", verdict=Verdict.PASS, expected="0 处", actual="0 处"))

    # 2. 图：图片数 vs 题注数
    imgs = _IMG.findall(md)
    fig_nums = [int(n) for n in _FIG_CAPTION.findall(md)]
    if not imgs and not fig_nums:
        report.add(
            CheckItem(
                name="图注数与图数",
                verdict=Verdict.UNKNOWN,
                actual="0 图 0 注",
                reason="正文没有图，无法核对（合法空集）",
                allowed_skip=True,
            )
        )
    elif len(fig_nums) != len(imgs):
        report.add(
            CheckItem(
                name="图注数与图数",
                verdict=Verdict.FAIL,
                expected=f"{len(imgs)} 注（与图数一致）",
                actual=f"{len(fig_nums)} 注 / {len(imgs)} 图",
                detail=f"图号: {sorted(fig_nums)}",
            )
        )
    else:
        report.add(
            CheckItem(
                name="图注数与图数",
                verdict=Verdict.PASS,
                expected=f"{len(imgs)} 注",
                actual=f"{len(fig_nums)} 注 / {len(imgs)} 图",
            )
        )

    # 3. 图号重复
    dup_fig = sorted({n for n in fig_nums if fig_nums.count(n) > 1})
    if dup_fig:
        report.add(
            CheckItem(
                name="图号重复",
                verdict=Verdict.FAIL,
                expected="无重复",
                actual=f"重复 {dup_fig}",
                detail="规范化器可能不判已存在就重复插入",
            )
        )

    # 4. 表注重复
    tab_nums = [int(n) for n in _TAB_CAPTION.findall(md)]
    dup_tab = sorted({n for n in tab_nums if tab_nums.count(n) > 1})
    if dup_tab:
        detail = "；".join(f"表{n} ×{tab_nums.count(n)}" for n in dup_tab[:5])
        report.add(
            CheckItem(
                name="表注重复",
                verdict=Verdict.FAIL,
                expected="无重复",
                actual=f"重复 {len(dup_tab)} 个编号",
                detail=detail,
            )
        )

    # 5. 标题编号重复
    head = [(len(h), num) for h, num in _HEADING_NUM.findall(md)]
    seen: dict[tuple[int, str], int] = {}
    for key in head:
        seen[key] = seen.get(key, 0) + 1
    dup_head = [(k, c) for k, c in seen.items() if c > 1]
    if dup_head:
        shown = "；".join(f"{'#' * lv} {num} ×{c}" for (lv, num), c in dup_head[:5])
        report.add(
            CheckItem(
                name="标题编号重复",
                verdict=Verdict.FAIL,
                expected="无重复",
                actual=f"{len(dup_head)} 个编号重复",
                detail=shown,
            )
        )
    else:
        report.add(
            CheckItem(
                name="标题编号重复",
                verdict=Verdict.PASS,
                expected="无重复",
                actual=f"{len(head)} 个带编号标题，无重复",
            )
        )

    # 6. 表格列数超出目标版式
    tables = _HTML_TABLE.findall(md)
    widths = [(i + 1, _table_cols(t)) for i, t in enumerate(tables)]
    wide = [(i, w) for i, w in widths if w > max_table_cols]
    if wide:
        shown = "；".join(f"第 {i} 张 {w} 列" for i, w in wide[:5])
        report.add(
            CheckItem(
                name=f"表格列数 > {max_table_cols}",
                verdict=Verdict.UNKNOWN,
                actual=f"{len(wide)} 张超宽",
                detail=shown,
                reason="列数本身合法，但 A4 纵向可能被截断，需看导出结果确认",
                allowed_skip=True,
            )
        )

    # 7. md 表数 vs docx 表数（给了 docx 才查）
    if docx_path:
        try:
            n_docx = count_docx_tables(docx_path)
        except Exception as e:  # noqa: BLE001
            report.add(
                CheckItem(name="docx 表格数", verdict=Verdict.UNKNOWN, reason=f"读 docx 失败: {e}")
            )
        else:
            n_md = len(tables) + _pipe_table_count(md)
            if n_docx < n_md:
                report.add(
                    CheckItem(
                        name="docx 表格数 vs md",
                        verdict=Verdict.FAIL,
                        expected=f"≥ {n_md} 张",
                        actual=f"{n_docx} 张",
                        detail="有表格没进 docx —— 前置条件或转换分支把表格丢了",
                    )
                )
            else:
                report.add(
                    CheckItem(
                        name="docx 表格数 vs md",
                        verdict=Verdict.PASS,
                        expected=f"{n_md} 张",
                        actual=f"{n_docx} 张",
                    )
                )

    return report


def _pipe_table_count(md: str) -> int:
    """数 Markdown 管道表格的个数（连续 `|` 行算一张）。"""
    count = 0
    prev = False
    for line in md.splitlines():
        cur = line.strip().startswith("|") and line.strip().endswith("|") and line.count("|") >= 2
        if cur and not prev:
            count += 1
        prev = cur
    return count
