"""系统与服务配置、平台授权占位、审计日志。"""

from __future__ import annotations

import re
import time

from .. import db
from ..config import DEFAULT_SETTINGS, FORBIDDEN_CREDENTIAL_KEYS
from ..queue import task_queue
from ..rag import graph, store, vectorstore
from ..webframework import HTTPError, ok

_MASK = "••••••••"
_SECRET_PATHS = {
    ("llm", "api_key"),
    ("image_service", "api_key"),
    ("video_service", "api_key"),
    ("rag", "api_key"),
}


def _mask(settings: dict) -> dict:
    out = {}
    for section, values in settings.items():
        if not isinstance(values, dict):
            out[section] = values
            continue
        val = dict(values)
        for key in list(val.keys()):
            if (section, key) in _SECRET_PATHS and val.get(key):
                val[key] = _MASK
        out[section] = val
    return out


def _merge_secrets(section: str, incoming: dict, current: dict) -> dict:
    """前端回传掩码时保留原有密钥，避免误清空。"""
    merged = dict(incoming)
    for key in list(merged.keys()):
        if (section, key) in _SECRET_PATHS and merged.get(key) in (_MASK, "", None):
            merged.pop(key)
    return merged


def register(app) -> None:
    @app.route("GET", "/api/settings")
    def get_settings(req):
        sections = list(DEFAULT_SETTINGS.keys()) + ["kb_fingerprint"]
        data = {s: db.get_setting(s) for s in sections if s != "kb_fingerprint"}
        return ok(
            {
                "settings": _mask(data),
                "sections": [
                    {
                        "key": "llm",
                        "label": "大语言模型服务",
                        "desc": "用于商品诊断、创意方案、投放建议与复盘报告的结构化生成",
                    },
                    {
                        "key": "image_service",
                        "label": "图像生成服务",
                        "desc": "异步任务队列中的生图执行器",
                    },
                    {
                        "key": "video_service",
                        "label": "视频生成服务",
                        "desc": "异步任务队列中的生视频执行器",
                    },
                    {
                        "key": "rag",
                        "label": "知识库与检索",
                        "desc": "切块大小、检索条数与混合检索权重",
                    },
                    {
                        "key": "queue",
                        "label": "任务队列与并发配额",
                        "desc": "并发线程数、重试次数、超时回收阈值",
                    },
                    {
                        "key": "compliance",
                        "label": "合规与安全边界",
                        "desc": "广告接口开关、凭据策略、审批闸门",
                    },
                ],
                "providers": {
                    "llm": [
                        {"value": "offline", "label": "离线内置引擎（无需密钥）"},
                        {"value": "openai_compatible", "label": "OpenAI 兼容接口"},
                    ],
                    "media": [
                        {"value": "offline", "label": "离线矢量渲染"},
                        {"value": "http_json", "label": "外部 HTTP 服务"},
                    ],
                    "rag": [
                        {"value": "local", "label": "本地哈希向量"},
                        {"value": "openai_compatible", "label": "远程 Embedding"},
                    ],
                },
            }
        )

    @app.route("PUT", "/api/settings/{section}")
    def update_settings(req):
        req.require_role("admin", "supervisor")
        section = req.params["section"]
        if section not in DEFAULT_SETTINGS:
            raise HTTPError(404, f"配置分组不存在：{section}", "not_found")
        body = req.json({})

        def scan(node, path=""):
            if isinstance(node, dict):
                for k, v in node.items():
                    low = str(k).lower()
                    if low in FORBIDDEN_CREDENTIAL_KEYS and low not in ("secret",):
                        raise HTTPError(
                            400,
                            f"合规拒绝：配置项「{path}{k}」禁止保存明文凭据",
                            "credential_forbidden",
                        )
                    scan(v, f"{path}{k}.")

        scan(body)
        for key in (
            "max_concurrency",
            "max_retry",
            "task_timeout_sec",
            "retry_backoff_sec",
            "poll_interval_sec",
            "heartbeat_sec",
        ):
            if key in body:
                try:
                    body[key] = max(1, int(body[key]))
                except Exception:
                    raise HTTPError(
                        400, f"{key} 必须为正整数", "invalid_field"
                    ) from None
        for key in ("temperature",):
            if key in body:
                body[key] = max(0.0, min(2.0, float(body[key])))
        for key in ("hybrid_alpha",):
            if key in body:
                body[key] = max(0.0, min(1.0, float(body[key])))
        # BM25 超参与索引类型的取值范围校验：不校验的话写进配置后
        # 检索会静默退化（例如 k1<=0 让全部分值塌成常数），很难排查。
        for key in ("bm25_k1",):
            if key in body:
                body[key] = max(0.1, min(5.0, float(body[key])))
        for key in ("bm25_b",):
            if key in body:
                body[key] = max(0.0, min(1.0, float(body[key])))
        if "vector_store" in body:
            known = vectorstore.stores()
            if str(body["vector_store"]) not in known:
                raise HTTPError(
                    400, f"索引类型不合法，可选：{'、'.join(known)}", "invalid_field"
                )
        if section == "compliance" and body.get("allow_auto_ad_launch"):
            raise HTTPError(
                400,
                "合规硬约束：系统禁止开启「自动创建广告计划 / 自动扣费」。该开关为只读安全闸门。",
                "compliance_locked",
            )

        current = db.get_setting(section)
        merged = _merge_secrets(section, body, current)
        result = db.set_setting(section, merged, req.actor)
        db.audit(
            req.actor,
            req.role,
            "update_settings",
            "settings",
            section,
            {"changed": [k for k in body]},
        )

        note = ""
        if section == "queue":
            note = f"并发配额已更新为 {result.get('max_concurrency')}（重启服务后生效）"
        if section == "rag":
            store.reindex_all(force=True)
            # 重建切片会重排 chunk id，图谱里存的 chunk_id 会失效，必须级联重建
            kg = graph.rebuild()
            note = f"检索参数已更新，知识库索引与知识图谱已联动重建（{kg['entities']} 实体 / {kg['relations']} 关系）"
        return ok(
            _mask({section: result}), msg=f"「{section}」配置已保存。{note}".strip()
        )

    @app.route("GET", "/api/platform-auths")
    def platform_auths(req):
        rows = db.query("SELECT * FROM platform_auths ORDER BY id")
        return ok(
            {
                "items": rows,
                "notice": "平台账号仅保存接入标识与脱敏授权状态；密钥以 vault:// 引用形式占位，系统中不存储明文密码或 Cookie。",
            }
        )

    @app.route("PUT", "/api/platform-auths/{aid}")
    def update_platform_auth(req):
        req.require_role("admin")
        aid = int(req.params["aid"])
        row = db.query_one("SELECT * FROM platform_auths WHERE id=?", (aid,))
        if not row:
            raise HTTPError(404, "授权配置不存在", "not_found")
        body = req.json({})
        for k in body:
            if str(k).lower() in FORBIDDEN_CREDENTIAL_KEYS:
                raise HTTPError(
                    400, f"合规拒绝：禁止保存字段「{k}」", "credential_forbidden"
                )
        cred = str(body.get("credential_ref") or "").strip()
        if cred and not cred.startswith("vault://"):
            raise HTTPError(
                400,
                "密钥引用必须以 vault:// 开头（仅保存引用，不保存明文）",
                "invalid_format",
            )
        if cred and re.search(
            r"(password|cookie|token|secret)\s*=", cred, re.IGNORECASE
        ):
            raise HTTPError(
                400, "合规拒绝：密钥引用中不得包含明文凭据片段", "credential_forbidden"
            )
        merchant = str(body.get("merchant_hint") or row.get("merchant_hint") or "")
        if merchant and not re.search(r"\*{2,}", merchant):
            merchant = (
                merchant[:4] + "****" + merchant[-4:] if len(merchant) > 8 else "****"
            )
        db.execute(
            "UPDATE platform_auths SET merchant_hint=?, credential_ref=?, status=?, expire_at=?, updated_at=?"
            " WHERE id=?",
            (
                merchant,
                cred or row.get("credential_ref", ""),
                body.get("status", row.get("status")),
                body.get("expire_at", row.get("expire_at")),
                db.now(),
                aid,
            ),
        )
        db.audit(
            req.actor,
            req.role,
            "update_platform_auth",
            "platform_auth",
            aid,
            {"status": body.get("status"), "credential_ref_set": bool(cred)},
        )
        return ok(
            db.query_one("SELECT * FROM platform_auths WHERE id=?", (aid,)),
            msg="授权占位配置已更新",
        )

    @app.route("GET", "/api/system/status")
    def system_status(req):
        kv = db.query("SELECT value_json FROM app_settings WHERE key='kb_fingerprint'")
        usage = db.query(
            "SELECT scene, COUNT(*) AS calls, IFNULL(AVG(latency_ms),0) AS avg_latency,"
            " SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS failures FROM ai_usage_logs GROUP BY scene"
        )
        recent_usage = db.query("SELECT * FROM ai_usage_logs ORDER BY id DESC LIMIT 20")
        return ok(
            {
                "server": {
                    "uptime_sec": int(time.time() - app.started_at),
                    "server_time": db.now(),
                    "db_path": str(db.DB_PATH),
                    "kb_indexed": bool(kv),
                },
                "queue": task_queue.status(),
                "ai": {
                    "engine": db.get_setting("llm").get("provider"),
                    "model": db.get_setting("llm").get("model"),
                    "usage_by_scene": usage,
                    "recent_calls": recent_usage,
                    "total_calls": db.query_one(
                        "SELECT COUNT(*) AS c FROM ai_usage_logs"
                    )["c"],
                },
                "kb": store.kb_stats(),
                # 知识图谱提纯层规模。侧边栏每 20s 轮询一次，这里只取计数，避免拉分布
                "kg": {
                    "entities": (
                        db.query_one("SELECT COUNT(*) AS c FROM kg_entities")
                        or {"c": 0}
                    )["c"],
                    "relations": (
                        db.query_one("SELECT COUNT(*) AS c FROM kg_relations")
                        or {"c": 0}
                    )["c"],
                },
                "compliance": {
                    "allow_auto_ad_launch": False,
                    "credential_policy": "仅保存接入标识与 vault:// 引用，禁止明文密码 / Cookie",
                    "campaign_requires_approval": True,
                    "locked_note": "「自动创建广告计划 / 自动扣费」为永久关闭的硬约束，前端不可开启。",
                },
            }
        )

    @app.route("GET", "/api/audit-logs")
    def audit_logs(req):
        limit = min(req.q_int("limit", 80), 500)
        target_type = req.q("target_type")
        sql = "SELECT * FROM audit_logs"
        params: list = []
        if target_type:
            sql += " WHERE target_type=?"
            params.append(target_type)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = db.query(sql, params)
        for r in rows:
            r["detail_json"] = db.jload(r.get("detail_json"), {})
        return ok(rows)

    @app.route("POST", "/api/system/reseed")
    def reseed(req):
        """重置示例数据集（仅管理员，用于演示环境复位）。"""
        req.require_role("admin")
        from .. import seed as seed_mod

        # 刻意**不包含 audit_logs 与 ai_usage_logs**：
        # 审计表只增不删 —— 若连"谁在什么时候重置了数据集"这条记录都被自己删掉，
        # 审计就不再具备可追溯性，与本项目「不可篡改审计」的合规基线自相矛盾。
        #
        # 顺序必须严格自子表向父表：只有带 ON DELETE CASCADE 的外键能自动清理，
        # 其余（assets→gen_tasks/creatives、gen_tasks→creatives、creatives→diagnoses、
        # reviews→campaigns/metrics）没有级联，父表先删就会撞 FOREIGN KEY constraint failed。
        # 这一条曾真实踩坑：库里存在素材与任务数据时，重置接口直接 500。
        # 清空与重灌放进同一个事务：任一步失败整体回滚，绝不留下"删了一半"的库
        with db.transaction():
            for t in (
                "assets",
                "task_events",
                "gen_tasks",
                "creatives",
                "diagnoses",
                "reviews",
                "campaigns",
                "metrics",
                "import_batches",
                "sku_platform_map",
                "stock_logs",
                "skus",
                "competitors",
                "products",
                "shops",
                "platform_auths",
            ):
                db.execute(f"DELETE FROM {t}")
            # 必须复位自增计数：DELETE 不会回滚 AUTOINCREMENT 的 sqlite_sequence，
            # 否则重灌后商品 id 变成 6~10，文档、演示脚本与所有 pid=1 的用例全部失配。
            # 复位后下一个 id 仍取 max(表内当前 id)+1，不会与知识库等未清空的表撞号。
            db.execute("DELETE FROM sqlite_sequence")
            seed_mod.seed_all(force=True)
        db.audit(req.actor, req.role, "reseed_dataset", "system", "-", {})
        return ok({"reset": True}, msg="示例数据集已重置")
