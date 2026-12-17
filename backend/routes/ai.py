"""Agent 能力接口：诊断、创意、投放、复盘，以及 RAG 知识库管理。"""

from __future__ import annotations

from .. import db
from ..agent import tooling
from ..agent.orchestrator import AgentRuntime
from ..agent.tools import collect_context
from ..queue import task_queue
from ..rag import embedder, graph, reindex_all, retriever, store, vectorstore
from ..services import media_service
from ..webframework import HTTPError, Response, ok

_runtime: AgentRuntime | None = None


def _rt() -> AgentRuntime:
    """惰性获取 Agent 运行时（确保数据库已完成初始化）。"""
    global _runtime
    if _runtime is None:
        _runtime = AgentRuntime()
    return _runtime


def register(app) -> None:
    """按子域分组注册路由。

    拆分动机：单个 register() 闭包一度长到 400+ 行，路由、校验、领域逻辑糊在一处，
    既难以按域阅读，也无法单独定位某条路由的注册顺序。这里只做「分组 + 顺序调度」，
    各分组仍是普通函数，行为与拆分前完全一致。
    """
    _register_diagnosis(app)
    _register_creatives(app)
    _register_material_tasks(app)
    _register_campaigns(app)
    _register_reviews(app)
    _register_kb(app)
    _register_agent_tools(app)
    _register_agent_context(app)


def _register_diagnosis(app) -> None:
    # ============================================================ 智能诊断
    @app.route("POST", "/api/products/{pid}/diagnosis")
    def gen_diagnosis(req):
        pid = int(req.params["pid"])
        body = req.json({})
        doc = _rt().run_diagnosis(
            pid, req.actor, req.role, extra_keywords=body.get("keywords", "")
        )
        return ok(doc, msg="结构化商品诊断已生成")

    @app.route("GET", "/api/products/{pid}/diagnoses")
    def list_diagnoses(req):
        pid = int(req.params["pid"])
        rows = db.query(
            "SELECT * FROM diagnoses WHERE product_id=? ORDER BY version DESC", (pid,)
        )
        for r in rows:
            r["data_json"] = db.jload(r.get("data_json"), {})
            r["rag_refs"] = db.jload(r.get("rag_refs"), [])
            # trace_json 也必须反序列化：前端诊断看板直接 trace.map(...)，
            # 漏掉这一行会让「已有诊断的单品」工作台整页崩在渲染阶段。
            r["trace_json"] = db.jload(r.get("trace_json"), [])
        return ok(rows)

    @app.route("GET", "/api/diagnoses/{did}")
    def get_diagnosis(req):
        did = int(req.params["did"])
        r = db.query_one("SELECT * FROM diagnoses WHERE id=?", (did,))
        if not r:
            raise HTTPError(404, "诊断记录不存在", "not_found")
        r["data_json"] = db.jload(r.get("data_json"), {})
        r["rag_refs"] = db.jload(r.get("rag_refs"), [])
        r["trace_json"] = db.jload(r.get("trace_json"), [])
        return ok(r)

    @app.route("PUT", "/api/diagnoses/{did}/content")
    def edit_diagnosis(req):
        did = int(req.params["did"])
        r = db.query_one("SELECT * FROM diagnoses WHERE id=?", (did,))
        if not r:
            raise HTTPError(404, "诊断记录不存在", "not_found")
        body = req.json({})
        content = body.get("data_json") or {}
        if not isinstance(content, dict) or not content:
            raise HTTPError(400, "data_json 不能为空", "invalid_field")
        before = db.jload(r.get("data_json"), {})
        db.execute(
            "UPDATE diagnoses SET data_json=?, ai_edited=1, updated_at=? WHERE id=?",
            (db.jdump(content), db.now(), did),
        )
        changed = [
            k for k in content if db.jdump(content.get(k)) != db.jdump(before.get(k))
        ]
        db.audit(
            req.actor,
            req.role,
            "edit_diagnosis",
            "diagnosis",
            did,
            {"changed_fields": changed[:20], "note": body.get("note", "")},
        )
        return ok(
            {"id": did, "changed": changed}, msg="诊断内容已保存（已记录人工修改）"
        )

    @app.route("POST", "/api/diagnoses/{did}/adopt")
    def adopt_diagnosis(req):
        did = int(req.params["did"])
        r = db.query_one("SELECT * FROM diagnoses WHERE id=?", (did,))
        if not r:
            raise HTTPError(404, "诊断记录不存在", "not_found")
        db.execute(
            "UPDATE diagnoses SET status='adopted', updated_at=? WHERE id=?",
            (db.now(), did),
        )
        db.execute(
            "UPDATE diagnoses SET status='archived' WHERE product_id=? AND id<>? AND status='adopted'",
            (r["product_id"], did),
        )
        db.audit(req.actor, req.role, "adopt_diagnosis", "diagnosis", did, {})
        return ok({"id": did}, msg="该诊断已采纳为当前有效版本")


def _register_creatives(app) -> None:
    # ============================================================ 创意方案
    @app.route("POST", "/api/products/{pid}/creatives/generate")
    def gen_creatives(req):
        pid = int(req.params["pid"])
        body = req.json({})
        result = _rt().run_creatives(pid, body.get("diagnosis_id"), req.actor, req.role)
        return ok(
            result,
            msg=f"已生成第 {result['round_no']} 轮创意方案，共 {len(result['created'])} 条",
        )

    @app.route("GET", "/api/products/{pid}/creatives")
    def list_creatives(req):
        pid = int(req.params["pid"])
        kind = req.q("kind")
        sql = "SELECT * FROM creatives WHERE product_id=?"
        params: list = [pid]
        if kind:
            sql += " AND kind=?"
            params.append(kind)
        sql += " ORDER BY kind, round_no, id"
        rows = db.query(sql, params)
        for r in rows:
            r["content_json"] = db.jload(r.get("content_json"), {})
            r["task_count"] = db.query_one(
                "SELECT COUNT(*) AS c FROM gen_tasks WHERE creative_id=?", (r["id"],)
            )["c"]
            r["asset_count"] = db.query_one(
                "SELECT COUNT(*) AS c FROM assets WHERE task_id IN (SELECT id FROM gen_tasks WHERE creative_id=?)",
                (r["id"],),
            )["c"]
        return ok(rows)

    @app.route("PUT", "/api/creatives/{cid}")
    def edit_creative(req):
        cid = int(req.params["cid"])
        r = db.query_one("SELECT * FROM creatives WHERE id=?", (cid,))
        if not r:
            raise HTTPError(404, "创意方案不存在", "not_found")
        body = req.json({})
        content = body.get("content_json")
        sets, params = [], []
        if content is not None:
            if not isinstance(content, dict) or not content:
                raise HTTPError(400, "content_json 不能为空对象", "invalid_field")
            sets.append("content_json=?")
            params.append(db.jdump(content))
            sets.append("ai_edited=1")
        if "title" in body:
            sets.append("title=?")
            params.append(body["title"])
        if not sets:
            raise HTTPError(400, "没有可更新的字段", "invalid_field")
        sets.append("edited_by=?")
        params.append(req.actor)
        sets.append("updated_at=?")
        params.append(db.now())
        params.append(cid)
        db.execute(f"UPDATE creatives SET {', '.join(sets)} WHERE id=?", params)
        db.audit(
            req.actor,
            req.role,
            "edit_creative",
            "creative",
            cid,
            {"note": body.get("note", "")},
        )
        return ok({"id": cid}, msg="创意内容已保存")

    @app.route("POST", "/api/creatives/{cid}/status")
    def set_creative_status(req):
        cid = int(req.params["cid"])
        r = db.query_one("SELECT * FROM creatives WHERE id=?", (cid,))
        if not r:
            raise HTTPError(404, "创意方案不存在", "not_found")
        status = (req.json({}).get("status") or "").strip()
        if status not in ("draft", "adopted", "archived"):
            raise HTTPError(
                400, "状态不合法，可选：draft / adopted / archived", "invalid_field"
            )
        if status == "adopted":
            same = "main_image" if r["kind"] == "main_image" else "video_script"
            db.execute(
                "UPDATE creatives SET status='archived', updated_at=? WHERE product_id=? AND kind=? AND id<>? AND status='adopted'",
                (db.now(), r["product_id"], same, cid),
            )
        db.execute(
            "UPDATE creatives SET status=?, edited_by=?, updated_at=? WHERE id=?",
            (status, req.actor, db.now(), cid),
        )
        label = {"draft": "置为草稿", "adopted": "已采纳", "archived": "已归档"}[status]
        db.audit(
            req.actor,
            req.role,
            "set_creative_status",
            "creative",
            cid,
            {"status": status},
        )
        return ok({"id": cid, "status": status}, msg=f"方案已{label}")


def _register_material_tasks(app) -> None:
    # ============================================================ 异步素材任务
    @app.route("POST", "/api/creatives/{cid}/generate-task")
    def enqueue_creative_task(req):
        cid = int(req.params["cid"])
        r = db.query_one("SELECT * FROM creatives WHERE id=?", (cid,))
        if not r:
            raise HTTPError(404, "创意方案不存在", "not_found")
        body = req.json({})
        task_type = body.get("task_type") or (
            "image" if r["kind"] == "main_image" else "video"
        )
        if task_type not in ("image", "video"):
            raise HTTPError(400, "task_type 仅支持 image / video", "invalid_field")
        product = db.query_one("SELECT * FROM products WHERE id=?", (r["product_id"],))
        product["selling_points"] = db.jload(product.get("selling_points"), [])
        r["content_json"] = db.jload(r.get("content_json"), {})
        prompt = media_service.build_prompt(product, r, body.get("extra", ""))
        tid = task_queue.enqueue(
            product_id=r["product_id"],
            creative_id=cid,
            task_type=task_type,
            title=f"{'主图' if task_type == 'image' else '视频'} · {r['title']}",
            prompt=prompt,
            params={
                "index": r["content_json"].get("index", 0),
                **body.get("params", {}),
            },
            actor=req.actor,
            timeout_sec=body.get("timeout_sec"),
            max_retry=body.get("max_retry"),
        )
        return ok({"task_id": tid}, msg="素材生成任务已入队")

    @app.route("POST", "/api/products/{pid}/generate-tasks/batch")
    def enqueue_batch(req):
        pid = int(req.params["pid"])
        body = req.json({})
        creative_ids = body.get("creative_ids") or []
        if not creative_ids:
            rows = db.query(
                "SELECT id FROM creatives WHERE product_id=? AND status IN ('adopted','draft') LIMIT 6",
                (pid,),
            )
            creative_ids = [r["id"] for r in rows]
        if not creative_ids:
            raise HTTPError(
                400, "没有可用于生成任务的创意方案，请先生成创意方案", "invalid_field"
            )
        product = db.query_one("SELECT * FROM products WHERE id=?", (pid,))
        product["selling_points"] = db.jload(product.get("selling_points"), [])
        extra_params = body.get("params") or {}
        tids = []
        for cid in creative_ids[:12]:
            r = db.query_one("SELECT * FROM creatives WHERE id=?", (cid,))
            if not r:
                continue
            r["content_json"] = db.jload(r.get("content_json"), {})
            ttype = "image" if r["kind"] == "main_image" else "video"
            prompt = media_service.build_prompt(product, r)
            tids.append(
                task_queue.enqueue(
                    product_id=pid,
                    creative_id=cid,
                    task_type=ttype,
                    title=f"{'主图' if ttype == 'image' else '视频'} · {r['title']}",
                    prompt=prompt,
                    params={"index": r["content_json"].get("index", 0), **extra_params},
                    actor=req.actor,
                )
            )
        db.audit(
            req.actor,
            req.role,
            "batch_enqueue_tasks",
            "product",
            pid,
            {"task_ids": tids},
        )
        return ok({"task_ids": tids}, msg=f"已批量入队 {len(tids)} 个素材生成任务")


def _register_campaigns(app) -> None:
    # ============================================================ 投放实验
    @app.route("POST", "/api/products/{pid}/campaign")
    def gen_campaign(req):
        pid = int(req.params["pid"])
        result = _rt().run_campaign(pid, req.actor, req.role)
        return ok(result, msg="投放实验建议已生成，等待人工审批")

    @app.route("GET", "/api/products/{pid}/campaigns")
    def list_campaigns(req):
        pid = int(req.params["pid"])
        rows = db.query(
            "SELECT * FROM campaigns WHERE product_id=? ORDER BY id DESC", (pid,)
        )
        for r in rows:
            for k in (
                "audience_json",
                "bid_json",
                "budget_json",
                "ab_test_json",
                "expected_json",
                "creative_ids",
            ):
                r[k] = db.jload(r.get(k), {} if k != "creative_ids" else [])
        return ok(rows)

    @app.route("GET", "/api/campaigns/{cid}")
    def get_campaign(req):
        cid = int(req.params["cid"])
        r = db.query_one("SELECT * FROM campaigns WHERE id=?", (cid,))
        if not r:
            raise HTTPError(404, "投放方案不存在", "not_found")
        for k in (
            "audience_json",
            "bid_json",
            "budget_json",
            "ab_test_json",
            "expected_json",
            "creative_ids",
        ):
            r[k] = db.jload(r.get(k), {} if k != "creative_ids" else [])
        return ok(r)

    @app.route("POST", "/api/campaigns/{cid}/review")
    def review_campaign(req):
        """人工确认/驳回。高风险方案必须由主管或管理员审批。"""
        cid = int(req.params["cid"])
        r = db.query_one("SELECT * FROM campaigns WHERE id=?", (cid,))
        if not r:
            raise HTTPError(404, "投放方案不存在", "not_found")
        body = req.json({})
        action = (body.get("action") or "").strip()
        if action not in ("approve", "reject"):
            raise HTTPError(400, "action 仅支持 approve / reject", "invalid_field")
        note = (body.get("note") or "").strip()
        if action == "reject" and not note:
            raise HTTPError(400, "驳回时必须填写驳回原因", "invalid_field")
        if r.get("risk_level") == "high":
            req.require_role("supervisor", "admin")
        else:
            req.require_role("operator", "supervisor", "admin")
        new_status = "approved" if action == "approve" else "rejected"
        db.execute(
            "UPDATE campaigns SET status=?, reviewed_by=?, reviewed_at=?, review_note=?, updated_at=? WHERE id=?",
            (new_status, req.actor, db.now(), note, db.now(), cid),
        )
        db.audit(
            req.actor,
            req.role,
            f"{action}_campaign",
            "campaign",
            cid,
            {"risk_level": r.get("risk_level"), "note": note},
        )
        msg = (
            "投放方案已确认采纳（系统不会自动创建广告计划或扣费）"
            if action == "approve"
            else "投放方案已驳回，等待调整"
        )
        return ok(db.query_one("SELECT * FROM campaigns WHERE id=?", (cid,)), msg=msg)

    @app.route("POST", "/api/campaigns/{cid}/mark-executed")
    def mark_executed(req):
        cid = int(req.params["cid"])
        r = db.query_one("SELECT * FROM campaigns WHERE id=?", (cid,))
        if not r:
            raise HTTPError(404, "投放方案不存在", "not_found")
        if r["status"] != "approved":
            raise HTTPError(
                400, "只有已确认采纳的方案才能标记为已执行", "invalid_state"
            )
        note = (req.json({}).get("note") or "").strip()
        db.execute(
            "UPDATE campaigns SET status='executed', review_note=?, updated_at=? WHERE id=?",
            (note or r.get("review_note", ""), db.now(), cid),
        )
        db.audit(
            req.actor,
            req.role,
            "mark_campaign_executed",
            "campaign",
            cid,
            {
                "note": note,
                "external_call": False,
                "note_compliance": "仅记录状态，未调用外部广告接口",
            },
        )
        return ok(
            {"id": cid, "status": "executed"},
            msg="已标记为执行中（仅记录状态，未调用外部广告接口）",
        )


def _register_reviews(app) -> None:
    # ============================================================ 经营复盘
    @app.route("POST", "/api/products/{pid}/review")
    def gen_review(req):
        pid = int(req.params["pid"])
        body = req.json({})
        row = _rt().run_review(
            pid, body.get("campaign_id"), body.get("metrics_id"), req.actor, req.role
        )
        return ok(row, msg="经营复盘报告已生成")

    @app.route("GET", "/api/products/{pid}/reviews")
    def list_reviews(req):
        pid = int(req.params["pid"])
        rows = db.query(
            "SELECT id, product_id, metrics_id, title, status, carried_to_diagnosis_id, created_at"
            " FROM reviews WHERE product_id=? ORDER BY id DESC",
            (pid,),
        )
        return ok(rows)

    @app.route("GET", "/api/reviews/{rid}")
    def get_review(req):
        rid = int(req.params["rid"])
        r = db.query_one("SELECT * FROM reviews WHERE id=?", (rid,))
        if not r:
            raise HTTPError(404, "复盘报告不存在", "not_found")
        r["data_json"] = db.jload(r.get("data_json"), {})
        return ok(r)

    @app.route("GET", "/api/reviews/{rid}/markdown")
    def download_review(req):
        rid = int(req.params["rid"])
        r = db.query_one("SELECT * FROM reviews WHERE id=?", (rid,))
        if not r:
            raise HTTPError(404, "复盘报告不存在", "not_found")
        filename = f"review-{rid}.md"
        return Response(
            r.get("markdown") or "",
            content_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.route("POST", "/api/reviews/{rid}/carry-forward")
    def carry_forward(req):
        """复盘结论一键转入下一轮商品诊断（闭环回流）。"""
        rid = int(req.params["rid"])
        doc = _rt().carry_review_to_diagnosis(rid, req.actor, req.role)
        return ok(doc, msg="复盘结论已回写为下一轮商品诊断输入")


def _register_kb(app) -> None:
    # ============================================================ RAG 知识库
    @app.route("GET", "/api/kb/stats")
    def kb_stats(req):
        cfg = db.get_setting("rag")
        emb = embedder.Embedder(cfg)
        return ok(
            {
                **store.kb_stats(),
                "retriever": {
                    "embedder": emb.name,
                    "strategy": "hybrid: BM25 稀疏召回 + 向量稠密召回 加权融合",
                    "top_k": cfg.get("top_k"),
                    "hybrid_alpha": cfg.get("hybrid_alpha"),
                    "chunk_size": cfg.get("chunk_size"),
                    "chunk_overlap": cfg.get("chunk_overlap"),
                    # 稠密通道的索引类型与规模，便于确认当前是否跑在近似索引上
                    "vector_store": retriever.store_stats(cfg),
                    "available_stores": vectorstore.stores(),
                },
            }
        )

    @app.route("GET", "/api/kb/documents")
    def kb_docs(req):
        rows = db.query(
            "SELECT d.id, d.title, d.category, d.source, LENGTH(d.content) AS content_len,"
            " (SELECT COUNT(*) FROM kb_chunks c WHERE c.doc_id=d.id) AS chunk_count"
            " FROM kb_documents d ORDER BY d.id"
        )
        return ok(rows)

    @app.route("POST", "/api/kb/search")
    def kb_search(req):
        body = req.json({})
        query = (body.get("query") or "").strip()
        if not query:
            raise HTTPError(400, "检索词不能为空", "invalid_field")
        hits = retriever.retrieve(
            query,
            top_k=int(body.get("top_k") or 6),
            category=body.get("category") or None,
        )
        return ok({"query": query, "hits": hits, "count": len(hits)})

    @app.route("POST", "/api/kb/reindex")
    def kb_reindex(req):
        req.require_role("admin", "supervisor")
        result = reindex_all(force=True)
        # 重建切片会重排 chunk id，图谱里存的 chunk_id 会指向错误原文，
        # 必须级联重建，否则「关系 → 原文」的反查追溯链会断。
        graph_result = graph.rebuild()
        db.audit(req.actor, req.role, "reindex_kb", "kb", "-", result)
        return ok(
            {**result, "graph": graph_result},
            msg=f"知识库重建完成：{result['documents']} 篇文档 / {result['chunks']} 个片段；"
            f"图谱同步重建：{graph_result['entities']} 个实体 / {graph_result['relations']} 条关系",
        )


def _register_agent_tools(app) -> None:
    # ============================================================ Agent 工具注册表
    @app.route("GET", "/api/agent/tools")
    def agent_tools(req):
        """Agent 能力清单：展示编排层可调用哪些工具，以及当前角色是否有权调用。

        同时是给大模型做 function calling 的 schema 来源 —— 有了统一注册表，
        不必再把工具说明硬编码进 Prompt。
        """
        return ok(
            {
                "role": req.role,
                "count": len(tooling.specs()),
                "items": tooling.catalog(role=req.role),
            }
        )

    @app.route("POST", "/api/agent/tools/{name}")
    def agent_tool_call(req):
        """工具调试台：在权限沙箱内手动调用一个 Agent 工具。

        三重闸门，缺一不可：
        1. 角色必须在该工具声明的 roles 内；
        2. **只允许无副作用的工具**（Side-effect 工具仅内部编排可调，
           不能变成对外写接口）；
        3. 全程写审计日志，包括被拒绝的调用。
        """
        name = req.params["name"]
        spec = tooling.specs().get(name)
        if not spec:
            raise HTTPError(404, f"未注册的工具：{name}", "not_found")
        if spec["side_effect"]:
            raise HTTPError(
                403,
                f"工具 {name} 具有副作用，不允许通过调试接口调用",
                "side_effect_denied",
            )
        body = req.json({}) or {}
        args = body.get("args") if isinstance(body.get("args"), dict) else {}
        result = tooling.invoke(
            name,
            req.actor,
            req.role,
            strict=False,
            target_id=args.get("product_id", "-"),
            **args,
        )
        return ok(
            result,
            msg=f"工具 {name} 调用{'成功' if result['ok'] else '失败'}（{result['ms']}ms）",
        )


def _register_agent_context(app) -> None:
    # ============================================================ Agent 上下文预览
    @app.route("GET", "/api/products/{pid}/agent-context")
    def agent_context(req):
        """展示 Agent 推理时会看到的完整上下文，用于可解释性与调试。"""
        pid = int(req.params["pid"])
        ctx = collect_context(pid)
        return ok(
            {
                "product": ctx["product"],
                "counts": {
                    "skus": len(ctx["skus"]),
                    "competitors": len(ctx["competitors"]),
                    "metrics": len(ctx["metrics"]),
                    "creatives": len(ctx.get("creatives") or []),
                    "assets": len(ctx.get("assets") or []),
                },
                "kb_hits": ctx.get("kb_hits") or [],
                "kb_context_preview": (ctx.get("kb_context") or "")[:1200],
                "has_diagnosis": bool(ctx.get("diagnosis")),
            }
        )
