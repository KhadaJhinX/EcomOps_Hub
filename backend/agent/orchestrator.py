"""Agent 编排运行时。

承担"业务请求 → 上下文装配 → 工具调用 → 结构化生成 → 校验 → 落库"的完整编排，
并记录可审计的执行轨迹（trace）。

执行轨迹让 AI 的每一步都可解释：用了哪些数据、检索到哪些知识、走的是在线模型还是离线引擎。
"""

from __future__ import annotations

import json
import time

from .. import db
from ..utils.media import compliance_check
from . import offline_engine, tools
from .llm import LLMClient

# 各场景必备字段，缺失则用离线引擎补齐（保证在线模型输出不稳定时业务不中断）
REQUIRED_FIELDS = {
    "diagnosis": [
        "summary",
        "target_audience",
        "price_analysis",
        "selling_point_matrix",
        "conversion_blockers",
    ],
    "main_image": ["image_plans"],
    "video_script": ["scripts"],
    "campaign": ["audience", "bid", "budget", "ab_test", "expected"],
    "review": ["comparisons", "attribution", "actions", "conclusion", "markdown"],
}


def _normalize_scripts(data: dict, trace: Trace) -> None:
    """确保每套脚本具备需求要求的四要素：3 秒黄金钩子 / 画面描述 / 口播台词 / 促单转化话术。

    在线大模型可能漏掉 `cta` 或把促单话术混在口播里，这里统一补齐为独立字段，
    保证前端与报告消费的字段结构一致。
    """
    patched: list[str] = []
    for sc in data.get("scripts") or []:
        if not isinstance(sc, dict):
            continue
        shots = [s for s in (sc.get("shots") or []) if isinstance(s, dict)]
        if not sc.get("hook"):
            first = next(
                (s for s in shots if s.get("duration", "").startswith("3")), None
            )
            if first:
                sc["hook"] = first.get("voiceover") or ""
                patched.append(f"{sc.get('title') or '脚本'}·hook")
        if not sc.get("cta"):
            ctas = [
                s.get("voiceover")
                for s in shots
                if s.get("purpose") == "促单" and s.get("voiceover")
            ]
            if ctas:
                sc["cta"] = " ".join(ctas)
                patched.append(f"{sc.get('title') or '脚本'}·cta")
    if patched:
        trace.add(
            "脚本规范化",
            f"补齐 {len(patched)} 处缺失要素",
            "、".join(patched[:4]),
            level="warn",
        )


class Trace:
    def __init__(self):
        self.steps: list[dict] = []
        self._t0 = time.time()

    def add(self, step: str, action: str, detail: str = "", **extra) -> None:
        self.steps.append(
            {
                "seq": len(self.steps) + 1,
                "step": step,
                "action": action,
                "detail": detail,
                "elapsed_ms": int((time.time() - self._t0) * 1000),
                "ts": time.strftime("%H:%M:%S"),
                **extra,
            }
        )


class AgentRuntime:
    def __init__(self):
        self.llm = LLMClient()

    # ---------------------------------------------------------- 通用执行
    def _run(self, scene: str, ctx: dict, trace: Trace) -> dict:
        t0 = time.time()
        data, engine = self.llm.generate(scene, ctx)
        data["_scene"] = scene
        trace.add(
            "结构化生成",
            f"引擎 {engine}",
            f"场景 {scene}，耗时 {int((time.time() - t0) * 1000)}ms",
            engine=engine,
        )

        missing = [k for k in REQUIRED_FIELDS.get(scene, []) if not data.get(k)]
        if missing:
            trace.add(
                "Schema 校验",
                "字段缺失，启用离线引擎补齐",
                f"缺失字段：{', '.join(missing)}",
                level="warn",
            )
            backup = offline_engine.synthesize(scene, ctx)
            for k in missing:
                data[k] = backup.get(k)
            engine = f"{engine} + offline-patch"

        if scene == "video_script":
            _normalize_scripts(data, trace)

        data["_engine"] = engine
        return data

    def _retrieve(
        self,
        product: dict,
        extra: str,
        trace: Trace,
        top_k: int = 5,
        kg_limit: int = 10,
    ) -> dict:
        """双通路检索：切片召回 + 图谱提纯，并各自写入执行轨迹。

        切片负责「完整证据」，图谱负责「明确逻辑」。图谱命中为空不是错误
        （问句里可能没有库内实体），但它会显著影响答案精度，因此以 warn 留痕，
        便于在验收报告里区分「检索不到」与「根本没建图」。
        """
        bundle = tools.retrieve_full(product, extra, top_k=top_k, kg_limit=kg_limit)
        hits = bundle["hits"]
        trace.add(
            "RAG 检索",
            f"混合检索命中 {len(hits)} 个知识片段",
            "；".join(
                f"[K{i + 1}]《{h['title']}》{h['score']:.3f}"
                for i, h in enumerate(hits[:3])
            ),
        )
        triples = bundle["kg_triples"]
        if triples:
            trace.add(
                "图谱提纯",
                f"命中 {len(triples)} 条明确逻辑关系",
                "；".join(
                    f"{t['head']}--{t['relation']}-->{t['tail']}" for t in triples[:3]
                ),
            )
        else:
            trace.add(
                "图谱提纯",
                "未对齐到库内实体，仅使用切片上下文",
                "图谱通路空转",
                level="warn",
            )
        return bundle

    def _compliance(self, data: dict, trace: Trace) -> list[dict]:
        """合规自检。

        只扫描**对外投放的文案**（主图文案、口播台词、钩子、方案命名等），
        不扫描内部策略说明与竞品分析数据 —— 竞品品牌名出现在分析结论里是
        正当的竞对研究，不是违规的对外宣传。
        """
        scene = str(data.pop("_scene", ""))
        texts: list[str] = []

        def pick(node, keys):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k in keys:
                        texts.append(
                            v
                            if isinstance(v, str)
                            else json.dumps(v, ensure_ascii=False)
                        )
                    elif isinstance(v, (dict, list)):
                        pick(v, keys)
            elif isinstance(node, list):
                for v in node:
                    pick(v, keys)

        COPY_KEYS = {
            "headline",
            "sub_copy",
            "badges",
            "voiceover",
            "hook",
            "cta",
            "title",
            "conclusion",
            "action",
            "expected",
            "objective",
            "strategy_note",
        }
        if scene == "diagnosis":
            texts.append(str(data.get("summary") or ""))
        else:
            pick(data, COPY_KEYS)

        issues = compliance_check(*texts)
        if issues:
            trace.add(
                "合规自检",
                f"命中 {len(issues)} 条风险项",
                "；".join(f"{i['rule']}:{i['hit']}" for i in issues[:4]),
                level="warn",
            )
        else:
            trace.add(
                "合规自检", "通过", "对外文案未命中绝对化用语 / 承诺性表述 / 指名竞品"
            )
        return issues

    # ---------------------------------------------------------- 场景：商品诊断
    def run_diagnosis(
        self,
        product_id: int,
        actor: str = "运营人员",
        role: str = "operator",
        extra_keywords: str = "",
    ) -> dict:
        trace = Trace()
        product = tools.get_product(product_id)
        trace.add(
            "上下文装配",
            "读取商品主数据",
            f"{product.get('title')}｜{product.get('platform')}·{product.get('shop_name')}",
        )

        skus = tools.get_skus(product_id)
        competitors = tools.get_competitors(product_id)
        metrics = tools.get_metrics(product_id)
        trace.add(
            "工具调用",
            "get_skus / get_competitors / get_metrics",
            f"SKU {len(skus)} 个，竞品 {len(competitors)} 条，经营数据 {len(metrics)} 期",
        )

        query_extra = extra_keywords or (
            "竞品低价冲击 防守"
            if product.get("lifecycle") == "defense"
            else "冷启动测款"
        )
        bundle = self._retrieve(
            product,
            query_extra,
            trace,
            top_k=int(db.get_setting("rag").get("top_k", 5)),
        )
        kb_text, hits, kg_text, kg_triples = (
            bundle["kb_text"],
            bundle["hits"],
            bundle["kg_text"],
            bundle["kg_triples"],
        )

        ctx = {
            "product": product,
            "skus": skus,
            "competitors": competitors,
            "metrics": list(reversed(metrics)),
            "kb_context": kb_text,
            "kb_hits": hits,
            "kg_context": kg_text,
            "kg_triples": kg_triples,
        }
        data = self._run("diagnosis", ctx, trace)
        issues = self._compliance(data, trace)
        data["compliance_issues"] = issues

        prev = db.query_one(
            "SELECT IFNULL(MAX(version),0) AS v FROM diagnoses WHERE product_id=?",
            (product_id,),
        )
        version = int(prev["v"]) + 1 if prev else 1
        did = db.execute(
            "INSERT INTO diagnoses(product_id, version, status, engine, data_json, rag_refs, trace_json,"
            " created_by, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                product_id,
                version,
                "succeeded",
                data.get("_engine", ""),
                db.jdump(data),
                db.jdump(
                    [
                        {
                            "chunk_id": h["chunk_id"],
                            "title": h["title"],
                            "category": h["category"],
                            "score": h["score"],
                            "excerpt": h["text"][:120],
                        }
                        for h in hits
                    ]
                ),
                db.jdump(trace.steps),
                actor,
                db.now(),
                db.now(),
            ),
        )
        trace.add("落库", "诊断结果写入", f"诊断 ID {did}，版本 v{version}")
        db.execute(
            "UPDATE diagnoses SET trace_json=? WHERE id=?", (db.jdump(trace.steps), did)
        )
        db.audit(
            actor,
            role,
            "generate_diagnosis",
            "product",
            product_id,
            {"diagnosis_id": did, "version": version, "engine": data.get("_engine")},
        )
        return tools.latest_diagnosis(product_id) or {}

    # ---------------------------------------------------------- 场景：创意方案
    def run_creatives(
        self,
        product_id: int,
        diagnosis_id: int | None = None,
        actor: str = "运营人员",
        role: str = "operator",
    ) -> dict:
        trace = Trace()
        product = tools.get_product(product_id)
        diag = None
        if diagnosis_id:
            row = db.query_one("SELECT * FROM diagnoses WHERE id=?", (diagnosis_id,))
            diag = db.jload((row or {}).get("data_json"), {})
        else:
            d = tools.latest_diagnosis(product_id)
            if d:
                diagnosis_id = d["id"]
                diag = d["data_json"]
        trace.add(
            "上下文装配",
            "读取商品与诊断结论",
            f"{product.get('title')}｜诊断版本 {'已关联' if diag else '未关联'}",
        )

        bundle = self._retrieve(
            product, "主图 分镜 脚本 带货 短视频", trace, top_k=4, kg_limit=8
        )
        kb_text, hits = bundle["kb_text"], bundle["hits"]

        base_ctx = {
            "product": product,
            "skus": tools.get_skus(product_id),
            "competitors": tools.get_competitors(product_id),
            "metrics": list(reversed(tools.get_metrics(product_id))),
            "diagnosis": diag or {},
            "kb_context": kb_text,
            "kb_hits": hits,
            "kg_context": bundle["kg_text"],
            "kg_triples": bundle["kg_triples"],
        }

        prev_round = db.query_one(
            "SELECT IFNULL(MAX(round_no),0) AS r FROM creatives WHERE product_id=?",
            (product_id,),
        )
        round_no = int(prev_round["r"]) + 1 if prev_round else 1

        created: list[dict] = []

        # --- 主图方案
        img_data = self._run("main_image", base_ctx, trace)
        img_issues = self._compliance(img_data, trace)
        plans = img_data.get("image_plans") or []
        for i, plan in enumerate(plans):
            cid = db.execute(
                "INSERT INTO creatives(product_id, diagnosis_id, kind, round_no, title, direction,"
                " content_json, status, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    product_id,
                    diagnosis_id,
                    "main_image",
                    round_no,
                    plan.get("headline") or f"主图方向 {i + 1}",
                    plan.get("direction", ""),
                    db.jdump(
                        {
                            **plan,
                            "index": i,
                            "compliance_issues": img_issues,
                            "source_engine": img_data.get("_engine"),
                        }
                    ),
                    "draft",
                    db.now(),
                    db.now(),
                ),
            )
            created.append(
                {"id": cid, "kind": "main_image", "title": plan.get("headline")}
            )

        # --- 视频脚本
        vid_data = self._run("video_script", base_ctx, trace)
        vid_issues = self._compliance(vid_data, trace)
        for i, sc in enumerate(vid_data.get("scripts") or []):
            cid = db.execute(
                "INSERT INTO creatives(product_id, diagnosis_id, kind, round_no, title, direction,"
                " content_json, status, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    product_id,
                    diagnosis_id,
                    "video_script",
                    round_no,
                    sc.get("title") or f"脚本 {i + 1}",
                    sc.get("hook_type", ""),
                    db.jdump(
                        {
                            **sc,
                            "index": i,
                            "compliance_issues": vid_issues,
                            "source_engine": vid_data.get("_engine"),
                        }
                    ),
                    "draft",
                    db.now(),
                    db.now(),
                ),
            )
            created.append(
                {"id": cid, "kind": "video_script", "title": sc.get("title")}
            )

        trace.add(
            "落库",
            "创意方案写入",
            f"第 {round_no} 轮，共 {len(created)} 条（主图 {len(plans)} / 脚本 {len(vid_data.get('scripts') or [])}）",
        )
        db.audit(
            actor,
            role,
            "generate_creatives",
            "product",
            product_id,
            {
                "round": round_no,
                "count": len(created),
                "engine": img_data.get("_engine"),
            },
        )
        return {
            "round_no": round_no,
            "created": created,
            "image_strategy_note": img_data.get("strategy_note", ""),
            "video_strategy_note": vid_data.get("strategy_note", ""),
            "compliance_issues": img_issues + vid_issues,
            "trace": trace.steps,
        }

    # ---------------------------------------------------------- 场景：投放建议
    def run_campaign(
        self, product_id: int, actor: str = "运营人员", role: str = "operator"
    ) -> dict:
        trace = Trace()
        product = tools.get_product(product_id)
        diag_row = tools.latest_diagnosis(product_id)
        diag = (diag_row or {}).get("data_json") or {}
        if not diag:
            # 无诊断则不臆造投放建议，先自动生成诊断
            trace.add(
                "前置检查", "缺少诊断结论，自动触发诊断", "系统按闭环规则先补全诊断环节"
            )
            diag_row = self.run_diagnosis(product_id, actor, role)
            diag = diag_row.get("data_json") or {}

        trace.add(
            "上下文装配",
            "读取商品、诊断、创意资产",
            f"{product.get('title')}｜诊断 v{diag_row.get('version') if diag_row else '-'}",
        )

        bundle = self._retrieve(
            product, "投放 人群 出价 AB实验 预算 止损", trace, top_k=4, kg_limit=8
        )
        kb_text, hits = bundle["kb_text"], bundle["hits"]

        ctx = {
            "product": product,
            "skus": tools.get_skus(product_id),
            "competitors": tools.get_competitors(product_id),
            "metrics": list(reversed(tools.get_metrics(product_id))),
            "diagnosis": diag,
            "creatives": tools.get_creatives(product_id),
            "kb_context": kb_text,
            "kb_hits": hits,
            "kg_context": bundle["kg_text"],
            "kg_triples": bundle["kg_triples"],
        }
        data = self._run("campaign", ctx, trace)
        issues = self._compliance(data, trace)
        data["compliance_issues"] = issues

        # 硬约束：状态强制为待审批，禁止自动执行
        data["status"] = "pending_approval"
        adopted = [
            c["id"]
            for c in tools.get_creatives(product_id)
            if c.get("status") == "adopted"
        ]

        cid = db.execute(
            "INSERT INTO campaigns(product_id, creative_ids, title, objective, scenario, audience_json,"
            " bid_json, budget_json, ab_test_json, expected_json, risk_level, status, source, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                product_id,
                db.jdump(adopted),
                data.get("title") or "投放实验方案",
                data.get("objective", ""),
                data.get("scenario", ""),
                db.jdump(data.get("audience") or {}),
                db.jdump(data.get("bid") or {}),
                db.jdump(data.get("budget") or {}),
                db.jdump(data.get("ab_test") or {}),
                db.jdump(data.get("expected") or {}),
                data.get("risk_level", "medium"),
                "pending_approval",
                "ai",
                db.now(),
                db.now(),
            ),
        )
        trace.add(
            "落库",
            "投放方案写入（待人工审批）",
            f"方案 ID {cid}，风险等级 {data.get('risk_level')}",
        )
        trace.add("合规闸门", "强制人工审批", "系统不调用任何外部广告接口，不触发扣费")
        db.audit(
            actor,
            role,
            "generate_campaign",
            "campaign",
            cid,
            {"product_id": product_id, "risk_level": data.get("risk_level")},
        )
        row = db.query_one("SELECT * FROM campaigns WHERE id=?", (cid,)) or {}
        return {
            "id": cid,
            "trace": trace.steps,
            "campaign": row,
            "compliance_issues": issues,
        }

    # ---------------------------------------------------------- 场景：闭环复盘
    def run_review(
        self,
        product_id: int,
        campaign_id: int | None = None,
        metrics_id: int | None = None,
        actor: str = "运营人员",
        role: str = "operator",
    ) -> dict:
        trace = Trace()
        product = tools.get_product(product_id)
        diag_row = tools.latest_diagnosis(product_id)
        diag = (diag_row or {}).get("data_json") or {}
        campaign = None
        if campaign_id:
            c = db.query_one("SELECT * FROM campaigns WHERE id=?", (campaign_id,))
            if c:
                for k in (
                    "audience_json",
                    "bid_json",
                    "budget_json",
                    "ab_test_json",
                    "expected_json",
                ):
                    c[k] = db.jload(c.get(k), {})
                c["expected"] = c["expected_json"]
                campaign = c
        if not campaign:
            campaign = tools.latest_campaign(product_id)

        metrics = tools.get_metrics(product_id)
        if metrics_id:
            metrics = [m for m in metrics if m["id"] == metrics_id] or metrics
        if not metrics:
            trace.add(
                "前置检查",
                "缺少经营数据",
                "请先回填曝光/点击/转化/GMV 数据",
                level="warn",
            )

        trace.add(
            "上下文装配",
            "读取商品、诊断、素材、投放与经营数据",
            f"{product.get('title')}｜经营数据 {len(metrics)} 期｜关联投案 {'有' if campaign else '无'}",
        )

        bundle = self._retrieve(
            product, "复盘 归因 跳失 转化率 行动项", trace, top_k=4, kg_limit=8
        )
        kb_text, hits = bundle["kb_text"], bundle["hits"]

        ctx = {
            "product": product,
            "skus": tools.get_skus(product_id),
            "competitors": tools.get_competitors(product_id),
            "metrics": list(reversed(metrics)),
            "diagnosis": diag,
            "campaign": campaign or {},
            "creatives": tools.get_creatives(product_id),
            "assets": tools.get_assets(product_id),
            "kb_context": kb_text,
            "kb_hits": hits,
            "kg_context": bundle["kg_text"],
            "kg_triples": bundle["kg_triples"],
        }
        data = self._run("review", ctx, trace)
        issues = self._compliance(data, trace)
        data["compliance_issues"] = issues

        rid = db.execute(
            "INSERT INTO reviews(product_id, metrics_id, title, data_json, markdown, status, created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (
                product_id,
                metrics[0]["id"] if metrics else None,
                f"{str(product.get('title'))[:28]} · 经营复盘报告",
                db.jdump(data),
                data.get("markdown", ""),
                "draft",
                db.now(),
            ),
        )
        db.execute(
            "INSERT INTO audit_logs(actor, role, action, target_type, target_id, detail_json, created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (
                actor,
                role,
                "generate_review",
                "review",
                str(rid),
                db.jdump(
                    {
                        "product_id": product_id,
                        "engine": data.get("_engine"),
                        "trace_steps": len(trace.steps),
                    }
                ),
                db.now(),
            ),
        )
        trace.add(
            "落库",
            "复盘报告装配完成",
            f"报告 ID {rid}，Markdown {len(data.get('markdown', ''))} 字符",
        )
        row = db.query_one("SELECT * FROM reviews WHERE id=?", (rid,)) or {}
        row["data_json"] = data
        row["trace"] = trace.steps
        return row

    # ---------------------------------------------------------- 复盘回流诊断
    def carry_review_to_diagnosis(
        self, review_id: int, actor: str = "运营人员", role: str = "operator"
    ) -> dict:
        rv = db.query_one("SELECT * FROM reviews WHERE id=?", (review_id,))
        if not rv:
            raise ValueError("复盘报告不存在")
        data = db.jload(rv.get("data_json"), {})
        keywords = " ".join(
            [a.get("action", "") for a in (data.get("actions") or [])][:3]
        )
        keywords += " " + " ".join(
            a.get("finding", "") for a in (data.get("attribution") or [])[:2]
        )
        doc = self.run_diagnosis(
            rv["product_id"], actor, role, extra_keywords=keywords[:200]
        )
        db.execute(
            "UPDATE reviews SET carried_to_diagnosis_id=?, status='published' WHERE id=?",
            (doc.get("id"), review_id),
        )
        db.audit(
            actor,
            role,
            "carry_review_to_diagnosis",
            "review",
            review_id,
            {"new_diagnosis_id": doc.get("id")},
        )
        return doc
