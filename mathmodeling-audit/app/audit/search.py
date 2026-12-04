"""检索类工具：学术检索（OpenAlex）与联网搜索（Tavily）。

**为什么不直接包装 `WebSearcher`：** 它的 `search()` 依赖 `self.llm.task_id`、
`redis_manager.publish_message()` 和 `state_store` 缓存。为了让一个 MCP 工具能用，
就要求调用方先起 Redis、配好 LLM——这不是"工具"，是"又一个运行时"。
所以联网搜索这里直连 Tavily 的 HTTP 接口，只取原始结果，不做 LLM 提炼。

**缺 key 一律明确报错，不返回空列表。** 原实现 `if not settings.TAVILY_API_KEY:
return []` —— 调用方无法区分"没配 key"和"搜了确实没结果"，正是这个项目反复
在防的「看起来能用、实际没配」。这里改成 `ok=False` + 原因。
"""

from __future__ import annotations

from typing import Any


async def search_papers(query: str, limit: int = 8) -> dict[str, Any]:
    """用 OpenAlex 搜学术论文。不需要 key；配了 email/api_key 会进礼貌池。"""
    if not query.strip():
        return {"ok": False, "error": "query 为空"}

    try:
        from ..config.setting import settings
        from ..tools.openalex_scholar import OpenAlexScholar
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"检索模块不可用: {e}"}

    try:
        scholar = OpenAlexScholar(
            task_id="mcp",
            email=getattr(settings, "OPENALEX_EMAIL", None),
            api_key=getattr(settings, "OPENALEX_API_KEY", None),
        )
        papers = await scholar.search_papers(query, limit=limit)
    except Exception as e:  # noqa: BLE001 — 网络/接口失败
        msg = str(e)
        if "429" in msg or "rate limit" in msg.lower():
            return {
                "ok": False,
                "error": (
                    "OpenAlex 匿名检索被限流（429）。"
                    "配置 settings.OPENALEX_API_KEY 可获得稳定额度，"
                    "或稍后重试。注意：OPENALEX_EMAIL 只是「礼貌池」，"
                    "不提供也能搜，但不解决限流。"
                ),
            }
        return {"ok": False, "error": f"OpenAlex 检索失败: {msg[:300]}"}

    if not papers:
        # 真的搜到了 0 条：这是「结果为空」，不是「没搜成」，如实区分
        return {"ok": True, "count": 0, "papers": [], "text": ""}

    return {
        "ok": True,
        "count": len(papers),
        "papers": papers,
        "text": scholar.papers_to_str(papers),
    }


async def web_search(query: str, max_results: int = 5) -> dict[str, Any]:
    """直连 Tavily 搜索，返回原始结果（不做 LLM 提炼）。"""
    if not query.strip():
        return {"ok": False, "error": "query 为空"}

    try:
        from ..config.setting import settings
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"配置不可用: {e}"}

    key = getattr(settings, "TAVILY_API_KEY", None)
    if not key:
        return {
            "ok": False,
            "error": "TAVILY_API_KEY 未配置（原实现会静默返回空列表，这里明确报错）",
        }

    try:
        import httpx

        async with httpx.AsyncClient(timeout=40) as client:
            resp = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": key,
                    "query": query,
                    "search_depth": "advanced",
                    "max_results": max_results,
                    "include_answer": True,
                },
            )
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"Tavily 请求失败: {e}"}

    results = data.get("results") or []
    return {
        "ok": True,
        "count": len(results),
        "answer": data.get("answer") or "",
        "results": [
            {"title": r.get("title"), "url": r.get("url"), "content": r.get("content")}
            for r in results
        ],
    }


async def search_knowledge(query: str, top_k: int = 5, link: str = "rag") -> dict[str, Any]:
    """检索知识库。**双链路**，由 `link` 选择：

    - `rag`（默认）—— 向量检索，找**片段**。适合"我记得提过某个数"
    - `wiki` —— 概念页检索，找**一页结构化定义 + 相关概念**。适合"这是什么东西"
    - `all` —— 两条都给

    RAG 用 `app/audit/kb.py`（本地 hashing / 阿里云 DashScope）。
    Wiki 用 `app/audit/wiki.py`（概念页 + 双向链接）。
    """
    if not query.strip():
        return {"ok": False, "error": "query 为空"}

    link = (link or "rag").lower()
    if link not in ("rag", "wiki", "all"):
        return {"ok": False, "error": f"link 只支持 rag / wiki / all，收到 {link!r}"}

    if link == "wiki":
        from .wiki import search as wiki_search

        return wiki_search(query, top_k=top_k)

    from .kb import search as _kb_search

    rag = _kb_search(query, top_k=top_k)
    if link == "rag":
        return rag

    from .wiki import read as wiki_read
    from .wiki import search as wiki_search

    # 双链路联动：RAG 命中的片段若来自 wiki 页，把这些页的**元信息**一并给出，
    # 调用方据此可以再 wiki_read 拿整页，不用从片段反推页名。
    linked: list[dict[str, Any]] = []
    seen: set[str] = set()
    for it in rag.get("items") or []:
        wp = it.get("wiki_page")
        if not wp or wp in seen:
            continue
        seen.add(wp)
        page = wiki_read(wp)
        if page.get("ok"):
            linked.append(
                {
                    "title": page["title"],
                    "line": page["line"],
                    "topics": page["topics"],
                    "inbound": page.get("inbound", [])[:3],
                }
            )

    return {
        "ok": True,
        "rag": rag,
        "wiki": wiki_search(query, top_k=top_k),
        "linked_pages": linked,
    }


def index_knowledge(
    paths: list[str] | None = None,
    out_path: str | None = None,
    provider: str | None = None,
) -> dict[str, Any]:
    """建/重建知识库。

    默认索引本项目**全部** Markdown（相对 `backend/`）：

    - `../docs`、`skills`、`../README.md` —— 设计文档与判据
    - `data/wiki` —— 197 个 wiki 页（方法/案例），切成块后并入同一向量库

    provider: None=自动（有 `DASHSCOPE_API_KEY` 用阿里云，否则本地 hashing）
    """
    from .kb import KB_PATH, build_kb

    targets = paths or ["../docs", "skills", "../README.md", "data/wiki"]
    return build_kb(targets, out_path=out_path or KB_PATH, provider=provider)
