"""Wiki 知识库：概念页 + 双向链接 + 体检。

与 RAG 链路的分工
------------------
- **RAG**（`kb.py`）：给一句话，按向量相似度找**片段**。适合"我记得提过某个数"。
- **Wiki**（本模块）：给一个**概念名**，拿到一页结构化定义、要点、相关概念。
  链接是显式的 `[[页面名]]`，跨页的"这件事和那件事有关"写在页里，不靠相似度猜。

两条链路并存，由 `search_knowledge(link=...)` 统一入口选择：
`rag` / `wiki` / `all`。

双链路（照 weflow-cli 的 `KNOWLEDGE_LINES` 设计）
------------------------------------------------
每条线 = (线 id, 根目录, 展示名)。本项目的两条线：

- `method` —— 方法与判据（从 `docs/`、`skills/` 提炼）
- `case`   —— 真实案例（从各测试题的交付物与迭代记录提炼）

同一个概念名在两条线上可以各有一页，**那是设计，不是重复**：
"熵权-TOPSIS" 在 method 线是方法本身，在 case 线是"A 题里我们怎么用的"。

体检四样（照 weflow-cli 的 `wiki_lint.py`）
-------------------------------------------
死链、孤儿、空页、同名。生成那一步不会告诉你这些——写进去是一回事，
连不连得起来是另一回事。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

WIKI_ROOT = "data/wiki"

# (线 id, 子目录, 展示名)
LINES: tuple[tuple[str, str, str], ...] = (
    ("method", "concepts", "方法与判据"),
    ("case", "cases", "真实案例"),
)

MIN_BODY_CHARS = 80

_LINK = re.compile(r"\[\[([^\]]+)\]\]")
_FM = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)


@dataclass
class Page:
    line: str
    slug: str
    title: str
    aliases: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)
    body: str = ""
    links: list[str] = field(default_factory=list)
    path: str = ""

    @property
    def names(self) -> list[str]:
        return [self.title, *self.aliases]


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    m = _FM.match(text)
    if not m:
        return {}, text
    meta: dict[str, Any] = {}
    for line in m.group(1).splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        v = v.strip()
        if v.startswith("[") and v.endswith("]"):
            meta[k.strip()] = [x.strip() for x in v[1:-1].split(",") if x.strip()]
        else:
            meta[k.strip()] = v
    return meta, text[m.end() :]


def _as_list(v: Any) -> list[str]:
    if isinstance(v, list):
        return [str(x) for x in v]
    if isinstance(v, str) and v.strip():
        return [x.strip() for x in v.split(",") if x.strip()]
    return []


def _load_line(root: Path, line: str, sub: str) -> dict[str, Page]:
    d = root / sub
    pages: dict[str, Page] = {}
    if not d.exists():
        return pages
    for f in sorted(d.glob("*.md")):
        text = f.read_text(encoding="utf-8")
        meta, body = _parse_frontmatter(text)
        title = str(meta.get("title") or f.stem).strip()
        page = Page(
            line=line,
            slug=f.stem,
            title=title,
            aliases=_as_list(meta.get("aliases") or meta.get("alias")),
            topics=_as_list(meta.get("topics") or meta.get("topic")),
            body=body.strip(),
            links=[x.strip() for x in _LINK.findall(body)],
            path=str(f),
        )
        pages[page.slug] = page
    return pages


def load_all(wiki_root: str = WIKI_ROOT) -> dict[str, dict[str, Page]]:
    """{线 id: {slug: Page}}"""
    root = Path(wiki_root)
    return {line: _load_line(root, line, sub) for line, sub, _label in LINES}


def _find(pages: dict[str, Page], needle: str) -> Page | None:
    """按 slug / 标题 / 别名找页。"""
    n = needle.strip()
    if n in pages:
        return pages[n]
    for p in pages.values():
        if n in p.names:
            return p
    return None


def _terms(query: str) -> list[str]:
    """把查询切成可匹配的单元。

    中文没有空格，整句当一个词的话永远匹配不上——这是最初版本的实际缺陷：
    「数据很少怎么预测」返回空，「2026C 踩了什么坑」才命中（因为含空格）。
    所以对中文长片段按 2-gram 切：「数据很少怎么预测」→ 数据/据很/很少/少怎/怎么/么预/预测。
    """
    out: list[str] = []
    for part in re.split(r"[\s,，、]+", query.lower()):
        p = part.strip()
        if not p:
            continue
        if len(p) >= 3 and re.search(r"[\u4e00-\u9fff]", p):
            out.extend(p[i : i + 2] for i in range(len(p) - 1))
        else:
            out.append(p)
    # 去重保序
    seen: set[str] = set()
    uniq: list[str] = []
    for t in out:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq


def _score(page: Page, terms: list[str]) -> float:
    """标题/别名命中权重高，正文命中权重低。不做向量，纯字符匹配。"""
    s = 0.0
    title = page.title.lower()
    aliases = [a.lower() for a in page.aliases]
    body = page.body.lower()
    for t in terms:
        if t in title:
            s += 5.0
        if any(t in a for a in aliases):
            s += 4.0
        s += body.count(t) * 0.3
    return s


def search(
    query: str,
    line: str | None = None,
    top_k: int = 5,
    wiki_root: str = WIKI_ROOT,
) -> dict[str, Any]:
    """按概念名/关键词找页。返回命中页的摘要。"""
    if not query.strip():
        return {"ok": False, "error": "query 为空"}
    all_pages = load_all(wiki_root)
    if not any(all_pages.values()):
        return {
            "ok": False,
            "error": f"Wiki 是空的（{wiki_root}）。先建概念页，或用 wiki_bootstrap。",
        }

    terms = _terms(query)
    hits: list[tuple[float, Page]] = []
    for lid, pages in all_pages.items():
        if line and lid != line:
            continue
        for p in pages.values():
            s = _score(p, terms)
            if s > 0:
                hits.append((s, p))
    hits.sort(key=lambda x: -x[0])

    items = [
        {
            "score": round(s, 2),
            "line": p.line,
            "title": p.title,
            "topics": p.topics,
            "excerpt": p.body[:220].replace("\n", " "),
            "links": p.links[:6],
        }
        for s, p in hits[:top_k]
    ]
    return {"ok": True, "count": len(items), "items": items}


def read(title: str, wiki_root: str = WIKI_ROOT) -> dict[str, Any]:
    """读一页，并给出它的出链与入链。"""
    all_pages = load_all(wiki_root)
    for lid, pages in all_pages.items():
        p = _find(pages, title)
        if p is None:
            continue
        inbound = [
            q.title
            for other in all_pages.values()
            for q in other.values()
            if p.title in q.links or p.slug in q.links
        ]
        return {
            "ok": True,
            "line": p.line,
            "title": p.title,
            "aliases": p.aliases,
            "topics": p.topics,
            "body": p.body,
            "outbound": p.links,
            "inbound": sorted(set(inbound)),
            "path": p.path,
        }
    return {"ok": False, "error": f"没有这一页：{title!r}"}


def index(line: str | None = None, wiki_root: str = WIKI_ROOT) -> dict[str, Any]:
    """列出所有页（可按线过滤）。"""
    all_pages = load_all(wiki_root)
    out: dict[str, list[str]] = {}
    for lid, pages in all_pages.items():
        if line and lid != line:
            continue
        out[lid] = sorted(p.title for p in pages.values())
    return {
        "ok": True,
        "lines": [{"line": lid, "label": label, "count": len(out.get(lid, []))}
                  for lid, _sub, label in LINES],
        "pages": out,
    }


def lint(wiki_root: str = WIKI_ROOT) -> dict[str, Any]:
    """体检：死链 / 孤儿 / 空页 / 同名。"""
    all_pages = load_all(wiki_root)
    if not any(all_pages.values()):
        return {"ok": False, "error": f"Wiki 是空的（{wiki_root}）"}

    # 全库已知名字（跨线），用于解析链接
    known: set[str] = set()
    for pages in all_pages.values():
        for p in pages.values():
            known.add(p.title)
            known.add(p.slug)
            known.update(p.aliases)

    dead: list[dict[str, str]] = []
    empty: list[dict[str, str]] = []
    inbound_count: dict[str, int] = {f"{p.line}/{p.title}": 0 for pages in all_pages.values() for p in pages.values()}

    for pages in all_pages.values():
        for p in pages.values():
            for link in p.links:
                if link not in known:
                    dead.append({"page": p.title, "link": link, "line": p.line})
            if len(re.sub(r"\s", "", p.body)) < MIN_BODY_CHARS:
                empty.append({"page": p.title, "line": p.line, "chars": len(p.body)})
            # 入链统计
            for other in all_pages.values():
                for q in other.values():
                    if q is p:
                        continue
                    if p.title in q.links or p.slug in q.links:
                        inbound_count[f"{p.line}/{p.title}"] += 1

    orphans = [k for k, v in inbound_count.items() if v == 0]

    # 同名：跨线/同线标题重复
    seen: dict[str, list[str]] = {}
    for pages in all_pages.values():
        for p in pages.values():
            seen.setdefault(p.title, []).append(p.slug)
    dup = {k: v for k, v in seen.items() if len(v) > 1}

    items = []
    items.append({"kind": "死链", "count": len(dead), "detail": dead[:10]})
    items.append({"kind": "孤儿", "count": len(orphans), "detail": orphans[:10]})
    items.append({"kind": "空页", "count": len(empty), "detail": empty[:10]})
    items.append({"kind": "同名", "count": len(dup), "detail": list(dup.items())[:10]})

    return {
        "ok": True,
        "total_pages": sum(len(v) for v in all_pages.values()),
        "items": items,
        "clean": all(i["count"] == 0 for i in items),
    }
