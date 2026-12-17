"""混合检索器：BM25 稀疏召回 + 向量稠密召回，加权融合。

设计取舍：
- 语料规模小（数百 chunk），全量打分即可，不需要 ANN 索引；
- 中文短查询下 BM25 对关键词命中敏感、向量对同义表达敏感，二者互补；
- 融合前各自做 min-max 归一化，避免量纲差异导致单一通道垄断。
"""

from __future__ import annotations

import math
import re
from collections import Counter

from .. import db
from . import embedder, vectorstore

_CACHE: dict = {"version": 0, "chunks": [], "df": Counter(), "avgdl": 0.0, "tf": []}


def _version() -> int:
    row = db.query_one("SELECT COUNT(*) AS c, IFNULL(MAX(id),0) AS m FROM kb_chunks")
    return int((row or {}).get("c", 0)) * 1000003 + int((row or {}).get("m", 0))


def _load() -> None:
    v = _version()
    if _CACHE["version"] == v and _CACHE["chunks"]:
        return
    rows = db.query(
        "SELECT c.id, c.doc_id, c.seq, c.text, c.embedding, d.title, d.category, d.source"
        " FROM kb_chunks c JOIN kb_documents d ON d.id = c.doc_id ORDER BY c.id"
    )
    df: Counter = Counter()
    tfs: list[Counter] = []
    total_len = 0
    for r in rows:
        toks = embedder.tokenize(r["text"])
        tf = Counter(toks)
        tfs.append(tf)
        df.update(set(toks))
        total_len += len(toks)
        r["_vec"] = embedder.loads(r["embedding"])
        r["_len"] = len(toks)
    _CACHE.update(
        {
            "version": v,
            "chunks": rows,
            "df": df,
            "tf": tfs,
            "avgdl": (total_len / len(rows)) if rows else 1.0,
        }
    )


#: 检索超参数默认值。全部可通过 `app_settings.rag` 覆盖，
#: 便于离线评估脚本做网格搜索（见 tests/tune_rag.py）而不必改代码。
DEFAULTS: dict[str, float] = {
    "hybrid_alpha": 0.55,  # 0 = 纯 BM25，1 = 纯向量
    "bm25_k1": 1.5,  # 词频饱和度
    "bm25_b": 0.75,  # 长度归一化强度
    "dual_threshold": 0.35,  # 判定"双通道同时命中"的归一化分值门槛
    "dual_boost": 1.12,  # 双通道同时命中的加权系数
    "expand_enabled": True,  # 短片段是否回填相邻上下文（small-to-big）
    "expand_min_chars": 120,  # 短于此长度的片段才回填
    "expand_max_chars": 640,  # 回填后的总长度上限
    "vector_store": "flat",  # 稠密通道索引类型：flat（精确）| ivf（近似）
}


def cfg_of(cfg: dict | None = None) -> dict:
    """用默认值兜底出完整检索参数，缺省项不影响历史行为。"""
    merged = dict(DEFAULTS)
    merged.update(db.get_setting("rag") or {})
    if cfg:
        merged.update(cfg)
    return merged


def _dense_store(cfg: dict):
    """按配置构建稠密索引。索引本身与切片同源，切片版本变化时重建。"""
    _load()
    name = str(cfg.get("vector_store", DEFAULTS["vector_store"]) or "flat")
    ver = (len(_CACHE["chunks"]), name)
    if _CACHE.get("store_ver") != ver:
        _CACHE["store"] = vectorstore.build(
            name, [(i, c["_vec"]) for i, c in enumerate(_CACHE["chunks"])]
        )
        _CACHE["store_ver"] = ver
    return _CACHE["store"]


def store_stats(cfg: dict | None = None) -> dict:
    """当前稠密索引的规模与参数（接口可观测性用）。"""
    return _dense_store(cfg_of(cfg)).stats()
    return _CACHE["store"]


def _bm25_scores(query: str, cfg: dict | None = None) -> list[float]:
    _load()
    chunks, df, tfs = _CACHE["chunks"], _CACHE["df"], _CACHE["tf"]
    n = max(len(chunks), 1)
    avgdl = _CACHE["avgdl"] or 1.0
    # k1 / b 可配置，用于离线网格搜索调参（默认值与原始实现一致）
    k1 = float((cfg or {}).get("bm25_k1", DEFAULTS["bm25_k1"]))
    b = float((cfg or {}).get("bm25_b", DEFAULTS["bm25_b"]))
    q_tokens = [t for t in embedder.tokenize(query)]
    q_tf = Counter(q_tokens)
    scores = [0.0] * len(chunks)
    for term, qn in q_tf.items():
        dfi = df.get(term, 0)
        if dfi == 0:
            continue
        idf = math.log(1 + (n - dfi + 0.5) / (dfi + 0.5))
        for i, tf in enumerate(tfs):
            f = tf.get(term, 0)
            if not f:
                continue
            dl = chunks[i]["_len"] or 1
            denom = f + k1 * (1 - b + b * dl / avgdl)
            scores[i] += idf * (f * (k1 + 1)) / denom * min(qn, 3)
    return scores


def _norm(scores: list[float]) -> list[float]:
    if not scores:
        return []
    lo, hi = min(scores), max(scores)
    if hi - lo < 1e-9:
        return [0.0 for _ in scores]
    return [(s - lo) / (hi - lo) for s in scores]


#: 切片文本的 `[文档 > 小节] ` 前缀。回填时邻居不再重复携带该前缀。
_HEAD_PREFIX = re.compile(r"^\[[^\]]*\]\s*")


def _neighbor_index() -> dict[tuple[int, int], dict]:
    """(doc_id, seq) → chunk。用于短片段的上下文回填。"""
    if _CACHE.get("nkey") != len(_CACHE["chunks"]):
        _CACHE["nkey"] = len(_CACHE["chunks"])
        _CACHE["nidx"] = {(c["doc_id"], c["seq"]): c for c in _CACHE["chunks"]}
    return _CACHE["nidx"]


def _expand_text(row: dict, cfg: dict) -> str:
    """短片段上下文补全（small-to-big）。

    为什么要做：按「标题 + 段落」切分后，一个小节常被拆成
    「导语 / 列表本体 / 收尾」三片。问句里的判别词（如"自检""审核"）多半落在
    导语里，于是导语片段拿到高分，而真正承载答案的列表片段却排不进来——
    离线评估里这表现为 Context Recall 掉点（见 data/eval/qa.csv 的 E44）。

    做法：短于阈值的命中片段，按 seq 向左右各扩散若干格，把同一小节的相邻
    正文拼回来。**只影响返回给模型的上下文，不改变打分与库内切片**，
    因此既保住了细粒度检索的精确度，又补上了被切断的语义完整性。
    """
    base = row["text"]
    if not cfg.get("expand_enabled", True):
        return base
    if len(base) >= int(cfg.get("expand_min_chars", 120)):
        return base
    max_chars = int(cfg.get("expand_max_chars", 640))
    m = _HEAD_PREFIX.match(base)
    prefix = m.group(0) if m else ""
    bodies: dict[int, str] = {}
    body = _HEAD_PREFIX.sub("", base)
    if body:
        bodies[row["seq"]] = body
    total = len(base)
    nidx = _neighbor_index()
    for step in range(1, 4):
        if total >= max_chars:
            break
        for delta in (-step, step):
            nb = nidx.get((row["doc_id"], row["seq"] + delta))
            if nb is None:
                continue
            nb_body = _HEAD_PREFIX.sub("", nb["text"]).strip()
            if not nb_body or nb_body in bodies.values():
                continue
            bodies[nb["seq"]] = nb_body
            total += len(nb_body)
    if len(bodies) <= 1:
        return base
    return prefix + "\n".join(bodies[k] for k in sorted(bodies))


def retrieve(
    query: str,
    top_k: int = 5,
    category: str | None = None,
    cfg: dict | None = None,
) -> list[dict]:
    """返回 [{score, text, title, category, source, chunk_id, bm25, vector}]。"""
    _load()
    chunks = _CACHE["chunks"]
    if not chunks:
        return []
    cfg = cfg_of(cfg)
    alpha = float(cfg.get("hybrid_alpha", DEFAULTS["hybrid_alpha"]))
    dual_threshold = float(cfg.get("dual_threshold", DEFAULTS["dual_threshold"]))
    dual_boost = float(cfg.get("dual_boost", DEFAULTS["dual_boost"]))

    emb = embedder.Embedder(cfg)
    qvec = emb.embed_one(query)

    bm = _bm25_scores(query, cfg)
    # 稠密通道交给可插拔索引；flat 与改造前的逐条余弦完全等价
    vec_scores = _dense_store(cfg).scores(qvec)
    bm_n, vec_n = _norm(bm), _norm(vec_scores)

    results: list[dict] = []
    for i, c in enumerate(chunks):
        if category and category not in ("", "全部") and c["category"] != category:
            continue
        score = alpha * vec_n[i] + (1 - alpha) * bm_n[i]
        # 双通道同时命中的片段给予小额加权，抑制单一通道偶然高分
        if bm_n[i] > dual_threshold and vec_n[i] > dual_threshold:
            score *= dual_boost
        score = min(1.0, score)
        results.append(
            {
                "chunk_id": c["id"],
                "doc_id": c["doc_id"],
                "seq": c["seq"],
                "title": c["title"],
                "category": c["category"],
                "source": c["source"],
                "text": c["text"],
                "score": round(score, 4),
                "bm25": round(bm_n[i], 4),
                "vector": round(vec_n[i], 4),
            }
        )
    results.sort(key=lambda x: x["score"], reverse=True)
    results = results[: max(1, top_k)]
    for r in results:
        expanded = _expand_text(r, cfg)
        if expanded != r["text"]:
            r["expanded"] = True
            r["text"] = expanded
    return results


def build_context(
    query: str, top_k: int = 5, category: str | None = None
) -> tuple[str, list[dict]]:
    """构造注入 Prompt 的检索上下文。"""
    hits = retrieve(query, top_k=top_k, category=category)
    if not hits:
        return "（知识库暂无命中）", []
    lines = []
    for i, h in enumerate(hits, 1):
        lines.append(
            f"[K{i}] 来源《{h['title']}》· 分类 {h['category']} · 相关度 {h['score']:.3f}\n{h['text']}"
        )
    return "\n\n".join(lines), hits
