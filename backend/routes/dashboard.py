"""运营大盘与店铺概览接口。"""

from __future__ import annotations

import time

from .. import db
from ..utils import metrics
from ..webframework import ok


def _shop_metrics(shop_id: int) -> dict:
    row = (
        db.query_one(
            "SELECT COUNT(*) AS product_count,"
            " SUM(CASE WHEN status='on_sale' THEN 1 ELSE 0 END) AS on_sale_count"
            " FROM products WHERE shop_id=?",
            (shop_id,),
        )
        or {}
    )
    m = (
        db.query_one(
            "SELECT IFNULL(SUM(impressions),0) AS impressions, IFNULL(SUM(clicks),0) AS clicks,"
            " IFNULL(SUM(conversions),0) AS conversions, IFNULL(SUM(gmv),0) AS gmv, IFNULL(SUM(spend),0) AS spend"
            " FROM metrics WHERE product_id IN (SELECT id FROM products WHERE shop_id=?)"
            " AND period_start >= date('now','-30 day')",
            (shop_id,),
        )
        or {}
    )
    imp = m.get("impressions", 0) or 0
    clk = m.get("clicks", 0) or 0
    conv = m.get("conversions", 0) or 0
    spend = m.get("spend", 0) or 0
    gmv = m.get("gmv", 0) or 0
    warn = (
        db.query_one(
            "SELECT COUNT(*) AS c FROM skus s JOIN products p ON p.id=s.product_id"
            " WHERE p.shop_id=? AND s.stock < s.safety_stock",
            (shop_id,),
        )
        or {}
    )
    return {
        "product_count": row.get("product_count", 0),
        "on_sale_count": row.get("on_sale_count", 0) or 0,
        "impressions": int(imp),
        "clicks": int(clk),
        "conversions": int(conv),
        "gmv": round(gmv, 2),
        "spend": round(spend, 2),
        "ctr": metrics.pct(clk, imp),
        "cvr": metrics.pct(conv, clk),
        "roi": metrics.ratio(gmv, spend),
        "stock_warning_count": warn.get("c", 0),
    }


def register(app) -> None:
    @app.route("GET", "/api/dashboard/overview")
    def overview(req):
        shops = db.query("SELECT * FROM shops ORDER BY id")
        shop_cards = []
        for s in shops:
            shop_cards.append({**s, "metrics": _shop_metrics(s["id"])})

        total_products = db.query_one("SELECT COUNT(*) AS c FROM products")["c"]
        on_sale = db.query_one(
            "SELECT COUNT(*) AS c FROM products WHERE status='on_sale'"
        )["c"]
        sku_stat = (
            db.query_one(
                "SELECT COUNT(*) AS total,"
                " SUM(CASE WHEN stock<=0 THEN 1 ELSE 0 END) AS out_of_stock,"
                " SUM(CASE WHEN stock>0 AND stock<safety_stock THEN 1 ELSE 0 END) AS low_stock"
                " FROM skus"
            )
            or {}
        )
        sold_sku = (
            db.query_one(
                "SELECT COUNT(DISTINCT product_id) AS c FROM metrics WHERE conversions>0"
            )
            or {}
        )

        m30 = (
            db.query_one(
                "SELECT IFNULL(SUM(impressions),0) AS impressions, IFNULL(SUM(clicks),0) AS clicks,"
                " IFNULL(SUM(conversions),0) AS conversions, IFNULL(SUM(gmv),0) AS gmv, IFNULL(SUM(spend),0) AS spend"
                " FROM metrics WHERE period_start >= date('now','-30 day')"
            )
            or {}
        )
        imp = m30.get("impressions") or 0
        clk = m30.get("clicks") or 0
        conv = m30.get("conversions") or 0
        spend = m30.get("spend") or 0
        gmv = m30.get("gmv") or 0

        # 指标走势（按周期聚合）
        trend_rows = db.query(
            "SELECT period_start AS period, IFNULL(SUM(gmv),0) AS gmv, IFNULL(SUM(impressions),0) AS impressions,"
            " IFNULL(SUM(clicks),0) AS clicks, IFNULL(SUM(conversions),0) AS conversions,"
            " IFNULL(SUM(spend),0) AS spend"
            " FROM metrics GROUP BY period_start ORDER BY period_start"
        )
        trend = []
        for r in trend_rows:
            trend.append(
                {
                    "period": r["period"],
                    "gmv": round(r["gmv"], 2),
                    "impressions": int(r["impressions"]),
                    "ctr": metrics.pct(r["clicks"], r["impressions"]),
                    "cvr": metrics.pct(r["conversions"], r["clicks"]),
                    "roi": metrics.ratio(r["gmv"], r["spend"]),
                }
            )

        warnings = db.query(
            "SELECT s.id, s.sku_code, s.spec_value, s.stock, s.safety_stock, p.id AS product_id, p.title"
            " FROM skus s JOIN products p ON p.id=s.product_id"
            " WHERE s.stock < s.safety_stock ORDER BY (s.stock * 1.0 / NULLIF(s.safety_stock,0)) ASC LIMIT 12"
        )

        pipeline = {}
        for t in (
            "diagnoses",
            "creatives",
            "gen_tasks",
            "assets",
            "campaigns",
            "reviews",
        ):
            pipeline[t] = db.query_one(f"SELECT COUNT(*) AS c FROM {t}")["c"]

        return ok(
            {
                "shops": shop_cards,
                "kpi": {
                    "product_count": total_products,
                    "on_sale_count": on_sale,
                    "on_sale_rate": round(on_sale / total_products * 100, 1)
                    if total_products
                    else 0,
                    "sku_total": sku_stat.get("total", 0),
                    "sku_out_of_stock": sku_stat.get("out_of_stock", 0) or 0,
                    "sku_low_stock": sku_stat.get("low_stock", 0) or 0,
                    "sold_product_count": sold_sku.get("c", 0),
                    "gmv_30d": round(gmv, 2),
                    "impressions_30d": int(imp),
                    "ctr_30d": metrics.pct(clk, imp),
                    "cvr_30d": metrics.pct(conv, clk),
                    "roi_30d": metrics.ratio(gmv, spend),
                },
                "trend": trend,
                "stock_warnings": warnings,
                "pipeline": pipeline,
                "server_time": db.now(),
            }
        )

    @app.route("GET", "/api/products")
    def list_products(req):
        keyword = req.q("keyword").strip()
        shop_id = req.q("shop_id")
        lifecycle = req.q("lifecycle")
        status = req.q("status")
        sql = (
            "SELECT p.*, s.name AS shop_name, s.platform,"
            " (SELECT COUNT(*) FROM skus k WHERE k.product_id=p.id) AS sku_count,"
            " (SELECT IFNULL(SUM(k.stock),0) FROM skus k WHERE k.product_id=p.id) AS stock_total,"
            " (SELECT COUNT(*) FROM competitors c WHERE c.product_id=p.id) AS competitor_count,"
            " (SELECT COUNT(*) FROM diagnoses d WHERE d.product_id=p.id) AS diagnosis_count,"
            " (SELECT COUNT(*) FROM assets a WHERE a.product_id=p.id) AS asset_count,"
            " (SELECT MAX(period_start) FROM metrics m WHERE m.product_id=p.id) AS last_metric_period"
            " FROM products p JOIN shops s ON s.id=p.shop_id WHERE 1=1"
        )
        params: list = []
        if keyword:
            sql += " AND (p.title LIKE ? OR p.main_sku LIKE ? OR p.category LIKE ?)"
            params += [f"%{keyword}%"] * 3
        if shop_id:
            sql += " AND p.shop_id=?"
            params.append(shop_id)
        if lifecycle:
            sql += " AND p.lifecycle=?"
            params.append(lifecycle)
        if status:
            sql += " AND p.status=?"
            params.append(status)
        sql += " ORDER BY p.id DESC"
        rows = db.query(sql, params)
        for r in rows:
            r["selling_points"] = db.jload(r.get("selling_points"), [])
            r["tags"] = db.jload(r.get("tags"), [])
            agg = (
                db.query_one(
                    "SELECT IFNULL(SUM(gmv),0) AS gmv, IFNULL(SUM(impressions),0) AS impressions,"
                    " IFNULL(SUM(clicks),0) AS clicks, IFNULL(SUM(conversions),0) AS conversions"
                    " FROM metrics WHERE product_id=? AND period_start >= date('now','-30 day')",
                    (r["id"],),
                )
                or {}
            )
            r["gmv_30d"] = round(agg.get("gmv") or 0, 2)
            r["ctr_30d"] = round(
                (agg.get("clicks") or 0) / (agg.get("impressions") or 1) * 100, 2
            )
            r["cvr_30d"] = round(
                (agg.get("conversions") or 0) / (agg.get("clicks") or 1) * 100, 2
            )
        return ok(rows)

    @app.route("GET", "/api/meta/options")
    def options(req):
        return ok(
            {
                "platforms": ["天猫", "抖音", "京东", "拼多多", "淘宝", "小红书"],
                "lifecycles": [
                    {"value": "cold_start", "label": "冷启动"},
                    {"value": "growth", "label": "成长期"},
                    {"value": "mature", "label": "成熟期"},
                    {"value": "defense", "label": "防守期"},
                ],
                "product_status": [
                    {"value": "draft", "label": "草稿"},
                    {"value": "on_sale", "label": "在售"},
                    {"value": "off_sale", "label": "下架"},
                    {"value": "archived", "label": "归档"},
                ],
                "roles": [
                    {"value": "operator", "label": "运营人员"},
                    {"value": "supervisor", "label": "运营主管"},
                    {"value": "admin", "label": "管理员"},
                ],
                "price_bands": [
                    "0-50",
                    "50-100",
                    "100-200",
                    "200-300",
                    "300-500",
                    "500+",
                ],
                "server_time": db.now(),
                "uptime_sec": int(time.time() - app.started_at),
            }
        )
