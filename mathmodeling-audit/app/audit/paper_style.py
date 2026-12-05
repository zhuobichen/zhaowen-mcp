# -*- coding: utf-8 -*-
"""paper_style · 数模论文的"像不像数模/能不能交"检查（与数值审计互补）。

判据来自 `dsh/home/skills/mathmodeling-paper/SKILL.md`：
摘要五组件、章节骨架、图题在下/表题在上、公式编号、符号表、语言禁区。

三态原则与 `app/audit/result.py` 一致：读不到/判不了记 unknown，不放过。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .result import CheckItem, CheckReport, Verdict

_CJK = re.compile(r"[\u4e00-\u9fff]")
_FIG_CAP = re.compile(r"^[ \t]*(?:\*\*)?图\s*(\d+)\s*[:：]", re.M)
_TAB_CAP = re.compile(r"^[ \t]*(?:\*\*)?表\s*(\d+)\s*[:：]", re.M)
_IMG = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
_FIG_REF = re.compile(r"图\s*(\d+)")
_TAB_REF = re.compile(r"表\s*(\d+)")
_FORMULA_FENCE = re.compile(r"\$\$(.+?)\$\$", re.S)
_FORMULA_LINE = re.compile(r"^\s*\$\$.+\$\$\s*$", re.M)

REQUIRED = [
    "摘要", "问题重述", "问题分析", "模型假设", "符号说明",
    "数据预处理", "模型建立与求解", "灵敏度", "模型评价", "参考文献",
]

FORBIDDEN = {
    "我们认为": "数模论文用『本文』或『本研究』，不用第一人称复数",
    "众所周知": "无信息量的套话",
    "显然": "结论必须给依据，不能写『显然』",
    "非常简单": "评价性表述，改为量化描述",
    "取得了较好的效果": "必须给数字",
    "具有一定的参考价值": "必须给可执行的结论",
}


def _cjk_count(s: str) -> int:
    return len(_CJK.findall(s))


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _section(text: str, name: str) -> tuple[int, int] | None:
    """返回某章节在正文中的 [start, end) 字符区间。"""
    pat = re.compile(rf"^##\s*(?:[一二三四五六七八九十]+、)?\s*{re.escape(name)}", re.M)
    m = pat.search(text)
    if not m:
        return None
    nxt = re.compile(r"^##\s", re.M).search(text, m.end())
    return m.start(), (nxt.start() if nxt else len(text))


def audit_paper_style(md: str) -> CheckReport:
    md = re.sub(r"```.*?```", "", md, flags=re.S)   # 附录源码不计入正文检查
    rep = CheckReport(tool="paper_style_audit")
    if not md.strip():
        rep.add(CheckItem(name="（正文）", verdict=Verdict.UNKNOWN, reason="正文为空"))
        return rep

    # ---------- 1. 摘要 ----------
    sec = _section(md, "摘要")
    if sec is None:
        rep.add(CheckItem(name="摘要存在", verdict=Verdict.FAIL, detail="找不到以「## 摘要」开头的章节"))
        abstract = ""
    else:
        abstract = md[sec[0]:sec[1]]
        n = _cjk_count(abstract)
        ok = 300 <= n <= 800
        rep.add(CheckItem(
            name="摘要字数（300–800 字）", verdict=Verdict.PASS if ok else Verdict.FAIL,
            expected="300–800 字", actual=f"{n} 字",
            detail="" if ok else ("偏短，评委看不到方法细节" if n < 300 else "偏长，评委会跳过"),
        ))
        nums = re.findall(r"\d+\.?\d*", abstract)
        rep.add(CheckItem(
            name="摘要含数字（≥3 处）", verdict=Verdict.PASS if len(nums) >= 3 else Verdict.FAIL,
            expected="≥3", actual=f"{len(nums)} 处",
            detail="" if len(nums) >= 3 else "没有数字的摘要等于没写结果",
        ))
        rep.add(CheckItem(
            name="摘要不含图表", verdict=Verdict.PASS if ("![" not in abstract and "|" not in abstract) else Verdict.FAIL,
            detail="" if ("![" not in abstract and "|" not in abstract) else "摘要里出现图或表",
        ))

    # ---------- 2. 关键词 ----------
    kw = re.search(r"\*\*关键词\*\*[:：](.+)", md)
    if kw:
        items = [x for x in re.split(r"[；;、,，]", kw.group(1)) if x.strip()]
        ok = 5 <= len(items) <= 7
        rep.add(CheckItem(
            name="关键词 5–7 个", verdict=Verdict.PASS if ok else Verdict.FAIL,
            expected="5–7", actual=f"{len(items)} 个",
        ))
    else:
        rep.add(CheckItem(name="关键词", verdict=Verdict.FAIL, detail="找不到「**关键词**：」行"))

    # ---------- 3. 章节骨架 ----------
    heads = re.findall(r"^##\s*(.+)$", md, re.M)
    def _has(name: str) -> bool:
        alts = [name]
        if name == "灵敏度":
            alts = ["灵敏度", "敏感性", "稳健性"]
        return any(any(a in h for a in alts) for h in heads)
    missing = [s for s in REQUIRED if not _has(s)]
    rep.add(CheckItem(
        name="数模骨架章节", verdict=Verdict.PASS if not missing else Verdict.FAIL,
        expected=f"{len(REQUIRED)} 节齐全", actual="缺 " + "、".join(missing) if missing else "齐全",
    ))

    # ---------- 4. 图题在图下方 ----------
    bad_fig, no_cap = [], []
    for m in _IMG.finditer(md):
        tail = md[m.end(): m.end() + 200]
        head = md[max(0, m.start() - 200): m.start()]
        if _FIG_CAP.search(tail):
            continue
        if _FIG_CAP.search(head):
            bad_fig.append(_line_of(md, m.start()))
        else:
            no_cap.append(_line_of(md, m.start()))
    if bad_fig:
        rep.add(CheckItem(
            name="图题在图下方", verdict=Verdict.FAIL,
            expected="图下方", actual=f"{len(bad_fig)} 处在上方",
            detail="行 " + "、".join(map(str, bad_fig[:8])),
        ))
    else:
        rep.add(CheckItem(name="图题在图下方", verdict=Verdict.PASS,
                          actual=f"{len(_IMG.findall(md))} 张图" + (f"，{len(no_cap)} 张无题注" if no_cap else "")))

    # ---------- 5. 表题在表上方 ----------
    # 表格块 = 连续的以 | 开头的行
    tab_blocks = []
    for _m in re.finditer(r"(?:^\s*\|.+\|\s*$\n?)+", md, re.M):
        _blk = _m.group(0)
        # 目录表不是数据表：无「表 N」题注，跳过
        if "| 章节 |" in _blk or "页码" in _blk.split("\n")[0]:
            continue
        tab_blocks.append(_m.start())
    if tab_blocks:
        missing_tab = []
        for pos in tab_blocks:
            head = md[max(0, pos - 250): pos]
            if not _TAB_CAP.search(head):
                missing_tab.append(_line_of(md, pos))
        rep.add(CheckItem(
            name="表题在表上方", verdict=Verdict.PASS if not missing_tab else Verdict.FAIL,
            expected=f"{len(tab_blocks)} 张表都有「表 N：」在上方",
            actual="齐全" if not missing_tab else f"{len(missing_tab)} 张缺表题",
            detail="" if not missing_tab else "行 " + "、".join(map(str, missing_tab[:8])),
        ))
    else:
        rep.add(CheckItem(name="表题在表上方", verdict=Verdict.UNKNOWN, reason="正文没有表格"))

    # ---------- 6. 编号连续 + 正文引用 ----------
    figs = sorted({int(x) for x in _FIG_CAP.findall(md)})
    if figs:
        cont = figs == list(range(1, len(figs) + 1))
        rep.add(CheckItem(
            name="图号连续", verdict=Verdict.PASS if cont else Verdict.FAIL,
            expected="1..N", actual="、".join(map(str, figs)),
        ))
        # 必须在题注之前就出现引用（读者按顺序读，先见文后见图）
        early = []
        for m in _FIG_CAP.finditer(md):
            n = int(m.group(1))
            if not re.search(rf"图\s*{n}(?!\d)", md[:m.start()]):
                early.append(n)
        rep.add(CheckItem(
            name="每张图在题注前被引用", verdict=Verdict.PASS if not early else Verdict.FAIL,
            actual="全部先引后图" if not early else "先图后引：" + "、".join(map(str, early)),
            detail="" if not early else "题注之前必须先出现「见图 N」，否则读者不知道这张图从哪来",
        ))
    else:
        rep.add(CheckItem(name="图号连续", verdict=Verdict.UNKNOWN, reason="没有图"))

    # ---------- 6b. 图/表编号必须按出现顺序递增 ----------
    fig_seq = [int(x) for x in _FIG_CAP.findall(md)]
    tab_seq = [int(x) for x in _TAB_CAP.findall(md)]
    for label, seq in (("图", fig_seq), ("表", tab_seq)):
        if not seq:
            continue
        ordered = seq == sorted(seq)
        rep.add(CheckItem(
            name=f"{label}号按出现顺序排列",
            verdict=Verdict.PASS if ordered else Verdict.FAIL,
            expected="递增", actual="、".join(map(str, seq)),
            detail="" if ordered else "编号必须按正文出现顺序，否则读者按号找不到",
        ))

    # ---------- 6c. 表必须在题注前被引用 ----------
    if tab_seq:
        early_tab = []
        for m in _TAB_CAP.finditer(md):
            n = int(m.group(1))
            if not re.search(rf"表\s*{n}(?!\d)", md[:m.start()]):
                early_tab.append(n)
        rep.add(CheckItem(
            name="每张表在题注前被引用",
            verdict=Verdict.PASS if not early_tab else Verdict.FAIL,
            actual="全部先引后表" if not early_tab else "先表后引：" + "、".join(map(str, early_tab)),
            detail="" if not early_tab else "表必须在正文先被提到（\"见表 N\"），否则读者不知道它为何出现",
        ))

    # ---------- 7. 公式编号 ----------
    blocks = _FORMULA_FENCE.findall(md)
    if blocks:
        numbered = sum(1 for b in blocks if re.search(r"\(\s*\d+\s*\)", b))
        ok = numbered >= max(1, len(blocks) // 2)
        rep.add(CheckItem(
            name="公式编号", verdict=Verdict.PASS if ok else Verdict.FAIL,
            expected="每式右侧 (n)", actual=f"{len(blocks)} 个公式，{numbered} 个带编号",
            detail="" if ok else "独立公式要给编号，正文才能「由式 (3)」引用",
        ))
    else:
        rep.add(CheckItem(name="公式编号", verdict=Verdict.UNKNOWN, reason="没有独立公式"))

    # ---------- 8. 语言禁区 ----------
    hits = []
    for word, why in FORBIDDEN.items():
        for m in re.finditer(re.escape(word), md):
            hits.append(f"行 {_line_of(md, m.start())}「{word}」— {why}")
    rep.add(CheckItem(
        name="语言禁区", verdict=Verdict.PASS if not hits else Verdict.FAIL,
        actual=f"{len(hits)} 处", detail="；".join(hits[:5]),
    ))

    # ---------- 9. 段落过长 ----------
    long_paras = []
    for i, para in enumerate(re.split(r"\n\s*\n", md)):
        p = para.strip()
        if not p or p.startswith("#") or p.startswith("|") or p.startswith("!["):
            continue
        if _cjk_count(p) > 500:
            long_paras.append(_cjk_count(p))
    rep.add(CheckItem(
        name="单段不超过 500 字", verdict=Verdict.PASS if not long_paras else Verdict.FAIL,
        actual=f"{len(long_paras)} 段超长" if long_paras else "全部合规",
    ))

    # ---------- 10. 符号说明表 ----------
    sec = _section(md, "符号说明")
    if sec is None:
        rep.add(CheckItem(name="符号说明表", verdict=Verdict.FAIL, detail="缺章节"))
    else:
        has_tab = bool(re.search(r"^\s*\|", md[sec[0]:sec[1]], re.M))
        rep.add(CheckItem(
            name="符号说明表", verdict=Verdict.PASS if has_tab else Verdict.FAIL,
            actual="有表" if has_tab else "只有文字没有表",
        ))

    # ---------- 10b. 结果呈现：拟合优度与模型对比 ----------
    gof = [m for m in ("R²", "RMSE", "MAE") if m in md]
    rep.add(CheckItem(
        name="拟合优度指标（R²/RMSE/MAE）",
        verdict=Verdict.PASS if len(gof) >= 2 else Verdict.FAIL,
        expected="至少 2 类", actual="、".join(gof) if gof else "未出现",
        detail="" if len(gof) >= 2 else "结果节必须给出 R² 与误差指标，否则无法判断模型好坏",
    ))
    model_names = ["随机森林", "梯度提升", "XGBoost", "LightGBM", "PLS", "Ridge", "LASSO",
                   "支持向量", "神经网络", "逻辑回归", "Logistic"]
    present = sorted({m for m in model_names if m in md})
    rep.add(CheckItem(
        name="模型对比（≥2 个模型）",
        verdict=Verdict.PASS if len(present) >= 2 else Verdict.FAIL,
        expected="至少 2 个", actual="、".join(present) if present else "未出现",
        detail="" if len(present) >= 2 else "只报一个模型等于没有基线，评委会问『凭什么不用别的』",
    ))

    # ---------- 10c. 稳健性证据 ----------
    rob_terms = {"Bootstrap/重采样": ["bootstrap", "Bootstrap", "重采样"],
                 "置信区间": ["置信区间", "95% 区间", "区间估计"],
                 "多随机种子": ["随机种子", "多种子", "重复实验"]}
    hit_rob = [k for k, ws in rob_terms.items() if any(w in md for w in ws)]
    rep.add(CheckItem(
        name="稳健性证据（重采样/区间/多种子）",
        verdict=Verdict.PASS if hit_rob else Verdict.FAIL,
        expected="至少 1 类", actual="、".join(hit_rob) if hit_rob else "未出现",
        detail="" if hit_rob else "8 个样本下的效应量必须给稳定性证据，否则『这几项重要』只是单次估计",
    ))

    # ---------- 10d. 子群体（分层）结果 ----------
    seg_terms = ["分风格", "分层", "分组", "子群体", "分群", "子类表现"]
    hit_seg = [t for t in seg_terms if t in md]
    rep.add(CheckItem(
        name="子群体/分层结果",
        verdict=Verdict.PASS if hit_seg else Verdict.FAIL,
        expected="至少 1 处", actual="、".join(hit_seg) if hit_seg else "未出现",
        detail="" if hit_seg else "总体指标会掩盖结构性弱点，至少按一个业务维度拆开报误差",
    ))

    # ---------- 10e. 不确定度：区间与覆盖率 ----------
    has_ci = any(w in md for w in ("覆盖率", "置信区间", "预测区间", "conformal", "Conformal"))
    rep.add(CheckItem(
        name="不确定度（区间与覆盖率）",
        verdict=Verdict.PASS if has_ci else Verdict.FAIL,
        expected="至少 1 处", actual="有" if has_ci else "未出现",
        detail="" if has_ci else "点预测之外要给区间与覆盖率，否则无法判断该在什么情况下不采信",
    ))
    has_cond = any(w in md for w in ("条件覆盖", "分组校准", "分层校准", "Mondrian"))
    rep.add(CheckItem(
        name="条件覆盖（分组）",
        verdict=Verdict.PASS if has_cond else Verdict.UNKNOWN,
        expected="至少提及", actual="有" if has_cond else "未提及",
        detail="" if has_cond else "边际覆盖达标不代表每个分组达标，建议至少讨论一句",
    ))

    # ---------- 10f. 阈值的来源与敏感性 ----------
    if "阈值" in md:
        src_terms = ["8.xlsx", "文献", "来源", "依据", "分位", "检测限", "标准", "GB"]
        has_src = any(t in md for t in src_terms)
        rep.add(CheckItem(
            name="阈值来源说明",
            verdict=Verdict.PASS if has_src else Verdict.FAIL,
            actual="有" if has_src else "只说阈值、不说从哪来",
            detail="" if has_src else "阈值必须有出处（文献/标准/数据分位），否则判定不可复核",
        ))
        sens_terms = ["±10", "±20", "临界带", "翻转", "扰动"]
        has_sens = any(t in md for t in sens_terms)
        rep.add(CheckItem(
            name="阈值敏感性（翻转/临界带）",
            verdict=Verdict.PASS if has_sens else Verdict.FAIL,
            actual="有" if has_sens else "未给",
            detail="" if has_sens else "阈值判定类结论必须给扰动后的标签翻转率或临界带占比",
        ))
    else:
        rep.add(CheckItem(name="阈值来源说明", verdict=Verdict.UNKNOWN, reason="正文没有阈值判定"))
        rep.add(CheckItem(name="阈值敏感性（翻转/临界带）", verdict=Verdict.UNKNOWN, reason="正文没有阈值判定"))

    # ---------- 10g. 反防御性写作 ----------
    _HEDGE = ("不能", "无法", "不足", "仅", "局限", "不应", "不宣称", "需要说明",
              "如实", "代价是", "并非", "不等于", "并不意味着", "不可行")
    _body = md[md.index("## 一、"):] if "## 一、" in md else md
    _han = len(re.findall(r"[一-鿿]", _body))
    _hits = sum(_body.count(h) for h in _HEDGE)
    _dens = (_hits / _han * 1000) if _han else 0.0
    if _dens <= 6.0:
        rep.add(CheckItem(name="防御性密度（限定词/千字）", verdict=Verdict.PASS,
                          actual=f"{_dens:.1f}/千字（{_hits} 处）"))
    elif _dens <= 8.0:
        rep.add(CheckItem(name="防御性密度（限定词/千字）", verdict=Verdict.UNKNOWN,
                          actual=f"{_dens:.1f}/千字（{_hits} 处）",
                          reason="偏防御，读一眼是否在替评委否定自己"))
    else:
        rep.add(CheckItem(name="防御性密度（限定词/千字）", verdict=Verdict.FAIL,
                          actual=f"{_dens:.1f}/千字（{_hits} 处）",
                          detail="每段最多留一句边界，其余移到讨论或删掉"))

    _paras = [p.strip() for p in _body.split("\n\n")
              if p.strip() and not p.lstrip().startswith(("#", "|", "!", "```"))]
    _multi = [p for p in _paras if sum(p.count(h) for h in _HEDGE) >= 3]
    if len(_multi) <= 3:
        rep.add(CheckItem(name="单段边界句≤1 条", verdict=Verdict.PASS,
                          actual=f"{len(_multi)} 段含 3 个以上限定词"))
    else:
        rep.add(CheckItem(name="单段边界句≤1 条", verdict=Verdict.FAIL,
                          actual=f"{len(_multi)} 段含 3 个以上限定词",
                          detail="；".join(p[:30] for p in _multi[:3])))

    # ---------- 10h. AI 味特征 ----------
    _b = md[md.index("## 一、"):] if "## 一、" in md else md
    _n = len(re.findall(r"[一-鿿]", _b)) or 1
    _dash = _b.count("——") / _n * 1000
    _bold = len(re.findall(r"\*\*[^*]+\*\*", _b)) / _n * 1000
    _notbut = len(re.findall(r"不是[^。]{0,30}而是", _b))
    _ai = []
    if _dash > 1.0:
        _ai.append(f"破折号 {_dash:.1f}/千字")
    if _bold > 3.0:
        _ai.append(f"加粗 {_bold:.1f}/千字")
    if _notbut > 2:
        _ai.append(f"不是…而是 {_notbut} 处")
    rep.add(CheckItem(
        name="AI 味特征（破折号/加粗/反转句）",
        verdict=Verdict.PASS if not _ai else Verdict.FAIL,
        actual=f"破折号 {_dash:.2f}/千字，加粗 {_bold:.2f}/千字，反转句 {_notbut} 处" if not _ai else "、".join(_ai),
        detail="" if not _ai else "阈值：破折号≤1.0/千字、加粗≤3.0/千字、不是…而是≤2 处",
    ))

    # ---------- 11. 参考文献 ----------
    refs = re.findall(r"^\[(\d+)\]", md, re.M)
    years = len(re.findall(r"\[(\d+)\][^\n]{0,200}?\b(19|20)\d{2}\b", md))
    ok = len(refs) >= 5 and years >= 5
    rep.add(CheckItem(
        name="参考文献 ≥5 条且带年份", verdict=Verdict.PASS if ok else Verdict.FAIL,
        expected="≥5 条", actual=f"{len(refs)} 条（含年份 {years} 条）",
    ))

    return rep
