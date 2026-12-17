"""Agent 工具集：为编排循环提供数据访问与检索能力。"""

from __future__ import annotations

import re
from typing import Any

from .. import db
from ..rag import graph, retriever
from ..utils import metrics


def get_product(product_id: int) -> dict:
    row = db.query_one("SELECT * FROM products WHERE id=?", (product_id,))
    if not row:
        raise ValueError(f"商品不存在：{product_id}")
    row["selling_points"] = db.jload(row.get("selling_points"), [])
    row["tags"] = db.jload(row.get("tags"), [])
    shop = db.query_one(
        "SELECT name, platform FROM shops WHERE id=?", (row["shop_id"],)
    )
    row["shop_name"] = (shop or {}).get("name", "")
    row["platform"] = (shop or {}).get("platform", "")
    return row


def get_skus(product_id: int) -> list[dict]:
    rows = db.query("SELECT * FROM skus WHERE product_id=? ORDER BY id", (product_id,))
    return rows


def get_competitors(product_id: int) -> list[dict]:
    rows = db.query(
        "SELECT * FROM competitors WHERE product_id=? ORDER BY price ASC", (product_id,)
    )
    for r in rows:
        r["params_json"] = db.jload(r.get("params_json"), {})
        r["selling_points"] = db.jload(r.get("selling_points"), [])
        r["weak_points"] = db.jload(r.get("weak_points"), [])
    return rows


def get_metrics(product_id: int, limit: int = 12) -> list[dict]:
    rows = db.query(
        "SELECT * FROM metrics WHERE product_id=? ORDER BY period_start DESC LIMIT ?",
        (product_id, limit),
    )
    for r in rows:
        # 派生口径统一在 utils.metrics，保证与大盘、复盘报告取值一致
        metrics.derive(r)
    return rows


def latest_diagnosis(product_id: int) -> dict | None:
    row = db.query_one(
        "SELECT * FROM diagnoses WHERE product_id=? ORDER BY version DESC, id DESC LIMIT 1",
        (product_id,),
    )
    if row:
        row["data_json"] = db.jload(row.get("data_json"), {})
        row["rag_refs"] = db.jload(row.get("rag_refs"), [])
        row["trace_json"] = db.jload(row.get("trace_json"), [])
    return row


def latest_campaign(product_id: int) -> dict | None:
    row = db.query_one(
        "SELECT * FROM campaigns WHERE product_id=? ORDER BY id DESC LIMIT 1",
        (product_id,),
    )
    if row:
        for k in (
            "audience_json",
            "bid_json",
            "budget_json",
            "ab_test_json",
            "expected_json",
            "creative_ids",
        ):
            row[k] = db.jload(row.get(k), {} if k != "creative_ids" else [])
        # 便捷别名，便于下游（复盘引擎）直接读取
        row["expected"] = row["expected_json"]
        row["audience"] = row["audience_json"]
        row["bid"] = row["bid_json"]
        row["budget"] = row["budget_json"]
        row["ab_test"] = row["ab_test_json"]
    return row


def get_creatives(product_id: int) -> list[dict]:
    rows = db.query(
        "SELECT * FROM creatives WHERE product_id=? ORDER BY kind, round_no, id",
        (product_id,),
    )
    for r in rows:
        r["content_json"] = db.jload(r.get("content_json"), {})
    return rows


def get_assets(product_id: int) -> list[dict]:
    rows = db.query(
        "SELECT * FROM assets WHERE product_id=? ORDER BY id DESC", (product_id,)
    )
    for r in rows:
        r["tags"] = db.jload(r.get("tags"), [])
    return rows


# ------------------------------------------------------------ 检索工具


_STOP_QUERY = re.compile(r"[，。、；：！？,.!?;:\s]+")


def build_retrieval_query(product: dict, extra: str = "") -> str:
    """根据商品上下文构造检索 query，提升知识库命中精度。"""
    parts = [
        str(product.get("category") or ""),
        str(product.get("title") or ""),
        str(product.get("lifecycle") or ""),
        " ".join(str(x) for x in (product.get("selling_points") or [])[:4]),
        str(product.get("target_audience") or ""),
    ]
    lifecycle_map = {
        "cold_start": "冷启动 测款",
        "defense": "爆款防守 低价冲击 降本提效",
        "growth": "成长期 放量",
        "mature": "成熟期 复购",
    }
    parts.append(lifecycle_map.get(str(product.get("lifecycle")), ""))
    if extra:
        parts.append(extra)
    q = _STOP_QUERY.sub(" ", " ".join(parts))
    # 附加方法论关键词，扩大召回面
    q += " 运营方法论 转化卡点 价格带 投放实验"
    return q.strip()


def retrieve_knowledge(
    product: dict, extra: str = "", top_k: int = 5
) -> tuple[str, list[dict]]:
    query = build_retrieval_query(product, extra)
    return retriever.build_context(query, top_k=top_k)


def retrieve_full(
    product: dict, extra: str = "", top_k: int = 5, kg_limit: int = 10
) -> dict:
    """一次完成「切片检索 + 图谱检索」，两条通路的 query 完全一致。

    返回 {query, kb_text, hits, kg_text, kg_triples}。

    为什么要双通路：向量切片保留了完整上下文，但长切片里混着背景说明、
    其他操作与例外情况，模型容易串语境；图谱把同一批原文里的约束关系压成
    短三元组，二者互补 —— **切片给证据，图谱给逻辑**。
    """
    query = build_retrieval_query(product, extra)
    kb_text, hits = retriever.build_context(query, top_k=top_k)
    kg_text, triples = graph.build_kg_context(query, hops=2, limit=kg_limit)
    return {
        "query": query,
        "kb_text": kb_text,
        "hits": hits,
        "kg_text": kg_text,
        "kg_triples": triples,
    }


def get_kb_library() -> list[dict]:
    return db.query("SELECT id, title, category, source FROM kb_documents ORDER BY id")


# ------------------------------------------------------------ 上下文装配


def collect_context(
    product_id: int, extra_keywords: str = "", with_kb: bool = True
) -> dict:
    """一次性装配 Agent 推理所需的全部上下文。"""
    product = get_product(product_id)
    ctx: dict[str, Any] = {
        "product": product,
        "skus": get_skus(product_id),
        "competitors": get_competitors(product_id),
        "metrics": list(reversed(get_metrics(product_id, limit=12))),
        "diagnosis": (latest_diagnosis(product_id) or {}).get("data_json") or {},
        "campaign": latest_campaign(product_id) or {},
        "creatives": get_creatives(product_id),
        "assets": get_assets(product_id),
    }
    if with_kb:
        bundle = retrieve_full(product, extra_keywords)
        ctx["kb_query"] = bundle["query"]
        ctx["kb_context"] = bundle["kb_text"]
        ctx["kb_hits"] = bundle["hits"]
        ctx["kg_context"] = bundle["kg_text"]
        ctx["kg_triples"] = bundle["kg_triples"]
    return ctx
