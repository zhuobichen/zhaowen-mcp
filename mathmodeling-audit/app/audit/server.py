"""MCP server 入口（stdio）。

三个工具，对应原项目里最容易跨题复用的三类校验：

* ``audit_claims``  —— 论文里每个关键数，是否与权威来源对得上
* ``scan_stale``    —— 改过的旧值有没有别处残留
* ``verify_tables`` —— 结果提交表的逐表反算

外加一个组合工具 ``audit_paper``，把前两个一次跑完。

**所有工具都返回三态**。`unknown` 表示"没检查成"，按不通过处理——
这是从原 `gate.py` 继承的唯一一条硬规则：宁可报没检查，也不把没检查说成通过。
"""

from __future__ import annotations

from pathlib import Path

from mcp.server.mcpserver import MCPServer

from .claims import Claim, audit_claims as _audit_claims
from .compute import run_python as _run_python
from .export import export_paper as _export_paper
from .orphans import scan_orphan_numbers as _scan_orphan_numbers
from .paper import normalize_paper as _normalize_paper
from .paper import validate_paper_format as _validate_paper_format
from .pdf import extract_pdf_text as _extract_pdf_text
from .result import CheckReport, Verdict
from .search import index_knowledge as _index_knowledge
from .search import search_knowledge as _search_knowledge
from .search import search_papers as _search_papers
from .search import web_search as _web_search
from .stale import StalePair, scan_stale as _scan_stale
from .paper_style import audit_paper_style as _audit_paper_style
from .structure import audit_paper_structure as _audit_paper_structure
from .tables import verify_tables as _verify_tables
from .wiki import index as _wiki_index
from .wiki import lint as _wiki_lint
from .wiki import read as _wiki_read
from .wiki import search as _wiki_search

SERVER_NAME = "mathmodeling"
VERSION = "0.1.0"

server = MCPServer(
    SERVER_NAME,
    title="数学建模竞赛审计工具",
    description=(
        "数学建模竞赛论文与结果表的可执行校验：数值一致性、陈旧残留、逐表反算。"
        "返回值恒为三态，unknown 代表没检查成（不等于通过）。"
    ),
    version=VERSION,
    instructions=(
        "先用 audit_paper 查论文数值一致性，再用 verify_tables 反算结果提交表。"
        "任何 unknown 都不是通过：要么补上缺的输入，要么明确接受这个环节没验。"
    ),
)


# ── 辅助 ─────────────────────────────────────────────────────


def _read_text(path: str) -> tuple[str, str]:
    """读文本文件，返回 (内容, 错误原因)。失败时内容为空、原因是可执行提示。"""
    p = Path(path).expanduser()
    if not p.exists():
        return "", f"文件不存在: {path}"
    if not p.is_file():
        return "", f"不是普通文件: {path}"
    for enc in ("utf-8", "gbk", "utf-8-sig"):
        try:
            return p.read_text(encoding=enc), ""
        except UnicodeDecodeError:
            continue
        except OSError as e:
            return "", f"读文件失败: {e}"
    return "", f"无法识别编码（试过 utf-8/gbk）: {path}"


def _payload(report: CheckReport) -> dict:
    """把报告转成便于下游判断的结构 + 人读文本。"""
    return {
        "overall": report.overall.value,
        "counts": {
            "pass": report.count(Verdict.PASS),
            "fail": report.count(Verdict.FAIL),
            "unknown": report.count(Verdict.UNKNOWN),
        },
        "blocked": [i.name for i in report.blocked],
        "report": report.render(),
    }


# ── 工具 ─────────────────────────────────────────────────────


@server.tool(
    description=(
        "核对论文里的关键数值是否与权威来源一致。"
        "claims 每项: {label, expect, authority?, match?, note?}；"
        "expect=论文里应出现的表述，authority=权威值（省略则只查是否出现）。"
        "数字匹配带边界，36 不会命中 136/3600。"
    )
)
def audit_claims(
    paper_path: str,
    claims: list[dict],
    subject: str = "",
) -> dict:
    paper, err = _read_text(paper_path)
    if err:
        return {
            "overall": "unknown",
            "counts": {"pass": 0, "fail": 0, "unknown": 1},
            "blocked": ["（论文正文）"],
            "report": f"=== audit_claims · {paper_path} ===\n  [UNKNOWN] {err}",
        }
    report = _audit_claims(
        paper,
        [Claim(**c) for c in claims],
        subject=subject or Path(paper_path).name,
    )
    return _payload(report)


@server.tool(
    description=(
        "扫描论文里是否残留已废弃的旧值。"
        "pairs 每项: {old, new, note?, allowed_patterns?}；"
        "上下文命中 allowed_patterns（正则）的算「订正叙述里的预期引用」，其余算「意外残留」。"
        "allowed_patterns 无默认值——不写，所有出现都算残留。"
    )
)
def scan_stale(
    paper_path: str,
    pairs: list[dict],
    window: int = 40,
) -> dict:
    paper, err = _read_text(paper_path)
    if err:
        return {
            "overall": "unknown",
            "counts": {"pass": 0, "fail": 0, "unknown": 1},
            "blocked": ["（论文正文）"],
            "report": f"=== scan_stale · {paper_path} ===\n  [UNKNOWN] {err}",
        }
    report = _scan_stale(paper, [StalePair(**p) for p in pairs], window=window)
    report.subject = Path(paper_path).name
    return _payload(report)


@server.tool(
    description=(
        "对结果提交表逐表反算。rules 是声明式约束列表，支持 7 种 type："
        "coverage（覆盖全集且不重复）、unique（无重复）、row_bound（逐行比较两列/常量）、"
        "cross_ref（取值都在另一表某列）、count（行数等于）、enum（取值在集合内）、"
        "sum_bound（分组求和不超过上限，上限可为逐组 dict）。"
        "表名/列名写错报 unknown，不报 pass。"
    )
)
def verify_tables(
    workbook_path: str,
    rules: list[dict],
    header_row: int = 1,
) -> dict:
    p = Path(workbook_path).expanduser()
    if not p.exists():
        return {
            "overall": "unknown",
            "counts": {"pass": 0, "fail": 0, "unknown": 1},
            "blocked": ["（工作簿）"],
            "report": f"=== verify_tables · {workbook_path} ===\n  [UNKNOWN] 文件不存在: {workbook_path}",
        }
    report = _verify_tables(str(p), rules, header_row=header_row)
    return _payload(report)


@server.tool(
    description=(
        "扫出论文里出现、但不在权威值集合中的数值（孤立数值）。"
        "用来发现'凭空多出来的数'——它是 audit_claims 的反方向：那个查该有的有没有，这个查不该有的有没有。"
        "known_values 给全所有有权威来源的数；min_value 默认 100（低于它的噪声大，可调低）；"
        "ignore_patterns 用于排除年份、页码等。默认只提示不阻塞，strict=true 时它们算没验。"
    )
)
def scan_orphan_numbers(
    paper_path: str,
    known_values: list[str],
    min_value: float = 100.0,
    min_occurrences: int = 1,
    ignore_patterns: list[str] | None = None,
    strict: bool = False,
) -> dict:
    paper, err = _read_text(paper_path)
    if err:
        return {
            "overall": "unknown",
            "counts": {"pass": 0, "fail": 0, "unknown": 1},
            "blocked": ["（论文正文）"],
            "report": f"=== scan_orphan_numbers · {paper_path} ===\n  [UNKNOWN] {err}",
        }
    report = _scan_orphan_numbers(
        paper,
        known_values,
        min_value=min_value,
        min_occurrences=min_occurrences,
        ignore_patterns=ignore_patterns or [],
        strict=strict,
    )
    report.subject = Path(paper_path).name
    return _payload(report)


@server.tool(
    description=(
        "论文结构完整性审计：表格占位符残留、图注数与图数是否一致、图号/表注/标题编号是否重复、"
        "HTML 表格列数是否超出目标版式（计入 colspan）；给了 docx_path 时再比对 docx 里的表格数。"
        "只认行首题注——正文里的『见图 4』不算题注，否则每篇都会误报。"
    )
)
def audit_paper_structure(
    md_path: str,
    docx_path: str | None = None,
    max_table_cols: int = 7,
) -> dict:
    md, err = _read_text(md_path)
    if err:
        return {
            "overall": "unknown",
            "counts": {"pass": 0, "fail": 0, "unknown": 1},
            "blocked": ["（正文）"],
            "report": f"=== audit_paper_structure · {md_path} ===\n  [UNKNOWN] {err}",
        }
    report = _audit_paper_structure(
        md,
        docx_path=docx_path or None,
        max_table_cols=max_table_cols,
    )
    report.subject = Path(md_path).name
    return _payload(report)


@server.tool(
    description=(
        "成稿规范审计（28 项）：摘要字数与数字、关键词数、数模骨架章节、图题在下/表题在上、"
        "先引后图/表、图号表号连续且按顺序、公式编号、符号表、参考文献、拟合优度、模型对比、"
        "稳健性证据、分层结果、不确定度与条件覆盖、阈值来源与敏感性、防御性密度、AI 味特征"
        "（破折号/加粗/反转句）。判不了记 unknown，不放过。"
    )
)
def paper_style_audit(md_path: str) -> dict:
    md, err = _read_text(md_path)
    if err:
        return {
            "overall": "unknown",
            "counts": {"pass": 0, "fail": 0, "unknown": 1},
            "blocked": ["（正文）"],
            "report": f"=== paper_style_audit · {md_path} ===\n  [UNKNOWN] {err}",
        }
    report = _audit_paper_style(md)
    report.subject = Path(md_path).name
    return _payload(report)


@server.tool(
    description=(
        "跑 PaperValidator 判论文格式：缺章节、标题不合规、表格/图片/公式格式、编号一致性。"
        "返回三态报告 + 评分。work_dir 用于检查图片是否存在，不传时图片缺失类判断不可靠（meta 里会标）。"
    )
)
def validate_paper_format(md_path: str, work_dir: str | None = None) -> dict:
    md, err = _read_text(md_path)
    if err:
        return {
            "overall": "unknown",
            "counts": {"pass": 0, "fail": 0, "unknown": 1},
            "blocked": ["（正文）"],
            "report": f"=== validate_paper_format · {md_path} ===\n  [UNKNOWN] {err}",
        }
    report, meta = _validate_paper_format(md, work_dir=work_dir)
    report.subject = Path(md_path).name
    payload = _payload(report)
    payload["meta"] = meta
    return payload


@server.tool(
    description=(
        "跑 PaperNormalizer 规范化论文：换行、表格、标题、图注/表注编号、空行。"
        "**不写文件**——把 normalized 交回调用方决定是否落盘。return_content=false 时只回改动清单。"
    )
)
def normalize_paper(md_path: str, return_content: bool = True) -> dict:
    md, err = _read_text(md_path)
    if err:
        return {"ok": False, "error": err, "normalized": "", "fixes": []}
    res = _normalize_paper(md)
    if not return_content:
        res.pop("normalized", None)
    res["source"] = Path(md_path).name
    return res


@server.tool(
    description=(
        "抽 PDF 的文字层，返回正文与字数。只做文本——公式/图表若是图片则抽不到，"
        "那需要多模态识别，本工具不做。"
    )
)
def extract_pdf_text(pdf_path: str) -> dict:
    return _extract_pdf_text(pdf_path)


@server.tool(
    description=(
        "把某个 task_id 的 res.md 导出为 docx 或 pdf（走 pandoc）。"
        "导出前后会校验 res.md 是否被改写——pandoc 链路会把表格换成 [TABLE_n] 占位符，"
        "历史上曾写回且不还原，导致交付物丢表；这里改了就还原，并在 md_restored 里报告。"
    )
)
def export_paper(task_id: str, fmt: str = "docx") -> dict:
    return _export_paper(task_id, fmt=fmt)


@server.tool(
    description=(
        "在本地 Jupyter 内核里执行一段 Python，返回输出。"
        "需要显式设置 MODELING_ALLOW_LOCAL_EXEC=1（fail-closed 安全设计，不替你开）。"
        "每次调用起新内核、用完即关——慢几秒，换「结果不被上一次残留污染」。"
    )
)
def run_python(code: str, timeout_s: int = 180) -> dict:
    return _run_python(code, timeout_s=timeout_s)


@server.tool(
    description="用 OpenAlex 搜学术论文，返回标题/作者/年份/摘要。不需要 API key。"
)
async def search_papers(query: str, limit: int = 8) -> dict:
    return await _search_papers(query, limit=limit)


@server.tool(
    description=(
        "联网搜索（Tavily），返回原始结果，不做 LLM 提炼。"
        "缺 TAVILY_API_KEY 时明确报错，不返回空列表——空列表无法区分「没配」和「没搜到」。"
    )
)
async def web_search(query: str, max_results: int = 5) -> dict:
    return await _web_search(query, max_results=max_results)


@server.tool(
    description=(
        "检索知识库，**双链路**。link=rag 向量检索（找片段）/ wiki 概念页（找定义与相关概念）/ all 两者都要。"
        "库不存在时明确报错，不返回空列表。"
    )
)
async def search_knowledge(query: str, top_k: int = 5, link: str = "rag") -> dict:
    return await _search_knowledge(query, top_k=top_k, link=link)


@server.tool(
    description="在 Wiki 里按概念名/关键词找页（可按线过滤：method / case）。"
)
def wiki_search(query: str, line: str | None = None, top_k: int = 5) -> dict:
    return _wiki_search(query, line=line, top_k=top_k)


@server.tool(
    description="读一个 Wiki 概念页：正文 + 出链 + 入链（谁引用了它）。"
)
def wiki_read(title: str) -> dict:
    return _wiki_read(title)


@server.tool(description="列出 Wiki 的所有页（可按线过滤）。")
def wiki_index(line: str | None = None) -> dict:
    return _wiki_index(line=line)


@server.tool(
    description=(
        "Wiki 体检：死链、孤儿、空页、同名。全本地，不联网。"
        "生成/编辑概念页之后应当跑一次——写进去是一回事，连不连得起来是另一回事。"
    )
)
def wiki_lint() -> dict:
    return _wiki_lint()


@server.tool(
    description=(
        "建/重建本地知识库。默认索引 docs/、skills/、README.md（路径相对 backend/）。"
        "provider 留空则自动：有 DASHSCOPE_API_KEY 用阿里云 text-embedding-v3，"
        "否则用本地 hashing（零下载零 key）。"
    )
)
def index_knowledge(
    paths: list[str] | None = None,
    provider: str | None = None,
) -> dict:
    return _index_knowledge(paths=paths, provider=provider)


@server.tool(
    description=(
        "一次跑完论文审计：数值一致性 + 陈旧残留。"
        "claims / pairs 结构同 audit_claims / scan_stale。"
        "任一 FAIL 或非合法 UNKNOWN 都会让 overall 不为 pass。"
    )
)
def audit_paper(
    paper_path: str,
    claims: list[dict] | None = None,
    pairs: list[dict] | None = None,
) -> dict:
    paper, err = _read_text(paper_path)
    name = Path(paper_path).name
    if err:
        return {
            "overall": "unknown",
            "counts": {"pass": 0, "fail": 0, "unknown": 1},
            "blocked": [err],
            "report": f"=== audit_paper · {name} ===\n  [UNKNOWN] {err}",
        }

    parts: list[CheckReport] = []
    if claims:
        c = _audit_claims(paper, [Claim(**x) for x in claims], subject=name)
        parts.append(c)
    if pairs:
        parts.append(_scan_stale(paper, [StalePair(**x) for x in pairs]))

    if not parts:
        return {
            "overall": "unknown",
            "counts": {"pass": 0, "fail": 0, "unknown": 1},
            "blocked": ["（没有提供 claims 或 pairs）"],
            "report": "=== audit_paper ===\n  [UNKNOWN] 没给任何检查项——这不是通过，是没检查",
        }

    # 合并：只要有一个不通过，整体就不通过；UNKNOWN 优先于 PASS
    order = {Verdict.FAIL: 2, Verdict.UNKNOWN: 1, Verdict.PASS: 0}
    worst = max((p.overall for p in parts), key=lambda v: order[v])
    blocked = [i.name for p in parts for i in p.blocked]
    return {
        "overall": worst.value,
        "counts": {
            "pass": sum(p.count(Verdict.PASS) for p in parts),
            "fail": sum(p.count(Verdict.FAIL) for p in parts),
            "unknown": sum(p.count(Verdict.UNKNOWN) for p in parts),
        },
        "blocked": blocked,
        "report": "\n\n".join(p.render() for p in parts),
    }


@server.tool(description="列出本服务器提供的工具与三态语义（自检用）。")
def describe() -> dict:
    return {
        "server": SERVER_NAME,
        "version": VERSION,
        "tools": [
            "audit_claims",
            "scan_stale",
            "scan_orphan_numbers",
            "verify_tables",
            "audit_paper_structure",
            "validate_paper_format",
            "normalize_paper",
            "extract_pdf_text",
            "export_paper",
            "run_python",
            "search_papers",
            "web_search",
            "search_knowledge",
            "index_knowledge",
            "wiki_search",
            "wiki_read",
            "wiki_index",
            "wiki_lint",
            "audit_paper",
            "paper_style_audit",
            "describe",
        ],
        "verdicts": {
            "pass": "有证据支持",
            "fail": "有证据反对",
            "unknown": "没检查成（文件读不到/权威值缺失/表名列名错）——按不通过处理",
        },
        "rule": "unknown 只有在 allowed_skip=true 的合法空集上才放行，且仍不记为 pass",
    }


def main() -> None:
    """console script 入口：stdio 传输。"""
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
