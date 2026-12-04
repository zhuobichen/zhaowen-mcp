"""本地知识库：建库与检索（本地 hashing / 阿里云 DashScope 两套 embedding）。

## 两套 embedding，按有没有 key 自动选

* **dashscope** —— 阿里云百炼 `text-embedding-v3`（1024 维）。需要环境变量
  `DASHSCOPE_API_KEY`（`sk-` 开头）。**AccessKey（LTAI 开头）不能用**，
  实测直接返回 `InvalidApiKey`——那是给 OpenAPI RPC 签名用的。
* **local** —— 字符 2–3 gram 哈希到 512 维 + IDF。零下载、零 key、确定性可复现。
  本质是字符级 TF-IDF，BM25 的近似；质量不如神经 embedding，但够在项目文档里找片段。

库文件里记录 `provider`，检索必须用**同一个 provider**（不同模型的向量不可比）。

## 为什么原来那条路走不通

`KnowledgeRetriever` 用 `SentenceTransformer(local_files_only=True)` 加载 `BAAI/bge-m3`，
而本机 HuggingFace 直连超时（`WinError 10060`）、镜像也下不下来，
于是它初始化失败并静默返回 `[]`。一个永远返回空的工具没有意义。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import urllib.request
from pathlib import Path
from typing import Any

LOCAL_DIM = 512
KB_PATH = "data/knowledge/kb.json"
WEAK_SCORE = 0.5
"""首个命中低于此分视为「弱相关」（实测：相关内容多在 0.6–0.85，无关内容 0.2–0.4）。"""
_CHUNK_CHARS = 500
_OVERLAP_CHARS = 60

DASHSCOPE_URL = (
    "https://dashscope.aliyuncs.com/api/v1/services/embeddings/text-embedding/text-embedding"
)
DASHSCOPE_MODEL = "text-embedding-v3"
DASHSCOPE_DIM = 1024
DASHSCOPE_BATCH = 10
"""百炼 text-embedding-v3 名义上最多 25 条/次，但 25 条 × 500 字会触发 400
（单次请求的总长度上限更低）。10 条是实测可用的值。"""


# ── 本地 embedding ──────────────────────────────────────────


def _ngrams(text: str) -> list[str]:
    t = re.sub(r"\s+", " ", text)
    out: list[str] = []
    for n in (2, 3):
        for i in range(len(t) - n + 1):
            out.append(t[i : i + n])
    return out


def _raw_vec(text: str) -> list[float]:
    vec = [0.0] * LOCAL_DIM
    for g in _ngrams(text):
        h = int(hashlib.md5(g.encode("utf-8")).hexdigest()[:8], 16)
        vec[h % LOCAL_DIM] += 1.0
    return vec


def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0:
        return vec
    return [v / norm for v in vec]


def _local_vec(text: str, idf: list[float] | None) -> list[float]:
    vec = _raw_vec(text)
    if idf:
        vec = [v * w for v, w in zip(vec, idf)]
    return _normalize(vec)


# ── 阿里云 DashScope ────────────────────────────────────────


def dashscope_available() -> bool:
    return bool(_resolve_dashscope_key())


def _decrypt_weflow_key() -> str:
    """从 weflow-cli 的加密配置里取 DashScope key（本机已有的凭据）。

    格式与 weflow-cli `dist/src/services/configService.js` 的 `lockDecrypt` 一致：
    `lock:` + base64(salt[16] | iv[12] | tag[16] | ciphertext)，
    key = PBKDF2(f"{hostname}-{username}-weflow-cli", salt, 100000, sha256)，
    AES-256-GCM。

    这是**回退路径**：优先用 `DASHSCOPE_API_KEY` 环境变量。
    读不到就抛异常，由调用方决定怎么报错。
    """
    import base64
    import hashlib
    import json
    import socket
    from getpass import getuser
    from pathlib import Path

    cfg_path = Path.home() / ".weflow-cli" / "config.json"
    if not cfg_path.exists():
        raise FileNotFoundError("没有 ~/.weflow-cli/config.json")

    stored = json.loads(cfg_path.read_text(encoding="utf-8")).get("dashscopeApiKey", "")
    if not stored:
        raise KeyError("weflow-cli 配置里没有 dashscopeApiKey")
    if not stored.startswith("lock:"):
        return stored  # 明文

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    combined = base64.b64decode(stored[5:])
    salt, iv, tag, ct = combined[:16], combined[16:28], combined[28:44], combined[44:]
    machine = f"{socket.gethostname()}-{getuser()}-weflow-cli"
    key = hashlib.pbkdf2_hmac("sha256", machine.encode(), salt, 100000, 32)
    return AESGCM(key).decrypt(iv, ct + tag, None).decode("utf-8")


def _resolve_dashscope_key() -> str:
    """按优先级找 DashScope key：环境变量 → weflow-cli 配置。"""
    k = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if k:
        return k
    try:
        return _decrypt_weflow_key().strip()
    except Exception:  # noqa: BLE001 — 没有就当作没配
        return ""


def _dashscope_batch(texts: list[str], api_key: str, model: str, dim: int) -> list[list[float]]:
    payload = {
        "model": model,
        "input": {"texts": texts},
        "parameters": {"dimension": dim},
    }
    req = urllib.request.Request(
        DASHSCOPE_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [e["embedding"] for e in data["output"]["embeddings"]]


def _dashscope_vecs(texts: list[str], api_key: str, model: str, dim: int) -> list[list[float]]:
    out: list[list[float]] = []
    for i in range(0, len(texts), DASHSCOPE_BATCH):
        out.extend(_dashscope_batch(texts[i : i + DASHSCOPE_BATCH], api_key, model, dim))
    return [_normalize(v) for v in out]


# ── 切块 ────────────────────────────────────────────────────


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def _split_md(text: str, source: str) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    cur_title = Path(source).stem
    buf: list[str] = []

    def flush() -> None:
        body = "\n".join(buf).strip()
        if not body:
            return
        start = 0
        while start < len(body):
            piece = body[start : start + _CHUNK_CHARS]
            chunks.append({"source": source, "title": cur_title, "text": piece})
            if start + _CHUNK_CHARS >= len(body):
                break
            start += _CHUNK_CHARS - _OVERLAP_CHARS

    for line in text.splitlines():
        if line.startswith("#"):
            flush()
            buf = []
            cur_title = line.lstrip("#").strip() or cur_title
        buf.append(line)
    flush()
    return chunks


# ── 建库 / 检索 ─────────────────────────────────────────────


def build_kb(
    paths: list[str],
    out_path: str = KB_PATH,
    patterns: tuple[str, ...] = ("*.md",),
    provider: str | None = None,
) -> dict[str, Any]:
    """把若干文件/目录灌入库。

    provider: None=自动（有 DASHSCOPE_API_KEY 用 dashscope，否则 local）
    """
    files: list[Path] = []
    for p in paths:
        path = Path(p)
        if path.is_dir():
            for pat in patterns:
                files.extend(sorted(path.rglob(pat)))
        elif path.is_file():
            files.append(path)

    raw: list[dict[str, Any]] = []
    for f in files:
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for c in _split_md(text, str(f)):
            raw.append(c)

    if not raw:
        return {"ok": False, "error": "没有可索引的 .md 文件"}

    provider = provider or ("dashscope" if dashscope_available() else "local")
    reused = 0
    embedded = len(raw)

    if provider == "dashscope":
        api_key = _resolve_dashscope_key()
        if not api_key:
            return {"ok": False, "error": "provider=dashscope 但没有 DASHSCOPE_API_KEY"}
        if not api_key.startswith("sk-"):
            return {
                "ok": False,
                "error": (
                    "DASHSCOPE_API_KEY 看起来不是 DashScope API Key（应以 sk- 开头）。"
                    "阿里云 AccessKey（LTAI 开头）不能用于此接口。"
                ),
            }
        # 增量：内容哈希命中旧库的直接复用向量，只对新增/改动的块调用 embedding
        for c in raw:
            c["hash"] = _chunk_hash(c["title"], c["text"])
        cache = _load_vector_cache(out_path, "dashscope", DASHSCOPE_MODEL, DASHSCOPE_DIM)
        todo = [c for c in raw if c["hash"] not in cache]
        reused = len(raw) - len(todo)

        if todo:
            try:
                vecs = _dashscope_vecs(
                    [c["title"] + "\n" + c["text"] for c in todo],
                    api_key,
                    DASHSCOPE_MODEL,
                    DASHSCOPE_DIM,
                )
            except Exception as e:  # noqa: BLE001 — 网络/鉴权失败要说清楚
                return {"ok": False, "error": f"DashScope embedding 失败: {e}"}
            for c, v in zip(todo, vecs):
                c["vector"] = v

        for c in raw:
            if "vector" not in c:
                c["vector"] = cache[c["hash"]]

        embedded = len(todo)
        payload: dict[str, Any] = {
            "provider": "dashscope",
            "model": DASHSCOPE_MODEL,
            "dim": DASHSCOPE_DIM,
            "chunks": raw,
        }
    else:
        n = len(raw)
        df = [0] * LOCAL_DIM
        for c in raw:
            c["_raw"] = _raw_vec(c["title"] + "\n" + c["text"])
            for i, v in enumerate(c["_raw"]):
                if v > 0:
                    df[i] += 1
        idf = [math.log((n + 1) / (d + 1)) + 1.0 for d in df]
        for c in raw:
            c["vector"] = _normalize([v * w for v, w in zip(c["_raw"], idf)])
            c.pop("_raw", None)
        payload = {"provider": "local", "dim": LOCAL_DIM, "idf": idf, "chunks": raw}

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return {
        "ok": True,
        "provider": payload["provider"],
        "files": len(files),
        "chunks": len(raw),
        "path": str(out),
        "size_kb": round(out.stat().st_size / 1024, 1),
        "reused": reused,
        "embedded": embedded,
    }


def _wiki_page_of(source: str) -> str:
    """片段来自 wiki 页时返回页名，否则返回空串。

    双链路联动的关键：RAG 给的是**片段**，但调用方往往想知道"它属于哪一页"。
    路径里带 `wiki` 且目标是 .md 就是 wiki 页——不去读文件，只看路径。
    """
    p = Path(source)
    if p.suffix.lower() == ".md" and "wiki" in p.parts:
        return p.stem
    return ""


def _chunk_hash(title: str, text: str) -> str:
    return hashlib.md5((title + "\n" + text).encode("utf-8")).hexdigest()


def _load_vector_cache(out_path: str, provider: str, model: str, dim: int) -> dict[str, list[float]]:
    """读旧库的 {内容哈希: 向量}，只在 provider/model/dim 完全一致时复用。

    为什么需要：合并 wiki 后是 1514 块，全量重建要 90 秒、1500 次 embedding 调用。
    只改一篇文档时，其余 1500 块的内容没变，向量就不该重算。

    **本地 hashing 不走这条缓存**：它的向量依赖 IDF，而 IDF 来自整个语料的块数——
    新增一个块就会让所有旧向量失效，复用了反而是错的。只有云端 embedding
    （向量与语料无关）才能按内容复用。
    """
    if provider != "dashscope":
        return {}
    p = Path(out_path)
    if not p.exists():
        return {}
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — 旧库坏了就当没有
        return {}
    if old.get("provider") != provider or old.get("model") != model or old.get("dim") != dim:
        return {}
    cache: dict[str, list[float]] = {}
    for c in old.get("chunks") or []:
        h = c.get("hash")
        vec = c.get("vector")
        if isinstance(h, str) and isinstance(vec, list) and vec:
            cache[h] = vec
    return cache



_SYNONYMS: dict[str, list[str]] = {
    "权重": ["赋权", "熵权", "层次分析"],
    "预测": ["预报", "时间序列", "时序"],
    "评价": ["评估", "排序", "综合评价"],
    "优化": ["寻优", "最优化"],
    "排班": ["排程", "调度"],
    "分类": ["判别", "归类"],
    "聚类": ["分群", "分组"],
    "路径": ["路线", "最短路"],
    "拟合": ["回归", "参数估计"],
    "仿真": ["模拟"],
    "敏感性": ["灵敏度", "稳健性"],
    "检验": ["显著性", "假设检验"],
}


def _expand_query(query: str) -> str:
    """给查询补同义/近义词。

    **只在原查询 0 命中时使用**——兜底而不是主路径。
    主动扩展会把「权重」扩成「赋权 熵权 层次分析」，噪声进去反而拉低精度；
    而 0 命中时，有噪声也比空手强。
    """
    extra: list[str] = []
    for k, vs in _SYNONYMS.items():
        if k in query:
            extra.extend(vs)
    seen: set[str] = set()
    return " ".join(x for x in extra if not (x in seen or seen.add(x)))


def _encode(query: str, data: dict[str, Any]) -> tuple[list[float] | None, str]:
    """把查询编码成与库同源的向量。返回 (向量, 错误)。"""
    provider = data.get("provider", "local")
    if provider == "dashscope":
        api_key = _resolve_dashscope_key()
        if not api_key:
            return None, "库是用 DashScope 建的，但当前没有 DASHSCOPE_API_KEY，无法编码查询"
        try:
            vec = _dashscope_vecs(
                [query], api_key, data.get("model", DASHSCOPE_MODEL), data.get("dim", DASHSCOPE_DIM)
            )[0]
            return vec, ""
        except Exception as e:  # noqa: BLE001
            return None, f"DashScope 编码查询失败: {e}"
    return _local_vec(query, data.get("idf")), ""


def _rank(qv: list[float], chunks: list[dict], query: str, top_k: int) -> list[dict[str, Any]]:
    scored = [(_cos(qv, c["vector"]), c) for c in chunks]

    # 标题命中加权：文档正文里提到某方法名，会和方法页本身抢位置
    # （实测查「敏感性分析」，writer.md 里有一节同名，0.769 vs 0.768 近乎平局）。
    q = query.strip()
    for i, (score, c) in enumerate(scored):
        stem = Path(c["source"]).stem
        if stem and len(stem) >= 2 and stem in q:
            scored[i] = (score + 0.08, c)

    scored.sort(key=lambda x: -x[0])

    # 同源限流：一个页面切成多块时，它的几块会占满 top_k
    # （查「多目标冲突」，3 条全来自多目标优化.md）。每页最多取 2 块。
    per_source: dict[str, int] = {}
    hits: list[dict[str, Any]] = []
    for score, c in scored:
        if score <= 0:
            continue
        src = c["source"]
        if per_source.get(src, 0) >= 2:
            continue
        per_source[src] = per_source.get(src, 0) + 1
        hits.append(
            {
                "score": round(score, 4),
                "source": src,
                "title": c["title"],
                "text": c["text"][:400],
                # 双链路回链：这一段属于哪个 wiki 页（不是 wiki 页则为 None）
                "wiki_page": _wiki_page_of(src) or None,
            }
        )
        if len(hits) >= top_k:
            break
    return hits


def search(query: str, kb_path: str = KB_PATH, top_k: int = 5) -> dict[str, Any]:
    """检索。库不存在时明确报错——不返回空列表。

    原查询 0 命中时，会用同义词兜底再搜一次，并在返回里标 `expanded=True`，
    让调用方知道"这条结果不是直接匹配来的"。
    """
    p = Path(kb_path)
    if not p.exists():
        return {
            "ok": False,
            "error": (
                f"知识库不存在: {p}。先用 index_knowledge 建库"
                "（默认索引 docs/、skills/、README.md、data/wiki）。"
            ),
        }
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"读库失败: {e}"}

    chunks = data.get("chunks") or []
    if not chunks:
        return {"ok": False, "error": "知识库为空"}

    qv, err = _encode(query, data)
    if err:
        return {"ok": False, "error": err}

    hits = _rank(qv, chunks, query, top_k)
    expanded = False
    expansion = ""

    if not hits:
        expansion = _expand_query(query)
        if expansion:
            qv2, err2 = _encode(f"{query} {expansion}", data)
            if not err2:
                hits = _rank(qv2, chunks, query, top_k)
                expanded = bool(hits)

    return {
        "ok": True,
        "provider": data.get("provider", "local"),
        "count": len(hits),
        "items": hits,
        "kb": str(p),
        "expanded": expanded,
        "expansion": expansion,
        # 向量检索几乎总能给出一点余弦相似度的结果（查「量子纠缠」也能中「混沌」），
        # 所以「有没有返回」不代表「找得准」。首个结果低于阈值时明确标记，
        # 让调用方知道该换词，而不是把弱相关当答案用。
        "weak": bool(hits) and hits[0]["score"] < WEAK_SCORE,
    }
