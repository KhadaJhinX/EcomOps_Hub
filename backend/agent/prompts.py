"""Prompt 模板：用于在线大模型模式。

离线模式不经过本模块（由 offline_engine 直接合成），但两者输出 Schema 完全一致，
因此业务层与前端无需区分引擎。

设计要点：
- 强约束 JSON schema，字段名与 offline_engine 对齐；
- 注入 RAG 检索到的知识库片段并强制引用；
- 注入合规红线，要求生成内容自检。
"""

from __future__ import annotations

import json

_BASE_SYSTEM = """你是「电商运营中枢 EcomOps Hub」中的资深运营策略 Agent，服务对象是天猫/抖音/京东的运营团队。
你的职责是基于给定的**真实结构化数据**（商品、SKU、竞品、历史经营数据）与**知识库方法论**做运营推理，
而不是泛泛而谈。要求：
1. 所有结论必须由给定数据推导，禁止编造未提供的数据（如虚构销量、虚构用户评价）；
2. 每条洞察都要能对应到具体字段作为 evidence；
3. 严格输出 JSON，不要输出任何解释性文字、markdown 代码块标记或多余前后缀；
4. 禁止使用绝对化用语（最/第一/唯一/顶级/百分之百）与承诺性表述（永久/彻底/全网最低）；
5. 禁止指名道姓攻击竞品，比较时使用「普通同类产品」等匿名表述；
6. 投放类内容仅作为运营决策参考，不得建议系统自动创建广告计划或自动扣费。
"""

_SCHEMAS = {
    "diagnosis": """{
  "summary": "一段 100-160 字的诊断总述，必须包含价格结论、卖点结论、卡点结论",
  "lifecycle": "cold_start|growth|mature|defense",
  "target_audience": {
    "persona": "目标客群一句话画像",
    "age_range": "年龄段", "city_tier": "城市层级", "consumption_power": "消费力描述",
    "pain_points": ["痛点1", "痛点2", "痛点3"],
    "scenarios": ["使用场景1", "使用场景2", "使用场景3"],
    "decision_factors": ["决策因素1", "决策因素2"],
    "evidence": "该画像的数据来源说明"
  },
  "price_analysis": {
    "self_price": 数字, "list_price": 数字, "band": "价格带",
    "competitor_prices": [{"name": "竞品名", "shop": "店铺", "price": 数字, "monthly_sales": 数字}],
    "competitor_avg": 数字, "competitor_min": 数字, "competitor_max": 数字,
    "position_pct": 整数（价格分位0-100）, "vs_avg_pct": 数字（相对均价百分比）,
    "conclusion": "价格竞争力结论", "suggestion": "定价建议"
  },
  "selling_point_matrix": [
    {"point": "卖点", "strength": "strong|medium|weak|opportunity",
     "evidence": "证据说明", "competitor_gap": "竞品缺口或对标情况",
     "priority": 整数, "advice": "使用建议"}
  ],
  "conversion_blockers": [
    {"blocker": "卡点名称", "evidence": "支撑数据", "impact": "high|medium|low", "fix": "具体修复动作"}
  ],
  "optimization_actions": [
    {"action": "动作（含对象与预期指标）", "driver": "驱动因素", "priority": "P0|P1|P2", "expected": "预期效果"}
  ],
  "competitor_gaps": ["竞品缺口1", "竞品缺口2"],
  "confidence": 0.0-1.0,
  "data_scope": {"competitors": 数字, "skus": 数字, "metrics_periods": 数字, "kb_chunks_used": 数字}
}""",
    "main_image": """{
  "product_title": "商品标题",
  "copies_count": 整数（必须 >= 3）,
  "strategy_note": "整体策略说明",
  "image_plans": [
    {"direction": "方向名称", "layout": "构图版式", "headline": "主文案（<=8字）",
     "sub_copy": "副文案（<=16字）", "badges": ["卖点角标1", "角标2", "角标3"],
     "visual_hint": "视觉呈现建议（背景/主体/拍摄手法）",
     "target_emotion": "要触发的情绪", "principle": "背后的视觉法则",
     "target_metric": "该方向主要撬动的指标", "why_this": "为什么给出这个方向（必须引用数据）"}
  ]
}""",
    "video_script": """{
  "product_title": "商品标题",
  "scripts_count": 整数（必须 >= 3）,
  "strategy_note": "整体策略说明",
  "blocker_awareness": ["脚本中规避/呼应的转化卡点"],
  "scripts": [
    {"title": "脚本名称", "hook_type": "痛点直击型|结果前置型|反常识型|数字冲击型|身份代入型",
     "hook": "开头 3 秒黄金钩子原文", "total_duration": "总时长如 32s",
     "suitable_platform": ["抖音"],
     "cta": "促单转化话术（由所有 purpose=促单 的分镜口播汇总，含价格锚点与行动指令）",
     "shots": [
       {"shot_no": 1, "duration": "3s", "purpose": "钩住|建立问题|证明|代入|促单",
        "visual": "分镜画面描述（景别+主体+动作+环境）",
        "voiceover": "口播台词", "voice_tone": "语气"}
     ],
     "compliance_notes": ["合规提醒"]}
  ]
}""",
    "campaign": """{
  "title": "方案标题", "objective": "投放目标", "scenario": "业务场景",
  "audience": {
    "layer1_basic": {"age": "", "gender": "", "city_tier": "", "size_estimate": ""},
    "layer2_interest": {"recent_behavior": [], "long_term_interest": []},
    "layer3_custom": {"shop_audience": [], "content_audience": [], "excluded": []},
    "rationale": "人群策略依据"
  },
  "bid": {"strategy": "出价策略", "target_cpa": 数字, "ceiling_note": "止损说明"},
  "budget": {"daily": 数字, "duration_days": 数字, "total": 数字, "note": "预算说明"},
  "ab_test": {"groups": [{"group": "", "variable": "", "config": "", "traffic_share": ""}],
              "principle": "", "min_sample": 30, "min_duration_days": 7,
              "naming": "", "success_metric": ""},
  "creative_binding": {"recommended": [], "note": ""},
  "expected": {"daily_budget": 数字, "impressions": 数字, "ctr": 数字, "cvr": 数字,
               "conversions": 数字, "gmv": 数字, "roi": 数字, "baseline_note": ""},
  "risk_control": ["风控条款"], "risk_level": "high|medium|low", "status": "pending_approval"
}""",
    "review": """{
  "product_title": "", "period": "统计周期", "channel": "渠道",
  "comparisons": [{"metric": "曝光量|点击率 CTR|转化量|转化率 CVR|GMV|ROI",
                   "target": 数字, "actual": 数字, "unit": "", "delta_pct": 数字, "verdict": ""}],
  "mom": {"CTR": 数字, "CVR": 数字},
  "actual": {}, "attribution": [{"layer": "曝光|点击率|转化率|ROI|整体",
                                  "direction": "正向|负向|中性", "finding": "现象", "reason": "归因"}],
  "actions": [{"action": "", "owner": "", "priority": "P0|P1|P2", "expected": "", "verify_by": ""}],
  "conclusion": "复盘结论", "blockers_referenced": [], "metric_formula": "曝光 × 点击率 × 转化率 × 客单价 = GMV",
  "markdown": "完整 Markdown 格式复盘报告全文"
}""",
}

_SCENE_TASK = {
    "diagnosis": "请对该商品做结构化经营诊断，重点回答：竞品差异在哪、价格竞争力如何、转化卡在哪、下一轮先改什么。",
    "main_image": "请基于诊断结论生成至少 3 组**差异化**主图方案（方向之间在主张/版式/视觉手法上至少两项不同）。",
    "video_script": "请基于诊断结论生成至少 3 套结构化短视频分镜脚本，每套必须含开头 3 秒黄金钩子、分镜画面描述、口播台词与促单话术。",
    "campaign": "请生成投放实验建议方案（人群定向、出价策略、A/B 实验设计、预期指标），方案需人工审批后方可执行。",
    "review": "请对比目标与实际经营数据，做流量与转化归因，并输出可执行、可验收的后续优化行动项。",
}

_CTX_FIELDS = ["product", "skus", "competitors", "metrics"]


def _ctx_digest(ctx: dict) -> str:
    """压缩上下文，避免 prompt 过长；保留全部推理必需字段。"""
    p = ctx.get("product") or {}
    digest = {
        "商品": {
            "title": p.get("title"),
            "category": p.get("category"),
            "brand": p.get("brand"),
            "season": p.get("season"),
            "list_price": p.get("list_price"),
            "sell_price": p.get("sell_price"),
            "price_band": p.get("price_band"),
            "lifecycle": p.get("lifecycle"),
            "main_sku": p.get("main_sku"),
            "selling_points": p.get("selling_points"),
            "target_audience": p.get("target_audience"),
            "description": p.get("description"),
            "platform": p.get("platform"),
            "shop_name": p.get("shop_name"),
        },
        "SKU": [
            {
                "code": s.get("sku_code"),
                "spec": f"{s.get('spec_name')}:{s.get('spec_value')}",
                "price": s.get("price"),
                "stock": s.get("stock"),
                "safety_stock": s.get("safety_stock"),
            }
            for s in (ctx.get("skus") or [])
        ],
        "竞品": [
            {
                "platform": c.get("platform"),
                "shop": c.get("shop_name"),
                "title": c.get("title"),
                "price": c.get("price"),
                "monthly_sales": c.get("monthly_sales"),
                "rating": c.get("rating"),
                "review_count": c.get("review_count"),
                "params": c.get("params_json"),
                "selling_points": c.get("selling_points"),
                "weak_points": c.get("weak_points"),
            }
            for c in (ctx.get("competitors") or [])
        ],
        "历史经营数据": [
            {
                "period": f"{m.get('period_start')}~{m.get('period_end')}",
                "channel": m.get("channel"),
                "impressions": m.get("impressions"),
                "clicks": m.get("clicks"),
                "conversions": m.get("conversions"),
                "gmv": m.get("gmv"),
                "spend": m.get("spend"),
            }
            for m in (ctx.get("metrics") or [])
        ],
    }
    return json.dumps(digest, ensure_ascii=False, indent=1)


def build(scene: str, ctx: dict) -> list[dict]:
    schema = _SCHEMAS.get(scene, "{}")
    task = _SCENE_TASK.get(scene, "")

    user_parts = [
        f"## 任务\n{task}",
        f"## 业务数据（真实数据，禁止编造）\n```json\n{_ctx_digest(ctx)}\n```",
    ]
    if ctx.get("kb_context"):
        user_parts.append(
            "## 知识库检索结果（方法论依据，结论需与之对齐，可在 evidence 中引用）\n"
            + str(ctx["kb_context"])
        )
    if ctx.get("kg_context"):
        # 图谱是"提纯后的事实"：切片给完整证据，图谱给明确逻辑。
        # 两者同时注入 —— 图谱用于锁定约束关系，切片用于补齐上下文细节。
        user_parts.append(
            "## 知识图谱逻辑关系（原文已明确的约束，比长切片更精确）\n"
            "下面每条形如 `A --关系--> B（关系含义·来源·跳数）`。"
            "当它与知识库片段表述不一致时，**以此处的关系为准**；"
            "需要展开细节时再回到对应来源的切片中查找。\n" + str(ctx["kg_context"])
        )
    if ctx.get("diagnosis"):
        user_parts.append(
            "## 已有诊断结论（作为下游场景的输入，必须保持一致）\n"
            + json.dumps(ctx["diagnosis"], ensure_ascii=False)[:4000]
        )
    if ctx.get("campaign"):
        camp = ctx["campaign"]
        user_parts.append(
            "## 关联投放方案（含目标预期，复盘需与之对比）\n"
            + json.dumps(
                {
                    "title": camp.get("title"),
                    "objective": camp.get("objective"),
                    "expected": camp.get("expected"),
                    "reviewed_by": camp.get("reviewed_by"),
                    "reviewed_at": camp.get("reviewed_at"),
                    "review_note": camp.get("review_note"),
                    "status": camp.get("status"),
                },
                ensure_ascii=False,
            )
        )
    if ctx.get("creatives"):
        user_parts.append(
            "## 已采纳/已生成的创意方案\n"
            + json.dumps(
                [
                    {
                        "kind": c.get("kind"),
                        "title": c.get("title"),
                        "direction": c.get("direction"),
                        "status": c.get("status"),
                    }
                    for c in ctx["creatives"]
                ][:12],
                ensure_ascii=False,
            )
        )
    if ctx.get("rewrite_target"):
        user_parts.append(
            "## 需要改写的目标结构（保持字段结构不变，优化内容质量）\n"
            + json.dumps(ctx["rewrite_target"], ensure_ascii=False)[:6000]
        )

    user_parts.append(
        f"## 输出要求\n严格输出符合以下 Schema 的 JSON，不要输出其他任何内容：\n```json\n{schema}\n```"
    )

    return [
        {"role": "system", "content": _BASE_SYSTEM},
        {"role": "user", "content": "\n\n".join(user_parts)},
    ]
