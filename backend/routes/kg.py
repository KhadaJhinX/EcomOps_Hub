"""知识图谱接口：统计、检索、实体/关系浏览、重建。"""

from __future__ import annotations

from .. import db
from ..rag import graph
from ..webframework import HTTPError, ok


def register(app) -> None:
    @app.route("GET", "/api/kg/stats")
    def kg_stats(req):
        s = graph.stats()
        return ok(
            {
                **s,
                "extractors": graph.extractors(),
                "relations_taxonomy": [
                    {"key": k, "label": v} for k, v in graph.RELATIONS.items()
                ],
                "entity_taxonomy": [
                    {"key": k, "label": v} for k, v in graph.ENTITY_TYPES.items()
                ],
            }
        )

    @app.route("POST", "/api/kg/search")
    def kg_search(req):
        """图谱检索：实体对齐 → 图查询 → 关系转文本。

        返回对齐到的种子实体与三元组，便于前端展示「为什么检索到这些关系」。
        """
        body = req.json({})
        query = (body.get("query") or "").strip()
        if not query:
            raise HTTPError(400, "检索词不能为空", "invalid_field")
        hops = int(body.get("hops") or 2)
        if hops not in (1, 2, 3):
            raise HTTPError(400, "hops 仅支持 1 / 2 / 3", "invalid_field")
        limit = min(int(body.get("limit") or 12), 50)
        triples, seeds = graph.query_triples(query, hops=hops, limit=limit)
        context, _ = graph.build_kg_context(query, hops=hops, limit=limit)
        return ok(
            {
                "query": query,
                "seeds": seeds,
                "triples": triples,
                "count": len(triples),
                "context": context,
            }
        )

    @app.route("POST", "/api/kg/context")
    def kg_context(req):
        """预览将注入 Prompt 的图谱上下文文本（可解释性调试用）。"""
        body = req.json({})
        query = (body.get("query") or "").strip()
        if not query:
            raise HTTPError(400, "检索词不能为空", "invalid_field")
        text, triples = graph.build_kg_context(
            query,
            hops=int(body.get("hops") or 2),
            limit=min(int(body.get("limit") or 12), 50),
        )
        return ok({"query": query, "context": text, "triples": triples})

    @app.route("GET", "/api/kg/entities")
    def kg_entities(req):
        kw = req.q("q", "").strip()
        etype = req.q("etype", "").strip()
        sql = (
            "SELECT e.scope, e.name, e.etype, e.description, d.title AS source,"
            " (SELECT COUNT(*) FROM kg_relations r"
            "   WHERE r.scope=e.scope AND (r.head=e.name OR r.tail=e.name)) AS degree"
            " FROM kg_entities e LEFT JOIN kb_documents d ON d.id = e.doc_id WHERE 1=1"
        )
        params: list = []
        if kw:
            sql += " AND e.name LIKE ?"
            params.append(f"%{kw}%")
        if etype:
            sql += " AND e.etype=?"
            params.append(etype)
        sql += " ORDER BY degree DESC, e.name LIMIT ?"
        params.append(min(int(req.q("limit", "100") or 100), 500))
        rows = db.query(sql, params)
        for r in rows:
            r["etype_label"] = graph.ENTITY_TYPES.get(r["etype"], r["etype"])
        return ok(rows)

    @app.route("GET", "/api/kg/triples")
    def kg_triples(req):
        kw = req.q("q", "").strip()
        scope = req.q("scope", "").strip()
        relation = req.q("relation", "").strip()
        sql = (
            "SELECT r.id, r.scope, r.head, r.relation, r.tail, r.evidence,"
            " d.title AS source, r.chunk_id"
            " FROM kg_relations r LEFT JOIN kb_documents d ON d.id = r.doc_id WHERE 1=1"
        )
        params: list = []
        if kw:
            sql += " AND (r.head LIKE ? OR r.tail LIKE ?)"
            params += [f"%{kw}%", f"%{kw}%"]
        if scope:
            sql += " AND r.scope=?"
            params.append(scope)
        if relation:
            if relation not in graph.RELATIONS:
                raise HTTPError(
                    400,
                    f"关系类型不合法，可选：{', '.join(graph.RELATIONS)}",
                    "invalid_field",
                )
            sql += " AND r.relation=?"
            params.append(relation)
        sql += " ORDER BY r.scope, r.id LIMIT ?"
        params.append(min(int(req.q("limit", "200") or 200), 1000))
        rows = db.query(sql, params)
        for r in rows:
            r["relation_label"] = graph.RELATIONS.get(r["relation"], r["relation"])
        return ok(rows)

    @app.route("GET", "/api/kg/triples/{tid}/evidence")
    def kg_evidence(req):
        """反查支撑该关系的原始切片 —— 图谱只做提纯，答案仍要有原文作证据。"""
        tid = int(req.params["tid"])
        row = db.query_one("SELECT * FROM kg_relations WHERE id=?", (tid,))
        if not row:
            raise HTTPError(404, "关系不存在", "not_found")
        chunk = (
            db.query_one(
                "SELECT id, text, seq FROM kb_chunks WHERE id=?", (row["chunk_id"],)
            )
            or {}
        )
        doc = (
            db.query_one(
                "SELECT id, title, category, source FROM kb_documents WHERE id=?",
                (row["doc_id"],),
            )
            or {}
        )
        row["relation_label"] = graph.RELATIONS.get(row["relation"], row["relation"])
        return ok({"relation": row, "chunk": chunk, "document": doc})

    @app.route("POST", "/api/kg/rebuild")
    def kg_rebuild(req):
        req.require_role("admin", "supervisor")
        body = req.json({})
        use_llm = bool(body.get("use_llm"))
        if use_llm:
            from ..agent.llm import LLMClient

            if not LLMClient().online:
                raise HTTPError(
                    400,
                    "use_llm 需要先在「系统与服务配置」里配置可用的大模型服务",
                    "invalid_state",
                )
        result = graph.rebuild(use_llm=use_llm)
        db.audit(req.actor, req.role, "rebuild_kg", "kg", "-", result)
        return ok(
            result,
            msg=f"知识图谱重建完成：{result['entities']} 个实体 / {result['relations']} 条关系"
            f"（抽取器 {result['extractor']}）",
        )
