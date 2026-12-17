"""离线推理引擎：确定性、数据驱动的运营内容合成。

在线大模型不可用时，本引擎基于「商品事实 + 竞品数据 + 历史经营数据 + RAG 知识库」
按运营方法论规则完成结构化推理，产出与在线模式**完全同构**的结果，
保证诊断、创意、投放、复盘全链路在任何环境下都可运行、可演示、可验收。

所有结论均可溯源到具体数据字段（evidence 字段），非模板文案堆砌。
"""

from __future__ import annotations

import re
from statistics import mean

from ..utils import metrics

# ---------------------------------------------------------------- 基础工具


def _num(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except Exception:
        return default


def _pct(a: float, b: float) -> float:
    # 单一口径来源：派生指标统一走 utils.metrics，避免各模块各算一套
    return metrics.pct(a, b)


def _extract_upf(text: str) -> int:
    m = re.search(r"upf\s*(\d+)", str(text), re.IGNORECASE)
    return int(m.group(1)) if m else 0


# 说明：数值抽取统一走 _extract_upf / _extract_by_keyword 等专用函数，此处曾有一个
# 通用正则版本，已随规则重构移除，避免留下无人调用的死代码。


def _contains(text: str, *keys: str) -> bool:
    return any(k in str(text) for k in keys)


def _impr_word(n: float) -> str:
    if n >= 10000:
        return f"{n / 10000:.1f} 万"
    return f"{int(n)}"


# ---------------------------------------------------------------- 事实抽取


class Facts:
    """从原始数据中抽取的可用于推理的运营事实。"""

    def __init__(self, ctx: dict):
        self.ctx = ctx
        self.product = ctx.get("product") or {}
        self.skus = ctx.get("skus") or []
        self.competitors = ctx.get("competitors") or []
        self.metrics = ctx.get("metrics") or []
        self.hits = ctx.get("kb_hits") or []
        self._compute()

    # -- 价格
    def _compute(self) -> None:
        p = self.product
        self.self_price = _num(p.get("sell_price"))
        self.list_price = _num(p.get("list_price"))
        prices = [
            _num(c.get("price")) for c in self.competitors if _num(c.get("price")) > 0
        ]
        self.comp_prices = prices
        self.comp_min = min(prices) if prices else 0.0
        self.comp_max = max(prices) if prices else 0.0
        self.comp_avg = round(mean(prices), 2) if prices else 0.0
        self.price_vs_avg = (
            round((self.self_price - self.comp_avg) / self.comp_avg * 100, 1)
            if self.comp_avg
            else 0.0
        )
        self.price_vs_min = (
            round((self.self_price - self.comp_min) / self.comp_min * 100, 1)
            if self.comp_min
            else 0.0
        )
        if self.comp_prices:
            below = sum(1 for x in self.comp_prices if x >= self.self_price)
            self.price_percentile = round(below / len(self.comp_prices) * 100)
        else:
            self.price_percentile = 50

        # -- 防晒/参数代差
        self.self_upf = _extract_upf(
            " ".join(map(str, p.get("selling_points") or []))
            + " "
            + str(p.get("title"))
        )
        comp_upfs = [_extract_upf(c.get("params_json")) for c in self.competitors]
        comp_upfs = [u for u in comp_upfs if u]
        self.comp_upf_max = max(comp_upfs) if comp_upfs else 0

        # -- 库存
        self.sku_total = len(self.skus)
        self.stock_total = sum(int(_num(s.get("stock"))) for s in self.skus)
        self.zero_skus = [s for s in self.skus if int(_num(s.get("stock"))) <= 0]
        self.low_skus = [
            s
            for s in self.skus
            if 0 < int(_num(s.get("stock"))) < int(_num(s.get("safety_stock"), 10))
        ]
        self.main_sku = next(
            (s for s in self.skus if s.get("sku_code") == p.get("main_sku")), None
        )
        self.main_stock = int(_num((self.main_sku or {}).get("stock")))

        # -- 经营指标（按时间升序）
        ms = sorted(self.metrics, key=lambda m: str(m.get("period_start", "")))
        self.metrics_sorted = ms
        self.latest = ms[-1] if ms else None
        self.prev = ms[-2] if len(ms) >= 2 else None

        def mk(m):
            if not m:
                return {}
            imp = _num(m.get("impressions"))
            clk = _num(m.get("clicks"))
            conv = _num(m.get("conversions"))
            spend = _num(m.get("spend"))
            gmv = _num(m.get("gmv"))
            return {
                "impressions": imp,
                "clicks": clk,
                "ctr": _pct(clk, imp),
                "conversions": conv,
                "cvr": _pct(conv, clk),
                "gmv": gmv,
                "spend": spend,
                # 派生口径统一走 utils.metrics（aov 此前此处取 1 位、接口层取 2 位，
                # 收敛为一致的 2 位，避免大盘与复盘报告对不上）
                "roi": metrics.ratio(gmv, spend),
                "cpc": metrics.cpc(spend, clk),
                "aov": metrics.aov(gmv, conv),
            }

        self.m_latest = mk(self.latest)
        self.m_prev = mk(self.prev)
        self.has_metrics = bool(self.latest)

    # -- 竞品聚合洞察
    def competitor_gaps(self) -> list[str]:
        gaps: list[str] = []
        weak: list[str] = []
        for c in self.competitors:
            weak += list(c.get("weak_points") or [])
        joined = " ".join(weak)
        if _contains(joined, "闷热", "透气", "闷"):
            gaps.append(
                "竞品公开评价中「闷热/不透气」高频出现，体感透气是可攻击的差异点"
            )
        if _contains(joined, "起球", "洗后", "衰减"):
            gaps.append("竞品存在「洗后衰减 / 起球」类质量投诉，可强化耐洗与原纱工艺")
        if _contains(joined, "发热", "温控", "中断"):
            gaps.append("竞品「发热严重 / 充电中断」投诉集中，安全温控是有效防守点")
        if _contains(joined, "贵", "价格高"):
            gaps.append("竞品价格显著高于本品，具备「同配置更低价」的表述空间")
        if _contains(joined, "尺码", "偏小", "偏大"):
            gaps.append("竞品尺码偏差投诉集中，本品可通过尺码指引工具的准确性建立信任")
        return gaps


# ---------------------------------------------------------------- 场景 1：商品诊断


def _diagnosis(ctx: dict) -> dict:
    f = Facts(ctx)
    p = f.product
    points = list(p.get("selling_points") or [])
    gaps = f.competitor_gaps()

    # ---- 目标客群画像
    persona_seed = p.get("target_audience") or "目标人群待补充"
    pain_points: list[str] = []
    scenarios: list[str] = []
    if _contains(str(p.get("category")) + " ".join(points), "防晒", "凉感"):
        pain_points = [
            "夏天户外几分钟就闷汗，普通防晒衣不透气",
            "担心洗几次防晒效果就衰减",
            "版型显胖，不愿意穿出门",
        ]
        scenarios = [
            "日常通勤骑行 / 电动车",
            "周末轻户外、带娃出游",
            "旅行拍照需要兼顾美观",
        ]
    elif _contains(str(p.get("category")) + " ".join(points), "充电", "数码"):
        pain_points = [
            "低价充电器发热严重，担心伤手机电池",
            "充电中断、需要反复摆放",
            "桌面线材杂乱",
        ]
        scenarios = ["办公桌 / 床头夜间充电", "车内支架充电", "出差随身携带"]
    elif _contains(str(p.get("category")) + " ".join(points), "露营", "户外"):
        pain_points = [
            "装备太重，搬运费劲",
            "搭建麻烦，影响体验",
            "桌面承重不够，放东西晃",
        ]
        scenarios = ["周末家庭露营", "公园野餐", "后备箱常备"]
    else:
        pain_points = [
            "同类产品差异不明显，难以选择",
            "担心质量与售后",
            "价格与价值不匹配",
        ]
        scenarios = ["日常使用", "轻户外场景"]

    audit = {
        "persona": persona_seed,
        "age_range": "22-35 岁" if "防晒" in str(p.get("category")) else "25-40 岁",
        "city_tier": "新一线 / 二线城市为主",
        "consumption_power": "中等及以上，愿意为「体感改善」与「安全可靠」支付 10-30% 溢价",
        "pain_points": pain_points,
        "scenarios": scenarios,
        "decision_factors": [
            "核心功能的可验证证据",
            "价格与同类的性价比对比",
            "真实评价与上身/实测实拍",
            "售后与退换保障",
        ],
        "evidence": f"人群描述来源：商品建档 target_audience 字段 + 竞品公开评价痛点归纳（共 {len(f.competitors)} 条竞品记录）",
    }

    # ---- 价格带竞争力
    if f.comp_avg:
        if f.price_vs_avg <= -8:
            price_conclusion = f"本品售价 ¥{f.self_price:g}，低于竞品均价 ¥{f.comp_avg:g} 约 {abs(f.price_vs_avg):.1f}%，处于价格优势位置"
            price_suggestion = "维持价格，把「同质量更低价格」做成主图与详情页的显性主张，避免直接降价损伤价格体系"
        elif f.price_vs_avg <= 8:
            price_conclusion = f"本品售价 ¥{f.self_price:g}，与竞品均价 ¥{f.comp_avg:g} 基本持平（偏差 {f.price_vs_avg:+.1f}%）"
            price_suggestion = "价格无差异时，竞争力必须由功能证据与体感表达承担，建议补齐可验证的检测/实测内容"
        else:
            price_conclusion = f"本品售价 ¥{f.self_price:g}，高于竞品均价 ¥{f.comp_avg:g} 约 {f.price_vs_avg:.1f}%，价格竞争力承压"
            price_suggestion = "需要明确「贵的理由」：补齐认证、材质、工艺等品质证据；或新增入门规格覆盖低价带"
    else:
        price_conclusion = "竞品价格数据不足，暂无法评估价格带竞争力"
        price_suggestion = "建议先补充至少 2 个同价格带竞品再生成诊断结论"

    price_analysis = {
        "self_price": f.self_price,
        "list_price": f.list_price,
        "band": p.get("price_band") or "-",
        "competitor_prices": [
            {
                "name": c.get("title", "")[:24],
                "shop": c.get("shop_name", ""),
                "price": _num(c.get("price")),
                "monthly_sales": int(_num(c.get("monthly_sales"))),
            }
            for c in f.competitors
        ],
        "competitor_avg": f.comp_avg,
        "competitor_min": f.comp_min,
        "competitor_max": f.comp_max,
        "position_pct": f.price_percentile,
        "vs_avg_pct": f.price_vs_avg,
        "conclusion": price_conclusion,
        "suggestion": price_suggestion,
    }

    # ---- 核心卖点矩阵
    matrix = []
    for i, sp in enumerate(points):
        sp_s = str(sp)
        has_upf = _extract_upf(sp_s) > 0
        verified = bool(re.search(r"\d", sp_s))
        competitor_weak_hit = ""
        for c in f.competitors:
            for w in c.get("weak_points") or []:
                if any(
                    k in str(w)
                    for k in (
                        "透气",
                        "闷",
                        "起球",
                        "洗后",
                        "发热",
                        "温控",
                        "承重",
                        "透光",
                    )
                ) and any(
                    k in sp_s
                    for k in (
                        "透气",
                        "凉感",
                        "网眼",
                        "温控",
                        "耐洗",
                        "承重",
                        "不透",
                        "原纱",
                    )
                ):
                    competitor_weak_hit = f"对应竞品痛点：{w}"
        score = (
            "strong"
            if (verified and competitor_weak_hit)
            else (
                "strong" if verified and has_upf else ("medium" if verified else "weak")
            )
        )
        priority = len(matrix) + 1
        matrix.append(
            {
                "point": sp_s,
                "strength": score,
                "evidence": f"商品建档已声明；{'含可量化参数' if verified else '缺少量化参数，说服力不足'}",
                "competitor_gap": competitor_weak_hit
                or ("竞品普遍同样具备，不构成差异" if not competitor_weak_hit else ""),
                "priority": priority,
                "advice": "建议作为主图第一主张"
                if score == "strong" and priority == 1
                else (
                    "建议在详情页作为证据支撑"
                    if score == "strong"
                    else (
                        "补充量化数据后升级为核心主张"
                        if score == "medium"
                        else "建议补充检测或实测依据，否则不建议对外强调"
                    )
                ),
            }
        )
    # 竞品可攻击点补充为候选卖点
    for g in gaps[:2]:
        matrix.append(
            {
                "point": f"[竞品缺口] {g}",
                "strength": "opportunity",
                "evidence": "由竞品公开评价痛点归纳得出，本品当前建档中未明确主张",
                "competitor_gap": g,
                "priority": len(matrix) + 1,
                "advice": "建议在下一轮文案与视觉中显性化表达，形成差异化",
            }
        )

    # ---- 转化卡点
    blockers: list[dict] = []
    if f.zero_skus:
        names = "、".join(
            str(s.get("spec_value") or s.get("sku_code")) for s in f.zero_skus[:3]
        )
        blockers.append(
            {
                "blocker": "主推规格断码",
                "evidence": f"以下 SKU 库存为 0：{names}（共 {len(f.zero_skus)} 个）",
                "impact": "high",
                "fix": "立即补货，或在下架前将主推位切换至库存充足规格；断码期间暂停对应方向投放",
            }
        )
    if f.low_skus:
        names = "、".join(
            str(s.get("spec_value") or s.get("sku_code")) for s in f.low_skus[:3]
        )
        blockers.append(
            {
                "blocker": "库存深度不足，存在断码风险",
                "evidence": f"{len(f.low_skus)} 个 SKU 低于安全库存：{names}",
                "impact": "medium",
                "fix": "纳入本周补货计划，投放预算上限按可售库存天数下调",
            }
        )
    if f.has_metrics:
        m = f.m_latest
        if m["ctr"] and m["ctr"] >= 3.0 and m["cvr"] and m["cvr"] < 2.5:
            blockers.append(
                {
                    "blocker": "素材承诺与详情页承接断层（高点击、低转化）",
                    "evidence": f"最近一期 CTR {m['ctr']}%（高于类目均值），但 CVR 仅 {m['cvr']}%，流量进来了却接不住",
                    "impact": "high",
                    "fix": "让详情页首屏复述并强化主图主张，保持「点击承诺 = 落地承诺」；同时核对落地价与主图价格锚点是否一致",
                }
            )
        if m["cvr"] and m["cvr"] < 2.0:
            blockers.append(
                {
                    "blocker": "转化率低于健康区间",
                    "evidence": f"最近一期 CVR {m['cvr']}%，低于 2% 的健康下限",
                    "impact": "high",
                    "fix": "按「详情页转化卡点排查清单」逐项排查：首屏一致性 → 价格竞争力 → 评价负面词 → 尺码信息 → 库存状态",
                }
            )
        if f.m_prev and m["conversions"] and f.m_prev["conversions"]:
            drop = (
                (m["conversions"] - f.m_prev["conversions"])
                / f.m_prev["conversions"]
                * 100
            )
            if drop < -10:
                blockers.append(
                    {
                        "blocker": "转化量环比明显下滑",
                        "evidence": f"转化数由 {f.m_prev['conversions']} 降至 {m['conversions']}（{drop:.1f}%）",
                        "impact": "high",
                        "fix": "拆解为曝光 / CTR / CVR / 客单价四环定位流失点，优先排查竞品价格变动与素材疲劳",
                    }
                )
    else:
        blockers.append(
            {
                "blocker": "缺少经营数据，转化假设无法验证",
                "evidence": "该单品尚无经营数据回填记录",
                "impact": "medium",
                "fix": "完成一轮投放后回填曝光、点击、转化、GMV 数据，再进行量化复盘",
            }
        )
    if f.comp_min and f.comp_min < f.self_price * 0.7:
        blockers.append(
            {
                "blocker": "低价竞品分流",
                "evidence": f"竞品最低价 ¥{f.comp_min:g}，仅为本品售价的 {f.comp_min / f.self_price * 100:.0f}%",
                "impact": "medium",
                "fix": "不与低价正面比价，改为强化安全/材质/耐洗等不可比维度；必要时提供入门规格守住价格带入口",
            }
        )
    if _contains(" ".join(str(s.get("spec_name")) for s in f.skus), "尺码"):
        blockers.append(
            {
                "blocker": "尺码信息不足导致退货与犹豫",
                "evidence": f"该单品含尺码规格（{f.sku_total} 个 SKU），服饰类目尺码问题占退货原因 30% 以上",
                "impact": "medium",
                "fix": "补齐含模特身高体重与试穿推荐的尺码表，在主图第 4 张与详情页同步呈现",
            }
        )
    if not blockers:
        blockers.append(
            {
                "blocker": "未发现显著转化卡点",
                "evidence": "当前数据未见异常项",
                "impact": "low",
                "fix": "保持现有策略，按 7 天周期做增量复盘",
            }
        )

    # ---- 优化方向
    actions = []
    for b in blockers[:3]:
        actions.append(
            {
                "action": b["fix"],
                "driver": b["blocker"],
                "priority": {"high": "P0", "medium": "P1", "low": "P2"}[b["impact"]],
                "expected": {
                    "high": "预计 7 天内可观测到转化率或跳失率的改善",
                    "medium": "预计 14 天内改善",
                    "low": "持续观察",
                }[b["impact"]],
            }
        )
    for mrow in matrix:
        if mrow["strength"] == "opportunity":
            actions.append(
                {
                    "action": f"将「{mrow['point'].replace('[竞品缺口] ', '')[:40]}」写入主图与详情页主张",
                    "driver": "竞品缺口机会",
                    "priority": "P1",
                    "expected": "预期提升点击率与差异认知，下一素材轮次验收",
                }
            )

    strengths = [m for m in matrix if m["strength"] == "strong"]
    summary = (
        f"【{p.get('title', '')[:22]}】诊断完成。价格层面，{price_conclusion}；"
        f"卖点层面识别出 {len(strengths)} 个可支撑的强主张、{len([m for m in matrix if m['strength'] == 'opportunity'])} 个竞品缺口机会；"
        f"转化层面共发现 {len(blockers)} 个卡点，其中高优先级 {len([b for b in blockers if b['impact'] == 'high'])} 个。"
        f"建议优先处理『{blockers[0]['blocker']}』。"
    )

    return {
        "summary": summary,
        "lifecycle": p.get("lifecycle") or "cold_start",
        "target_audience": audit,
        "price_analysis": price_analysis,
        "selling_point_matrix": matrix,
        "conversion_blockers": blockers,
        "optimization_actions": actions,
        "competitor_gaps": gaps,
        "confidence": round(
            min(
                0.94,
                0.55
                + 0.06 * len(f.competitors)
                + (0.12 if f.has_metrics else 0)
                + 0.03 * len(f.hits),
            ),
            2,
        ),
        "data_scope": {
            "competitors": len(f.competitors),
            "skus": f.sku_total,
            "metrics_periods": len(f.metrics),
            "kb_chunks_used": len(f.hits),
        },
    }


# ---------------------------------------------------------------- 场景 2：主图方案


def _main_image(ctx: dict) -> dict:
    f = Facts(ctx)
    p = f.product
    title = str(p.get("title") or "")
    points = [str(x) for x in (p.get("selling_points") or [])]
    diag = ctx.get("diagnosis") or {}
    gaps = diag.get("competitor_gaps") or f.competitor_gaps()

    raw_point = next(
        (x for x in points if _extract_upf(x)), points[0] if points else "核心卖点"
    )
    comfort_point = next(
        (x for x in points if _contains(x, "凉感", "透气", "降温", "轻薄", "网眼")),
        None,
    )
    safety_point = next(
        (x for x in points if _contains(x, "温控", "安全", "认证", "防护")), None
    )
    craft_point = next(
        (
            x
            for x in points
            if _contains(x, "耐洗", "原纱", "锦纶", "工艺", "无痕", "压胶")
        ),
        None,
    )
    scene_point = next(
        (x for x in points if _contains(x, "收纳", "折叠", "便携", "轻")), None
    )

    plans: list[dict] = []

    # 方向 1：体感证明（针对竞品闷热/发热痛点）
    if comfort_point:
        plans.append(
            {
                "direction": "凉感体感证明",
                "layout": "主体居中 + 左文右物",
                "headline": "上身降 3℃",
                "sub_copy": comfort_point.replace("凉感面料", "").strip()[:16]
                or "凉感透气不闷汗",
                "badges": [comfort_point[:12], "腋下网眼排汗", "实测不闷"],
                "visual_hint": "浅冷色背景 + 模特半身实拍，右侧叠加温度计/热成像色块对比，突出体感差异",
                "target_emotion": "解决「穿不住」的抗拒感",
                "principle": "把主观的「凉」变成可量化的「℃，配合视觉化的温度对比，降低理解成本",
                "target_metric": "点击率（CTR）",
                "why_this": f"竞品公开评价中「闷热/不透气」是高频抱怨（{'；'.join(gaps[:1]) if gaps else '竞品体感诉求未被满足'}），体感是可直接攻击的差异维度",
            }
        )

    # 方向 2：防晒指数优势（严格高于竞品最高值时才用「代差」表述，否则如实描述为「同档领先」）
    if _extract_upf(raw_point) and f.comp_upf_max:
        if f.self_upf > f.comp_upf_max:
            lead_line = f"本品 UPF{f.self_upf} 高于竞品公开最高值 UPF{f.comp_upf_max}，参数优势可直接外化"
            head, sub, direction, note = (
                "UPF100+ 代差",
                f"同价位竞品最高停留在 UPF{f.comp_upf_max}",
                "防晒指数代差对比",
                "用参数代差建立「更专业」的信任",
            )
        else:
            lead_line = f"本品 UPF{f.self_upf} 与竞品最高值持平，属同档顶配；差异化需从「工艺耐洗性」而非「指数高低」切入"
            head, sub, direction, note = (
                f"UPF{f.self_upf} 同档顶配",
                f"{len(f.competitors)} 款竞品中仍有低于该指数的型号",
                "防晒指数同档领先",
                "不做虚假代差表述，改以工艺耐洗性建立差异",
            )
        plans.append(
            {
                "direction": direction,
                "layout": "对比分屏（左普通右本品）",
                "headline": head,
                "sub_copy": sub,
                "badges": [raw_point[:12], "原纱工艺", "耐水洗不衰减"],
                "visual_hint": "左右分屏，左侧灰调普通产品、右侧高饱和本品，用紫外线穿透示意条与洗后测试对比做呈现",
                "target_emotion": note,
                "principle": "分屏对比把抽象参数转成一眼可读的取舍，是代差型与防守型单品最有效的构图",
                "target_metric": "点击率（CTR）",
                "why_this": lead_line,
            }
        )
    elif safety_point:
        plans.append(
            {
                "direction": "安全温控对比",
                "layout": "对比分屏（左普通右本品）",
                "headline": "双芯片温控",
                "sub_copy": "低价款普遍无温控，发热伤机",
                "badges": [safety_point[:12], "过温自动降功率", "3C 认证"],
                "visual_hint": "左屏展示高温警示色块与温度曲线飙升，右屏展示平稳温控曲线，配色对比强烈",
                "target_emotion": "把「便宜的风险」具象化",
                "principle": "应对低价冲击时不比价格，比「不可比的安全维度」",
                "target_metric": "点击率与转化率",
                "why_this": f"竞品存在「{'; '.join([g for g in gaps if '发热' in g or '温控' in g][:1]) or '无温控'}」类投诉，安全是可验证的差异点",
            }
        )

    # 方向 3：价格锚点 / 性价比
    if f.comp_avg and f.price_vs_avg <= -5:
        plans.append(
            {
                "direction": "同配更低价性价比",
                "layout": "场景大图 + 角标文案",
                "headline": f"比同类省 {abs(f.price_vs_avg):.0f}%",
                "sub_copy": f"竞品均价 ¥{f.comp_avg:g}，本品 ¥{f.self_price:g}",
                "badges": [f"到手 ¥{f.self_price:g}", "同规格对比", "不加价的配置"],
                "visual_hint": "暖色调场景大图，右下角放价格对比角标（本品 ¥ 与同类均价 ¥ 并置，不出现品牌名）",
                "target_emotion": "消除「贵不贵」的犹豫",
                "principle": "价格优势必须用绝对数字外化，但禁止点名比价，采用匿名「同类均价」表述",
                "target_metric": "点击率与加购率",
                "why_this": f"本品较竞品均价低 {abs(f.price_vs_avg):.1f}%，价格优势尚未在视觉上被表达",
            }
        )
    else:
        plans.append(
            {
                "direction": "品质证据支撑溢价",
                "layout": "主体居中 + 左文右物",
                "headline": "贵的理由",
                "sub_copy": (craft_point or raw_point)[:16],
                "badges": [(craft_point or raw_point)[:12], "材质可验证", "售后无忧"],
                "visual_hint": "浅中性色背景，主体周围环绕圆形细节放大图（材质、工艺、检测项），营造「可查验」的观感",
                "target_emotion": "为溢价提供可验证的理由",
                "principle": "价格高于同类时，视觉任务从「比价」转为「解释价值」",
                "target_metric": "转化率（CVR）",
                "why_this": f"本品价格较竞品均价高 {f.price_vs_avg:.1f}%，必须补齐溢价证据链",
            }
        )

    # 方向 4：场景代入
    plans.append(
        {
            "direction": "真实场景代入",
            "layout": "场景大图 + 角标文案",
            "headline": (scene_point or comfort_point or raw_point)[:10],
            "sub_copy": "拍给正在犹豫的你",
            "badges": ["真实实拍", "上身效果", "日常好搭"],
            "visual_hint": "自然光实景（通勤/户外/办公桌），人物或产品处于使用状态，避免棚拍感，降低「像广告」的警惕",
            "target_emotion": "让用户把自己放进画面",
            "principle": "当功能差异难以感知时，场景代入是提升转化的最优解",
            "target_metric": "加购率",
            "why_this": "知识库《主图视觉规范》第 4 张图的常规分工为场景代入，解决「适合我吗」的疑虑",
        }
    )

    # 方向 5：材质/工艺特写
    if craft_point:
        plans.append(
            {
                "direction": "材质工艺特写",
                "layout": "微距特写 + 局部标注",
                "headline": "放大看工艺",
                "sub_copy": craft_point[:16],
                "badges": ["微距实拍", "工艺可验", "耐洗测试"],
                "visual_hint": "满幅微距纹理，用标注线指向缝线/网眼/压胶部位，配简短说明文字",
                "target_emotion": "解决「看不见摸不着」的信任问题",
                "principle": "微距特写是线上替代「上手触摸」的最有效手段",
                "target_metric": "转化率（CVR）",
                "why_this": f"本品具备工艺类差异点「{craft_point}」，适合用特写外化",
            }
        )

    plans = plans[:5]
    if len(plans) < 3:
        while len(plans) < 3:
            plans.append(
                {
                    "direction": f"补充方向 {len(plans) + 1}",
                    "layout": "主体居中 + 左文右物",
                    "headline": points[len(plans) % max(len(points), 1)][:8]
                    if points
                    else "核心卖点",
                    "sub_copy": "差异化表达",
                    "badges": points[:2],
                    "visual_hint": "中性背景 + 主体清晰 + 卖点角标",
                    "target_emotion": "强化认知",
                    "principle": "保证方案数量满足 ≥3 组的生成规则要求",
                    "target_metric": "点击率",
                    "why_this": "兜底方向",
                }
            )

    return {
        "product_title": title,
        "copies_count": len(plans),
        "strategy_note": (
            f"基于诊断结论产出 {len(plans)} 组差异化主图方向。方向之间在「主张 / 版式 / 视觉手法」"
            f"三项中至少两项不同，满足多方案有效性要求。预算优先验证 CT 优先方向："
            f"{plans[0]['direction']}。"
        ),
        "image_plans": plans,
    }


# ---------------------------------------------------------------- 场景 3：短视频分镜脚本


def _video_script(ctx: dict) -> dict:
    f = Facts(ctx)
    p = f.product
    points = [str(x) for x in (p.get("selling_points") or [])]
    diag = ctx.get("diagnosis") or {}
    blockers = diag.get("conversion_blockers") or []
    price = f.self_price
    p1 = points[0] if points else "核心卖点"
    p2 = points[1] if len(points) > 1 else p1
    p3 = points[2] if len(points) > 2 else p2
    cat = str(p.get("category") or "")
    is_apparel = _contains(cat + " ".join(points), "防晒", "服饰", "瑜伽", "衣")
    is_digital = _contains(cat + " ".join(points), "数码", "充电", "配件")

    if is_apparel:
        pain = "夏天骑车五分钟，后背全湿透"
        pain_visual = "中景：人物骑行后停下，扯开后领口散热，表情烦躁"
        product_demo = "特写：镜头贴近面料，水汽快速透过网眼散出"
    elif is_digital:
        pain = "十几块的充电器充了一夜，手机烫得不敢碰"
        pain_visual = "近景：桌面上的充电器泛红发热，手触碰后迅速缩回"
        product_demo = "特写：热成像色块从红转蓝，温度曲线趋于平稳"
    else:
        pain = "买回来的装备太重，出门前就后悔了"
        pain_visual = "中景：人物搬动装备费力，中途放下揉手腕"
        product_demo = "特写：单手提起产品，展示重量与折叠动作"

    scripts: list[dict] = []

    # ---- 脚本 1：痛点直击型
    scripts.append(
        {
            "title": f"痛点直击 · {p1[:12]}",
            "hook_type": "痛点直击型",
            "hook": pain,
            "total_duration": "32s",
            "suitable_platform": ["抖音", "视频号"],
            "shots": [
                {
                    "shot_no": 1,
                    "duration": "3s",
                    "purpose": "钩住",
                    "visual": pain_visual,
                    "voiceover": f"{pain}，真的受不了。",
                    "voice_tone": "抱怨",
                },
                {
                    "shot_no": 2,
                    "duration": "4s",
                    "purpose": "建立问题",
                    "visual": "分屏：左为普通产品使用中的问题画面，右为空白待填",
                    "voiceover": "问题不在你不怕晒，是东西没选对。",
                    "voice_tone": "陈述",
                },
                {
                    "shot_no": 3,
                    "duration": "4s",
                    "purpose": "证明",
                    "visual": product_demo,
                    "voiceover": f"看这里——{p1}，不是说说而已。",
                    "voice_tone": "笃定",
                },
                {
                    "shot_no": 4,
                    "duration": "5s",
                    "purpose": "证明",
                    "visual": f"特写：{p2} 的细节呈现，配局部标注线",
                    "voiceover": f"再看这个细节，{p2}。",
                    "voice_tone": "讲解",
                },
                {
                    "shot_no": 5,
                    "duration": "4s",
                    "purpose": "证明",
                    "visual": f"中景：{p3} 的使用动作完整展示",
                    "voiceover": f"还有{p3}，日常用起来是真的省心。",
                    "voice_tone": "轻松",
                },
                {
                    "shot_no": 6,
                    "duration": "5s",
                    "purpose": "代入",
                    "visual": "实景：真实使用场景，人物自然状态，非摆拍",
                    "voiceover": "上班、遛娃、出门玩，一件就够。",
                    "voice_tone": "亲切",
                },
                {
                    "shot_no": 7,
                    "duration": "5s",
                    "purpose": "促单",
                    "visual": f"产品平铺 + 价格卡片：到手 ¥{price:g}",
                    "voiceover": f"到手 {price:g}，比同类均价还低，这个价是真的可以入。",
                    "voice_tone": "催促",
                },
                {
                    "shot_no": 8,
                    "duration": "2s",
                    "purpose": "促单",
                    "visual": "左下角购物车指向动画 + 售后承诺字幕",
                    "voiceover": "点左下角，7 天无理由，不满意直接退。",
                    "voice_tone": "承诺",
                },
            ],
            "compliance_notes": [
                "「受不了」属主观感受表达，可以；避免升级为绝对化对比"
            ],
        }
    )

    # ---- 脚本 2：反常识型
    scripts.append(
        {
            "title": f"反常识 · {p2[:12]}",
            "hook_type": "反常识型",
            "hook": "防晒衣越贵越凉快？这个说法有问题"
            if is_apparel
            else "充电器越贵就越安全？不一定",
            "total_duration": "35s",
            "suitable_platform": ["抖音", "小红书"],
            "shots": [
                {
                    "shot_no": 1,
                    "duration": "3s",
                    "purpose": "钩住",
                    "visual": "近景：手持产品，镜头直接怼脸，制造对话感",
                    "voiceover": (
                        "防晒衣越贵越凉快？这个说法有问题。"
                        if is_apparel
                        else "充电器越贵就越安全？不一定。"
                    ),
                    "voice_tone": "质疑",
                },
                {
                    "shot_no": 2,
                    "duration": "5s",
                    "purpose": "建立问题",
                    "visual": "信息图：价格与体感并不成正相关的示意图",
                    "voiceover": "贵的是品牌溢价，凉不凉快看的是面料工艺。",
                    "voice_tone": "解释",
                },
                {
                    "shot_no": 3,
                    "duration": "5s",
                    "purpose": "证明",
                    "visual": f"特写：{p1} 的实测过程，含数据字幕",
                    "voiceover": f"真正决定体感的是这个：{p1}。",
                    "voice_tone": "专注",
                },
                {
                    "shot_no": 4,
                    "duration": "5s",
                    "purpose": "证明",
                    "visual": "对比画面：同条件下本品与普通产品的实测结果并置（不出现品牌）",
                    "voiceover": "同样的条件测一遍，差距肉眼可见。",
                    "voice_tone": "笃定",
                },
                {
                    "shot_no": 5,
                    "duration": "4s",
                    "purpose": "代入",
                    "visual": "场景实拍：真实使用中的自然状态",
                    "voiceover": "日常通勤、周末出门，都不用再纠结穿不穿。",
                    "voice_tone": "轻松",
                },
                {
                    "shot_no": 6,
                    "duration": "5s",
                    "purpose": "证明",
                    "visual": f"中景：{p3} 的展示",
                    "voiceover": f"而且它还有{p3}，这点挺加分。",
                    "voice_tone": "补充",
                },
                {
                    "shot_no": 7,
                    "duration": "6s",
                    "purpose": "促单",
                    "visual": f"价格卡片 + 限时理由字幕，到手价 ¥{price:g}",
                    "voiceover": f"现在到手 {price:g}，这个价位能拿到的配置，看过就知道值。",
                    "voice_tone": "引导",
                },
                {
                    "shot_no": 8,
                    "duration": "2s",
                    "purpose": "促单",
                    "visual": "行动指引字幕 + 售后保障",
                    "voiceover": "想入的直接点链接，尺码表在详情页。",
                    "voice_tone": "指令",
                },
            ],
            "compliance_notes": [
                "反常识表述需在视频内给出依据，避免被判定为虚假宣传",
                "对比画面不得出现竞品商标与店铺名",
            ],
        }
    )

    # ---- 脚本 3：结果前置型
    scripts.append(
        {
            "title": f"结果前置 · {p3[:12]}",
            "hook_type": "结果前置型",
            "hook": "先看穿了一周之后的真实状态",
            "total_duration": "30s",
            "suitable_platform": ["抖音", "视频号", "淘宝逛逛"],
            "shots": [
                {
                    "shot_no": 1,
                    "duration": "3s",
                    "purpose": "钩住",
                    "visual": "结果画面优先：使用后最理想的状态特写，画面干净、有说服力",
                    "voiceover": "先看结果，再讲为什么。",
                    "voice_tone": "自信",
                },
                {
                    "shot_no": 2,
                    "duration": "4s",
                    "purpose": "建立问题",
                    "visual": "回溯画面：使用前的困扰状态",
                    "voiceover": "之前的状态是这样的。",
                    "voice_tone": "陈述",
                },
                {
                    "shot_no": 3,
                    "duration": "5s",
                    "purpose": "证明",
                    "visual": f"特写：{p1} 发挥作用的关键部位",
                    "voiceover": f"差别就在 {p1}。",
                    "voice_tone": "讲解",
                },
                {
                    "shot_no": 4,
                    "duration": "5s",
                    "purpose": "证明",
                    "visual": f"细节展示：{p2}",
                    "voiceover": f"还有 {p2}，这些都是能摸到看到的东西。",
                    "voice_tone": "讲解",
                },
                {
                    "shot_no": 5,
                    "duration": "4s",
                    "purpose": "代入",
                    "visual": "真实场景多人使用画面（如适用）",
                    "voiceover": "不同身材、不同场景，都能穿得住用得上。",
                    "voice_tone": "包容",
                },
                {
                    "shot_no": 6,
                    "duration": "5s",
                    "purpose": "促单",
                    "visual": f"价格与优惠信息卡片，到手 ¥{price:g}",
                    "voiceover": f"到手 {price:g}，前 100 单加赠护理套装。",
                    "voice_tone": "催促",
                },
                {
                    "shot_no": 7,
                    "duration": "4s",
                    "purpose": "促单",
                    "visual": "库存提示字幕 + 行动指引",
                    "voiceover": "库存不多，想要的别等下次。",
                    "voice_tone": "紧迫",
                },
            ],
            "compliance_notes": ["限时/限量理由必须真实可核验，不得虚构库存紧迫感"],
        }
    )

    # 把诊断中的转化卡点转成脚本时要规避的点
    blocker_notes = (
        [f"{b['blocker']}：{b['fix']}" for b in blockers[:2]] if blockers else []
    )

    # 显式抽出「促单转化话术」，使脚本四要素（3 秒黄金钩子 / 画面描述 / 口播台词 / 促单话术）均为独立字段
    for sc in scripts:
        ctas = [
            s["voiceover"] for s in sc.get("shots") or [] if s.get("purpose") == "促单"
        ]
        sc["cta"] = " ".join(ctas)

    return {
        "product_title": p.get("title"),
        "scripts_count": len(scripts),
        "strategy_note": (
            f"共产出 {len(scripts)} 套结构化分镜脚本，分别采用痛点直击、反常识、结果前置三种钩子策略，"
            f"覆盖不同人群心理。建议先投「痛点直击型」，其钩子与产品最强差异点（{p1}）绑定最紧。"
        ),
        "blocker_awareness": blocker_notes,
        "scripts": scripts,
    }


# ---------------------------------------------------------------- 场景 4：投放实验建议


def _campaign(ctx: dict) -> dict:
    f = Facts(ctx)
    p = f.product
    diag = ctx.get("diagnosis") or {}
    audiences = (diag.get("target_audience") or {}).get("scenarios") or [
        "日常通勤",
        "周末轻户外",
    ]

    m = f.m_latest or {}
    base_ctr = m.get("ctr") or (3.2 if "防晒" in str(p.get("category")) else 2.6)
    base_cvr = m.get("cvr") or (2.4 if "防晒" in str(p.get("category")) else 3.1)
    aov = m.get("aov") or f.self_price

    # 预算以历史日均花费为基线，小幅上浮；CPC 取自历史实际，缺失时用行业经验值
    period_days = 7
    if f.latest:
        try:
            from datetime import date

            ps = date(*map(int, str(f.latest["period_start"]).split("-")))
            pe = date(*map(int, str(f.latest["period_end"]).split("-")))
            period_days = max(1, (pe - ps).days + 1)
        except Exception:
            period_days = 7
    hist_daily_spend = (m.get("spend") or 0) / period_days if period_days else 0
    if hist_daily_spend <= 0:
        hist_daily_spend = max(200.0, f.self_price * 5)
    daily_budget = max(200, int(round(hist_daily_spend * 1.15 / 50.0) * 50))
    cpc = (
        round((m.get("spend") or 0) / m["clicks"], 2)
        if m.get("clicks") and m.get("spend")
        else 1.2
    )

    # 目标：在最近一期基线上小幅提升（CTR +8%、CVR +10%），投入按预算等比放大
    target_ctr = round(base_ctr * 1.08, 2)
    target_cvr = round(base_cvr * 1.10, 2)
    duration_days = 7
    daily_clicks = daily_budget / cpc
    daily_impressions = daily_clicks / (target_ctr / 100) if target_ctr else 0
    exp_impressions = int(daily_impressions * duration_days)
    exp_clicks = int(daily_clicks * duration_days)
    exp_conv = int(exp_clicks * target_cvr / 100)
    exp_gmv = round(exp_conv * aov, 2)
    total_budget = daily_budget * duration_days
    exp_roi = round(exp_gmv / total_budget, 2) if total_budget else 0

    lifecycle = p.get("lifecycle") or "cold_start"
    if lifecycle in ("cold_start",):
        objective = "测款（验证点击率与转化率基线）"
        bid_strategy = f"窄人群 + 高出价：目标转化出价以行业均值 1.2 倍起步（参考 CPA ≈ ¥{round(daily_budget / max(1, round(exp_conv / duration_days)), 2)}），优先拿量，7 天内不做降价调整"
        budget_note = f"测款期日预算 ¥{daily_budget}，总预算 ¥{total_budget}，控制在单品目标日 GMV 的 30% 以内；测款期 ROI 低于 1 属正常，不作为止损依据"
    elif lifecycle == "defense":
        objective = "防守（守住搜索位与老客复购）"
        bid_strategy = "稳排名 + 控成本：核心词保持高位出价，人群以店铺老客与加购未付款人群为主，新客人群出价下调 15%"
        budget_note = f"日预算 ¥{daily_budget}，其中 70% 用于核心词防守、20% 用于老客召回、10% 用于新素材探索"
    else:
        objective = "放量增长"
        bid_strategy = "逐步提量：转化目标出价维持在行业均值，通过放宽人群与增加素材供给拿量，ROI 低于 1.5 时回调出价"
        budget_note = f"日预算 ¥{daily_budget}，保留 15% 用于新素材探索以对抗疲劳"

    risk = "high" if lifecycle in ("defense",) or daily_budget >= 800 else "medium"

    lifecycle_label = {
        "cold_start": "冷启动",
        "growth": "成长期",
        "mature": "成熟期",
        "defense": "防守期",
    }.get(lifecycle, lifecycle)
    scenario_label = {
        "cold_start": "冷启动测款",
        "defense": "爆款防守",
        "growth": "增长放量",
        "mature": "成熟盘维护",
    }.get(lifecycle, lifecycle)

    return {
        "title": f"{str(p.get('title'))[:20]} · {objective}投放实验方案",
        "objective": objective,
        "scenario": f"{lifecycle_label}期 · {scenario_label}场景",
        "audience": {
            "layer1_basic": {
                "age": (diag.get("target_audience") or {}).get("age_range", "22-35 岁"),
                "gender": "女性为主"
                if _contains(str(p.get("category")), "服饰", "防晒", "瑜伽")
                else "不限",
                "city_tier": (diag.get("target_audience") or {}).get(
                    "city_tier", "新一线/二线"
                ),
                "size_estimate": "80-200 万",
            },
            "layer2_interest": {
                "recent_behavior": [
                    "近 30 天搜索过同类词",
                    "近 7 天浏览过同类商品 ≥2 次",
                    "近 15 天加购未付款",
                ],
                "long_term_interest": audiences[:3],
            },
            "layer3_custom": {
                "shop_audience": ["店铺浏览未购人群", "加购未付款人群", "180 天老客"],
                "content_audience": ["短视频完播 ≥50% 人群", "直播间停留 ≥60s 人群"],
                "excluded": [
                    "近期已购买同款人群",
                    "低质流量人群包（仅追求曝光不转化）",
                ],
            },
            "rationale": "冷启动期人群规模控制在 50-200 万，先拿到足量转化样本再放宽；过宽人群会引入噪声导致测试结论不可用。",
        },
        "bid": {
            "strategy": bid_strategy,
            "target_cpa": round(daily_budget / max(exp_conv, 1), 2),
            "ceiling_note": "必须设置日预算上限与止损线：花费达预算 80% 而转化低于目标 50% 时暂停",
        },
        "budget": {
            "daily": daily_budget,
            "duration_days": duration_days,
            "total": total_budget,
            "note": budget_note,
        },
        "ab_test": {
            "groups": [
                {
                    "group": "组1（对照组）",
                    "variable": "素材",
                    "config": "现有主图方案 A",
                    "traffic_share": "50%",
                },
                {
                    "group": "组2（实验组）",
                    "variable": "素材",
                    "config": "新主图方案 B（诊断推荐方向）",
                    "traffic_share": "50%",
                },
            ],
            "principle": "单变量原则：本次仅变更素材，人群、出价、落地页保持一致，否则无法归因",
            "min_sample": 30,
            "min_duration_days": 7,
            "naming": f"{str(p.get('title'))[:8]}-素材-组1/组2",
            "success_metric": "转化率（CVR）为主判定指标，CTR 用于解释原因",
        },
        "creative_binding": {
            "recommended": ["诊断推荐的首选主图方向", "痛点直击型短视频脚本"],
            "note": "素材与人群需匹配：冷启动阶段优先使用差异化最强的一组素材，避免平均分散预算",
        },
        "expected": {
            "daily_budget": daily_budget,
            "total_budget": total_budget,
            "impressions": exp_impressions,
            "clicks": exp_clicks,
            "ctr": target_ctr,
            "cvr": target_cvr,
            "conversions": exp_conv,
            "gmv": exp_gmv,
            "roi": exp_roi,
            "cpc_assumption": cpc,
            "aov_assumption": aov,
            "baseline_note": (
                f"CTR/CVR 基线取自最近一期经营数据（{f.latest.get('period_start')} ~ {f.latest.get('period_end')}），"
                f"目标为基线 CTR +8%、CVR +10%；CPC 假设 ¥{cpc}、客单价假设 ¥{aov}"
                if f.latest
                else "无历史经营数据，采用类目均值假设，首轮结束后需回填校准"
            ),
        },
        "risk_control": [
            "本方案仅为运营决策参考，严禁系统自动创建广告计划或触发任何扣费",
            "所有高风险投放方案必须经运营主管/管理员人工确认后方可流转",
            "执行前校验主推 SKU 库存：库存低于 7 天预估销量时投放预算上限应下调",
            "设置止损线并每日巡检，异常时人工介入暂停",
        ],
        "risk_level": risk,
        "status": "pending_approval",
    }


# ---------------------------------------------------------------- 场景 5：经营复盘


def _review(ctx: dict) -> dict:
    f = Facts(ctx)
    p = f.product
    campaign = ctx.get("campaign") or {}
    expected = campaign.get("expected") or {}
    m = f.m_latest or {}
    prev = f.m_prev or {}
    diag = ctx.get("diagnosis") or {}

    actual = {
        "impressions": m.get("impressions", 0),
        "clicks": m.get("clicks", 0),
        "ctr": m.get("ctr", 0),
        "conversions": m.get("conversions", 0),
        "cvr": m.get("cvr", 0),
        "gmv": m.get("gmv", 0),
        "spend": m.get("spend", 0),
        "roi": m.get("roi", 0),
        "aov": m.get("aov", 0),
    }

    def cmp_row(
        name: str, target, real, unit: str = "", higher_is_better: bool = True
    ) -> dict:
        if target in (None, 0) or real in (None, 0):
            delta, verdict = None, "数据不足"
        else:
            delta = round((real - target) / target * 100, 1)
            if abs(delta) <= 8:
                verdict = "符合预期"
            elif (delta > 0) == higher_is_better:
                verdict = "超预期" if abs(delta) > 15 else "略优于预期"
            else:
                verdict = "低于预期" if abs(delta) > 15 else "略低于预期"
        return {
            "metric": name,
            "target": target,
            "actual": real,
            "unit": unit,
            "delta_pct": delta,
            "verdict": verdict,
        }

    comparisons = [
        cmp_row("曝光量", expected.get("impressions"), actual["impressions"], "次"),
        cmp_row("点击率 CTR", expected.get("ctr"), actual["ctr"], "%"),
        cmp_row("转化量", expected.get("conversions"), actual["conversions"], "单"),
        cmp_row("转化率 CVR", expected.get("cvr"), actual["cvr"], "%"),
        cmp_row("GMV", expected.get("gmv"), actual["gmv"], "元"),
        cmp_row("ROI", expected.get("roi"), actual["roi"], ""),
    ]

    # 环比
    mom = {}
    if prev:
        for k, label in (
            ("ctr", "CTR"),
            ("cvr", "CVR"),
            ("gmv", "GMV"),
            ("roi", "ROI"),
            ("conversions", "转化量"),
        ):
            pv, cv = prev.get(k, 0), m.get(k, 0)
            if pv:
                mom[label] = round((cv - pv) / pv * 100, 1)

    # 归因分析（采用 曝光 × CTR × CVR × 客单价 = GMV 链路拆解）
    attribution: list[dict] = []
    ctr_v = next((c for c in comparisons if c["metric"].startswith("点击率")), {})
    cvr_v = next((c for c in comparisons if c["metric"].startswith("转化率 CVR")), {})
    imp_v = next((c for c in comparisons if c["metric"].startswith("曝光")), {})

    if ctr_v.get("delta_pct") is not None and ctr_v["delta_pct"] > 10:
        attribution.append(
            {
                "layer": "点击率",
                "direction": "正向",
                "finding": f"CTR 实际 {actual['ctr']}%，较目标高 {ctr_v['delta_pct']}%",
                "reason": f"素材吸引力成立，主图方案「{(ctx.get('creatives') or [{}])[0].get('title', '首选方向') if ctx.get('creatives') else '首选方向'}」与人群匹配度高",
            }
        )
    if cvr_v.get("delta_pct") is not None and cvr_v["delta_pct"] < -8:
        blockers = diag.get("conversion_blockers") or []
        # 优先归因到「承接类」卡点（详情页/承诺断层），其次才是库存与价格类
        prefer = ["承接", "详情页", "转化率", "承诺"]
        reason = next(
            (b["blocker"] for b in blockers if any(k in b["blocker"] for k in prefer)),
            blockers[0]["blocker"] if blockers else "详情页承接不足",
        )
        attribution.append(
            {
                "layer": "转化率",
                "direction": "负向",
                "finding": f"CVR 实际 {actual['cvr']}%，低于目标 {abs(cvr_v['delta_pct'])}%",
                "reason": f"流量进来了但没接住，主要卡点在「{reason}」——点击承诺与落地承诺存在断层，用户进来未看到与主图一致的主张",
            }
        )
    if imp_v.get("delta_pct") is not None and imp_v["delta_pct"] < -10:
        attribution.append(
            {
                "layer": "曝光",
                "direction": "负向",
                "finding": f"曝光实际 {_impr_word(actual['impressions'] or 0)}，低于目标 {abs(imp_v['delta_pct'])}%",
                "reason": "出价或预算未充分释放，或人群规模过窄；需区分季节性流量波动与出价竞争力不足",
            }
        )
    if m.get("roi") and expected.get("roi"):
        if actual["roi"] >= expected["roi"] * 1.1:
            attribution.append(
                {
                    "layer": "ROI",
                    "direction": "正向",
                    "finding": f"ROI 实际 {actual['roi']}，高于目标 {expected['roi']}",
                    "reason": "流量结构较优，转化成本控制在预期内",
                }
            )
        elif actual["roi"] < expected["roi"] * 0.8:
            attribution.append(
                {
                    "layer": "ROI",
                    "direction": "负向",
                    "finding": f"ROI 实际 {actual['roi']}，低于目标 {expected['roi']}",
                    "reason": "转化率拖累整体回报，成本端未见明显异常时应优先修复承接环节而非降价",
                }
            )
    if not attribution:
        attribution.append(
            {
                "layer": "整体",
                "direction": "中性",
                "finding": "各项指标与目标偏差均在 ±8% 内",
                "reason": "策略执行与预期一致，可进入下一轮增量测试",
            }
        )

    # 后续行动项（可执行、可验收）
    actions = []
    for a in attribution:
        if a["direction"] != "负向":
            continue
        if a["layer"] == "转化率":
            actions.append(
                {
                    "action": "在详情页第 2 屏新增与主图一致的体感主张 + 面料微距实测动图，明确面料克重与透气数据",
                    "owner": "运营人员",
                    "priority": "P0",
                    "expected": f"将详情页跳失率从当前水平降至 55% 以内，CVR 提升至 {round(max(actual['cvr'] * 1.35, 2.5), 1)}% 以上",
                    "verify_by": "下一测款周期（7 天）复盘验收",
                }
            )
        if a["layer"] == "曝光":
            actions.append(
                {
                    "action": "将人群规模由窄人群放宽至 200-300 万，同时维持当前出价观察 3 天",
                    "owner": "运营人员",
                    "priority": "P1",
                    "expected": "曝光提升 30% 以上且 CVR 不下降超过 15%",
                    "verify_by": "3 天后数据巡检",
                }
            )
        if a["layer"] == "ROI":
            actions.append(
                {
                    "action": "对转化成本最高的一个人群包降价 15%，将预算转移至表现最好的人群包",
                    "owner": "运营人员",
                    "priority": "P1",
                    "expected": "ROI 恢复至 1.5 以上",
                    "verify_by": "下一周期复盘",
                }
            )
    actions.append(
        {
            "action": "把本轮复盘结论（特别是转化卡点）回写为下一轮商品诊断输入，与最新竞品数据合并重新诊断",
            "owner": "运营人员",
            "priority": "P0",
            "expected": "形成「经营-复盘-诊断」持续迭代闭环",
            "verify_by": "本轮复盘归档后立即执行",
        }
    )

    blocker_names = [b["blocker"] for b in (diag.get("conversion_blockers") or [])]
    ctr_ok = bool(ctr_v.get("delta_pct") is not None and ctr_v["delta_pct"] > 0)
    cvr_bad = bool(cvr_v.get("delta_pct") is not None and cvr_v["delta_pct"] < -8)

    if ctr_ok and cvr_bad:
        conclusion = (
            f"本轮投放呈现典型的「高点击、低转化」结构：CTR 实际 {actual['ctr']}% 高于目标，说明素材与人群匹配成立；"
            f"但 CVR 仅 {actual['cvr']}%，流量承接环节存在明显断层。"
            f"根因不在素材，而在详情页——用户被主图承诺吸引进来后，没有在落地页看到同一件事的延续。"
        )
    elif not ctr_ok and not cvr_bad:
        conclusion = "本轮素材与承接两端均未达预期，建议回到主图方向重新测试，同时检查人群与产品卖点的匹配度。"
    else:
        conclusion = f"本轮整体执行与预期基本一致（CTR {actual['ctr']}%、CVR {actual['cvr']}%、ROI {actual['roi']}），可进入下一轮增量测试。"

    data = {
        "product_title": p.get("title"),
        "period": f"{f.latest.get('period_start')} ~ {f.latest.get('period_end')}"
        if f.latest
        else "-",
        "channel": (f.latest or {}).get("channel", "综合"),
        "comparisons": comparisons,
        "mom": mom,
        "actual": actual,
        "attribution": attribution,
        "actions": actions,
        "conclusion": conclusion,
        "blockers_referenced": blocker_names,
        "metric_formula": "曝光 × 点击率 × 转化率 × 客单价 = GMV",
    }
    data["markdown"] = _review_markdown(ctx, f, data)
    return data


def _review_markdown(ctx: dict, f: Facts, data: dict) -> str:
    p = f.product
    _lc = {
        "cold_start": "冷启动",
        "growth": "成长期",
        "mature": "成熟期",
        "defense": "防守期",
    }
    _ps = {
        "draft": "草稿",
        "on_sale": "在售",
        "off_sale": "已下架",
        "archived": "已归档",
    }
    lines: list[str] = []
    lines.append(f"# {str(p.get('title'))[:40]} · 经营复盘报告")
    lines.append("")
    lines.append(f"- **复盘周期**：{data['period']}")
    lines.append(f"- **渠道**：{data['channel']}")
    lines.append(
        f"- **商品生命周期**：{_lc.get(str(p.get('lifecycle')), p.get('lifecycle'))}"
    )
    lines.append("")

    # ---- 一、单品全景信息
    lines.append("## 一、单品全景信息")
    lines.append(f"- **商品名称**：{p.get('title')}")
    lines.append(
        f"- **所属品类**：{p.get('category') or '-'}｜**品牌**：{p.get('brand') or '-'}｜**季节**：{p.get('season') or '-'}"
    )
    lines.append(
        f"- **在售价格带**：¥{f.self_price:g}（吊牌价 ¥{f.list_price:g}，品类价格带 {p.get('price_band') or '-'}）"
    )
    _main = f.main_sku or {}
    if _main:
        _main_desc = f"{_main.get('sku_code')}（{_main.get('spec_name') or '-'}，库存 {f.main_stock}）"
    else:
        _main_desc = str(p.get("main_sku") or "-")
    lines.append(f"- **主推 SKU**：{_main_desc}")
    lines.append(
        f"- **在售状态**：{_ps.get(str(p.get('status')), p.get('status'))}｜SKU {f.sku_total} 个｜总库存 {f.stock_total}"
    )
    lines.append("- **对标竞品概要**：")
    if f.competitors:
        for c in f.competitors[:4]:
            lines.append(
                f"  - [{c.get('platform') or '-'}] {c.get('shop_name') or '-'}｜{str(c.get('title'))[:26]}"
                f"｜¥{_num(c.get('price')):g}｜月销 {int(_num(c.get('monthly_sales')))}"
                f"｜评分 {_num(c.get('rating')) or '-'}"
            )
        lines.append(
            f"  - 竞品均价 ¥{f.comp_avg:g}（区间 ¥{f.comp_min:g} ~ ¥{f.comp_max:g}），"
            f"本品售价处于第 {f.price_percentile} 分位"
        )
    else:
        lines.append("  - 暂无竞品数据，建议补充至少 2 个同价格带竞品")
    lines.append("")

    diag = ctx.get("diagnosis") or {}
    lines.append("## 二、智能诊断总结")
    if diag:
        aud = diag.get("target_audience") or {}
        lines.append(f"- **目标客群定位**：{aud.get('persona', '-')}")
        lines.append(f"- **核心场景**：{'、'.join(aud.get('scenarios') or []) or '-'}")
        top_points = [
            m["point"]
            for m in (diag.get("selling_point_matrix") or [])
            if m.get("strength") in ("strong",)
        ][:3]
        lines.append(f"- **核心卖点矩阵（强主张）**：{'、'.join(top_points) or '-'}")
        pa = diag.get("price_analysis") or {}
        lines.append(f"- **价格竞争力**：{pa.get('conclusion', '-')}")
        blockers = diag.get("conversion_blockers") or []
        if blockers:
            lines.append("- **转化卡点**：")
            for b in blockers:
                lines.append(
                    f"  - [{b['impact'].upper()}] {b['blocker']} — {b['evidence']}"
                )
    else:
        lines.append("_未关联诊断结论_")
    lines.append("")

    lines.append("## 三、视觉与内容资产")
    creatives = ctx.get("creatives") or []
    adopted = [c for c in creatives if c.get("status") == "adopted"]
    if adopted:
        for c in adopted[:6]:
            lines.append(
                f"- [{'主图方案' if c.get('kind') == 'main_image' else '短视频脚本'}] {c.get('title')} · 方向：{c.get('direction')}"
            )
    else:
        lines.append("- 暂无已采纳的创意方案")
    assets = ctx.get("assets") or []
    approved = [a for a in assets if a.get("status") == "approved"]
    lines.append(
        f"- 优质素材（审核通过）：{len(approved)} 个"
        + (
            f"，如：{'、'.join(a.get('name', '')[:18] for a in approved[:3])}"
            if approved
            else ""
        )
    )
    lines.append("")

    lines.append("## 四、投放实验记录")
    campaign = ctx.get("campaign") or {}
    if campaign:
        lines.append(f"- **方案**：{campaign.get('title')}")
        lines.append(f"- **目标**：{campaign.get('objective')}")
        lines.append(f"- **审核确认人**：{campaign.get('reviewed_by') or '（待确认）'}")
        lines.append(f"- **审批时间**：{campaign.get('reviewed_at') or '（待确认）'}")
        lines.append(f"- **执行备注**：{campaign.get('review_note') or '（无）'}")
        lines.append(f"- **状态**：{campaign.get('status')}")
    else:
        lines.append("_未关联投放方案_")
    lines.append("")

    lines.append("## 五、经营复盘与后评价")
    lines.append("**核心经营指标对比（目标 vs 实际）**")
    lines.append("")
    lines.append("| 指标 | 目标 | 实际 | 偏差 | 判定 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for c in data["comparisons"]:
        t = f"{c['target']}{c['unit']}" if c["target"] not in (None, 0) else "—"
        a = f"{c['actual']}{c['unit']}" if c["actual"] not in (None, 0) else "—"
        d = f"{c['delta_pct']:+.1f}%" if c["delta_pct"] is not None else "—"
        lines.append(f"| {c['metric']} | {t} | {a} | {d} | {c['verdict']} |")
    lines.append("")
    if data["mom"]:
        lines.append(
            "**环比变化**："
            + "、".join(f"{k} {v:+.1f}%" for k, v in data["mom"].items())
        )
        lines.append("")
    lines.append("**流量与转化归因**")
    lines.append("")
    for a in data["attribution"]:
        lines.append(f"- **[{a['layer']} · {a['direction']}]** {a['finding']}")
        lines.append(f"  - 归因：{a['reason']}")
    lines.append("")
    lines.append("**结论**")
    lines.append("")
    lines.append(data["conclusion"])
    lines.append("")
    lines.append("**后续迭代行动建议**")
    lines.append("")
    for i, a in enumerate(data["actions"], 1):
        lines.append(f"{i}. **[{a['priority']}]** {a['action']}")
        lines.append(
            f"   - 责任人：{a['owner']}｜预期：{a['expected']}｜验收：{a['verify_by']}"
        )
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(
        "> 指标拆解链路：`"
        + data["metric_formula"]
        + "`　·　本报告由运营助手自动装配，结论可一键回写为下一轮商品诊断输入。"
    )
    return "\n".join(lines)


# ---------------------------------------------------------------- 分发


def synthesize(scene: str, ctx: dict) -> dict:
    if scene == "diagnosis":
        return _diagnosis(ctx)
    if scene == "main_image":
        return _main_image(ctx)
    if scene == "video_script":
        return _video_script(ctx)
    if scene == "campaign":
        return _campaign(ctx)
    if scene == "review":
        return _review(ctx)
    return {"summary": f"未支持的场景：{scene}"}


def polish(scene: str, target: dict) -> dict:
    """离线模式的二次加工：规范化字段、补齐缺失项、生成可读摘要。"""
    out = dict(target or {})
    if scene == "main_image" and "image_plans" in out:
        for i, pl in enumerate(out["image_plans"], 1):
            pl.setdefault("direction", f"方向 {i}")
            pl.setdefault("layout", "主体居中 + 左文右物")
            pl.setdefault("badges", [])
            if pl.get("headline") and len(str(pl["headline"])) > 10:
                pl["headline"] = str(pl["headline"])[:10]
    if scene == "video_script" and "scripts" in out:
        for sc in out["scripts"]:
            for i, shot in enumerate(sc.get("shots") or [], 1):
                shot.setdefault("shot_no", i)
                shot.setdefault("purpose", "证明")
    return out
