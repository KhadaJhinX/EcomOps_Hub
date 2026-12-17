"""店铺、商品、SKU、竞品管理接口。"""

from __future__ import annotations

import re

from .. import db
from ..config import FORBIDDEN_CREDENTIAL_KEYS
from ..webframework import HTTPError, ok

_VALID_PLATFORM = {"天猫", "抖音", "京东", "拼多多", "淘宝", "小红书", "快手", "其他"}


def _product_or_404(pid: int) -> dict:
    row = db.query_one("SELECT * FROM products WHERE id=?", (pid,))
    if not row:
        raise HTTPError(404, f"商品不存在：{pid}", "not_found")
    return row


def _guard_credential(payload: dict) -> None:
    """合规：禁止写入明文密码 / Cookie / Token 等敏感凭据。"""

    def scan(node, path=""):
        if isinstance(node, dict):
            for k, v in node.items():
                low = str(k).lower()
                if low in FORBIDDEN_CREDENTIAL_KEYS or any(
                    x in low for x in ("password", "cookie", "secret", "token")
                ):
                    raise HTTPError(
                        400,
                        f"合规拒绝：字段「{path}{k}」疑似明文凭据。平台账号仅允许保存脱敏接入标识与密钥引用（vault://…）",
                        "credential_forbidden",
                    )
                scan(v, f"{path}{k}.")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                scan(v, f"{path}[{i}].")

    scan(payload)


def _insert_sku(pid: int, s: dict, actor: str) -> int:
    code = (s.get("sku_code") or "").strip()
    if not code:
        raise HTTPError(400, "SKU 编码不能为空", "invalid_field")
    if db.query_one("SELECT id FROM skus WHERE sku_code=?", (code,)):
        raise HTTPError(400, f"SKU 编码已存在：{code}", "duplicate_sku")
    stock = int(s.get("stock") or 0)
    if stock < 0:
        raise HTTPError(400, f"SKU {code} 库存不能为负", "invalid_field")
    price = float(s.get("price") or 0)
    sid = db.execute(
        "INSERT INTO skus(product_id, sku_code, spec_name, spec_value, price, stock, safety_stock, status,"
        " created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (
            pid,
            code,
            s.get("spec_name", "规格"),
            s.get("spec_value", ""),
            price,
            stock,
            int(s.get("safety_stock") or 10),
            s.get("status", "on_sale"),
            db.now(),
        ),
    )
    db.execute(
        "INSERT INTO stock_logs(sku_id, product_id, change_qty, after_stock, reason, operator, created_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (sid, pid, stock, stock, "建档新增", actor, db.now()),
    )
    # 新规格默认在商品所属店铺所在平台建一条映射（状态 pending，等运营确认后再同步）。
    # 否则映射表会比规格表少一行，前端分组时该规格会"消失"，属于静默数据不一致。
    _ensure_default_map(pid, sid, code, price, stock)
    return sid


def _ensure_default_map(
    pid: int, sid: int, code: str, price: float, stock: int
) -> None:
    """为规格补齐所属店铺平台的默认映射（已存在则不动，避免覆盖运营手工改过的价格）。"""
    shop = db.query_one(
        "SELECT s.platform FROM shops s JOIN products p ON p.shop_id=s.id WHERE p.id=?",
        (pid,),
    )
    platform = (shop or {}).get("platform") or ""
    if not platform:
        return
    if db.query_one(
        "SELECT id FROM sku_platform_map WHERE sku_id=? AND platform=?", (sid, platform)
    ):
        return
    db.execute(
        "INSERT INTO sku_platform_map(sku_id, product_id, platform, platform_sku_code, platform_price,"
        " platform_stock, sync_status, last_sync_at, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (sid, pid, platform, code, price, stock, "pending", None, db.now()),
    )


def _sku_map_groups(pid: int) -> dict:
    """按平台分组的多平台规格映射视图。"""
    rows = db.query(
        "SELECT m.*, k.sku_code, k.spec_name, k.spec_value, k.price AS base_price,"
        " k.stock AS base_stock, k.safety_stock FROM sku_platform_map m"
        " JOIN skus k ON k.id=m.sku_id WHERE m.product_id=? ORDER BY m.platform, m.id",
        (pid,),
    )
    groups: dict[str, list[dict]] = {}
    for r in rows:
        r["price_diff"] = round(r["platform_price"] - (r["base_price"] or 0), 2)
        r["stock_warning"] = (
            "out_of_stock"
            if r["platform_stock"] <= 0
            else ("low" if r["platform_stock"] < (r["safety_stock"] or 10) else "ok")
        )
        groups.setdefault(r["platform"], []).append(r)
    order = ["天猫", "抖音", "京东", "拼多多", "淘宝", "小红书", "快手", "其他"]
    platforms = sorted(
        groups.keys(), key=lambda p: (order.index(p) if p in order else 99, p)
    )
    return {
        "platforms": platforms,
        "groups": groups,
        "stats": {
            "platform_count": len(platforms),
            "mapping_count": len(rows),
            "sku_count": len({r["sku_id"] for r in rows}),
            "synced": sum(1 for r in rows if r["sync_status"] == "synced"),
            "pending": sum(1 for r in rows if r["sync_status"] == "pending"),
            "failed": sum(1 for r in rows if r["sync_status"] == "failed"),
            "offline": sum(1 for r in rows if r["sync_status"] == "offline"),
        },
    }


def register(app) -> None:
    """按子域分组注册路由。

    拆分动机：单个 register() 闭包一度长到 400+ 行，路由、校验、领域逻辑糊在一处，
    既难以按域阅读，也无法单独定位某条路由的注册顺序。这里只做「分组 + 顺序调度」，
    各分组仍是普通函数，行为与拆分前完全一致。
    """
    _register_shops(app)
    _register_products(app)
    _register_sku(app)
    _register_competitors(app)
    _register_timeline(app)


def _register_shops(app) -> None:
    # ---------------------------------------------------------- 店铺
    @app.route("GET", "/api/shops")
    def list_shops(req):
        return ok(db.query("SELECT * FROM shops ORDER BY id"))

    @app.route("POST", "/api/shops")
    def create_shop(req):
        req.require_role("admin", "supervisor")
        body = req.json({})
        _guard_credential(body)
        name = (body.get("name") or "").strip()
        platform = (body.get("platform") or "").strip()
        if not name:
            raise HTTPError(400, "店铺名称不能为空", "invalid_field")
        if platform not in _VALID_PLATFORM:
            raise HTTPError(
                400, f"平台不合法，可选：{'/'.join(_VALID_PLATFORM)}", "invalid_field"
            )
        seller_id = (body.get("seller_id") or "").strip()
        if seller_id and not re.search(r"\*{2,}", seller_id):
            # 强制脱敏：未脱敏的标识自动打码，避免明文商户号落库
            seller_id = (
                seller_id[:4] + "****" + seller_id[-4:]
                if len(seller_id) > 8
                else "****"
            )
        sid = db.execute(
            "INSERT INTO shops(name, platform, seller_id, category_focus, auth_status, auth_scope, created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (
                name,
                platform,
                seller_id or f"{platform.lower()}_****0000",
                body.get("category_focus", ""),
                body.get("auth_status", "pending"),
                body.get("auth_scope", ""),
                db.now(),
            ),
        )
        db.audit(
            req.actor,
            req.role,
            "create_shop",
            "shop",
            sid,
            {"name": name, "platform": platform},
        )
        return ok(
            db.query_one("SELECT * FROM shops WHERE id=?", (sid,)), msg="店铺创建成功"
        )

    @app.route("PUT", "/api/shops/{sid}")
    def update_shop(req):
        req.require_role("admin", "supervisor")
        sid = int(req.params["sid"])
        if not db.query_one("SELECT id FROM shops WHERE id=?", (sid,)):
            raise HTTPError(404, "店铺不存在", "not_found")
        body = req.json({})
        _guard_credential(body)
        allowed = (
            "name",
            "platform",
            "seller_id",
            "category_focus",
            "auth_status",
            "auth_scope",
        )
        sets, params = [], []
        for k in allowed:
            if k in body:
                sets.append(f"{k}=?")
                params.append(body[k])
        if not sets:
            raise HTTPError(400, "没有可更新的字段", "invalid_field")
        params.append(sid)
        db.execute(f"UPDATE shops SET {', '.join(sets)} WHERE id=?", params)
        db.audit(
            req.actor,
            req.role,
            "update_shop",
            "shop",
            sid,
            {k: body[k] for k in allowed if k in body},
        )
        return ok(
            db.query_one("SELECT * FROM shops WHERE id=?", (sid,)), msg="店铺信息已更新"
        )


def _register_products(app) -> None:
    # ---------------------------------------------------------- 商品
    @app.route("GET", "/api/products/{pid}")
    def product_detail(req):
        pid = int(req.params["pid"])
        p = _product_or_404(pid)
        p["selling_points"] = db.jload(p.get("selling_points"), [])
        p["tags"] = db.jload(p.get("tags"), [])
        shop = db.query_one("SELECT * FROM shops WHERE id=?", (p["shop_id"],))
        skus = db.query("SELECT * FROM skus WHERE product_id=? ORDER BY id", (pid,))
        for s in skus:
            s["warning"] = (
                "out_of_stock"
                if s["stock"] <= 0
                else ("low" if s["stock"] < s["safety_stock"] else "ok")
            )
        competitors = db.query(
            "SELECT * FROM competitors WHERE product_id=? ORDER BY price", (pid,)
        )
        for c in competitors:
            c["params_json"] = db.jload(c.get("params_json"), {})
            c["selling_points"] = db.jload(c.get("selling_points"), [])
            c["weak_points"] = db.jload(c.get("weak_points"), [])
        metrics = db.query(
            "SELECT * FROM metrics WHERE product_id=? ORDER BY period_start", (pid,)
        )
        for m in metrics:
            m["ctr"] = (
                round(m["clicks"] / m["impressions"] * 100, 2)
                if m.get("impressions")
                else 0
            )
            m["cvr"] = (
                round(m["conversions"] / m["clicks"] * 100, 2) if m.get("clicks") else 0
            )
            m["roi"] = round(m["gmv"] / m["spend"], 2) if m.get("spend") else 0
        diag_count = db.query_one(
            "SELECT COUNT(*) AS c FROM diagnoses WHERE product_id=?", (pid,)
        )["c"]
        return ok(
            {
                "product": p,
                "shop": shop,
                "skus": skus,
                "sku_map": _sku_map_groups(pid),
                "competitors": competitors,
                "metrics": metrics,
                "counters": {
                    "diagnoses": diag_count,
                    "creatives": db.query_one(
                        "SELECT COUNT(*) AS c FROM creatives WHERE product_id=?", (pid,)
                    )["c"],
                    "tasks": db.query_one(
                        "SELECT COUNT(*) AS c FROM gen_tasks WHERE product_id=?", (pid,)
                    )["c"],
                    "assets": db.query_one(
                        "SELECT COUNT(*) AS c FROM assets WHERE product_id=?", (pid,)
                    )["c"],
                    "campaigns": db.query_one(
                        "SELECT COUNT(*) AS c FROM campaigns WHERE product_id=?", (pid,)
                    )["c"],
                    "reviews": db.query_one(
                        "SELECT COUNT(*) AS c FROM reviews WHERE product_id=?", (pid,)
                    )["c"],
                },
            }
        )

    @app.route("POST", "/api/products")
    def create_product(req):
        body = req.json({})
        title = (body.get("title") or "").strip()
        if not title:
            raise HTTPError(400, "商品标题不能为空", "invalid_field")
        shop_id = body.get("shop_id")
        if not shop_id or not db.query_one(
            "SELECT id FROM shops WHERE id=?", (shop_id,)
        ):
            raise HTTPError(400, "请选择有效的所属店铺", "invalid_field")
        points = body.get("selling_points") or []
        if isinstance(points, str):
            points = [p.strip() for p in re.split(r"[,，;；\n]", points) if p.strip()]
        pid = db.execute(
            "INSERT INTO products(shop_id, title, category, brand, season, list_price, sell_price, cost_price,"
            " price_band, main_sku, status, lifecycle, selling_points, target_audience, description, cover_url,"
            " tags, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                shop_id,
                title,
                body.get("category", ""),
                body.get("brand", ""),
                body.get("season", ""),
                float(body.get("list_price") or 0),
                float(body.get("sell_price") or 0),
                float(body.get("cost_price") or 0),
                body.get("price_band", ""),
                body.get("main_sku", ""),
                body.get("status", "draft"),
                body.get("lifecycle", "cold_start"),
                db.jdump(points),
                body.get("target_audience", ""),
                body.get("description", ""),
                body.get("cover_url", ""),
                db.jdump(body.get("tags") or []),
                db.now(),
                db.now(),
            ),
        )
        sku_rows = body.get("skus") or []
        for s in sku_rows:
            _insert_sku(pid, s, req.actor)
        db.audit(
            req.actor,
            req.role,
            "create_product",
            "product",
            pid,
            {"title": title, "skus": len(sku_rows)},
        )
        return ok({"id": pid}, msg="商品建档成功")

    @app.route("PUT", "/api/products/{pid}")
    def update_product(req):
        pid = int(req.params["pid"])
        _product_or_404(pid)
        body = req.json({})
        allowed = (
            "title",
            "category",
            "brand",
            "season",
            "list_price",
            "sell_price",
            "cost_price",
            "price_band",
            "main_sku",
            "status",
            "lifecycle",
            "target_audience",
            "description",
            "cover_url",
        )
        sets, params = [], []
        for k in allowed:
            if k in body:
                sets.append(f"{k}=?")
                params.append(body[k])
        if "selling_points" in body:
            pts = body["selling_points"]
            if isinstance(pts, str):
                pts = [p.strip() for p in re.split(r"[,，;；\n]", pts) if p.strip()]
            sets.append("selling_points=?")
            params.append(db.jdump(pts))
        if "tags" in body:
            sets.append("tags=?")
            params.append(db.jdump(body["tags"]))
        if not sets:
            raise HTTPError(400, "没有可更新的字段", "invalid_field")
        sets.append("updated_at=?")
        params.append(db.now())
        params.append(pid)
        db.execute(f"UPDATE products SET {', '.join(sets)} WHERE id=?", params)
        db.audit(
            req.actor,
            req.role,
            "update_product",
            "product",
            pid,
            {k: body[k] for k in allowed if k in body},
        )
        return ok({"id": pid}, msg="商品信息已保存")

    @app.route("DELETE", "/api/products/{pid}")
    def delete_product(req):
        req.require_role("admin", "supervisor")
        pid = int(req.params["pid"])
        _product_or_404(pid)
        db.execute("DELETE FROM products WHERE id=?", (pid,))
        db.audit(req.actor, req.role, "delete_product", "product", pid, {})
        return ok({"id": pid}, msg="商品已删除")


def _register_sku(app) -> None:
    # ---------------------------------------------------------- SKU 与库存
    @app.route("GET", "/api/products/{pid}/skus")
    def list_skus(req):
        pid = int(req.params["pid"])
        rows = db.query("SELECT * FROM skus WHERE product_id=? ORDER BY id", (pid,))
        for r in rows:
            r["warning"] = (
                "out_of_stock"
                if r["stock"] <= 0
                else ("low" if r["stock"] < r["safety_stock"] else "ok")
            )
        return ok(rows)

    @app.route("GET", "/api/products/{pid}/sku-map")
    def list_sku_map(req):
        """多平台规格映射：同一规格在天猫/抖音/京东各自的编码、售价、库存与同步状态。"""
        pid = int(req.params["pid"])
        _product_or_404(pid)
        return ok(_sku_map_groups(pid))

    @app.route("POST", "/api/products/{pid}/sku-map")
    def upsert_sku_map(req):
        """新增或覆盖一条规格—平台映射（同一规格同一平台唯一）。"""
        pid = int(req.params["pid"])
        _product_or_404(pid)
        b = req.json({})
        sku_id = b.get("sku_id")
        platform = (b.get("platform") or "").strip()
        code = (b.get("platform_sku_code") or "").strip()
        if not sku_id or not db.query_one(
            "SELECT id FROM skus WHERE id=? AND product_id=?", (sku_id, pid)
        ):
            raise HTTPError(400, "请选择该商品下的有效规格", "invalid_field")
        if platform not in _VALID_PLATFORM:
            raise HTTPError(
                400, f"平台不合法，可选：{'/'.join(_VALID_PLATFORM)}", "invalid_field"
            )
        if not code:
            raise HTTPError(400, "平台侧商品编码不能为空", "invalid_field")
        if int(b.get("platform_stock") or 0) < 0:
            raise HTTPError(400, "平台库存不能为负", "invalid_field")
        exists = db.query_one(
            "SELECT id FROM sku_platform_map WHERE sku_id=? AND platform=?",
            (sku_id, platform),
        )
        if exists:
            db.execute(
                "UPDATE sku_platform_map SET platform_sku_code=?, platform_price=?, platform_stock=?,"
                " sync_status=?, last_sync_at=? WHERE id=?",
                (
                    code,
                    float(b.get("platform_price") or 0),
                    int(b.get("platform_stock") or 0),
                    b.get("sync_status", "pending"),
                    db.now() if b.get("sync_status") == "synced" else None,
                    exists["id"],
                ),
            )
            mid = exists["id"]
            action = "update_sku_map"
        else:
            mid = db.execute(
                "INSERT INTO sku_platform_map(sku_id, product_id, platform, platform_sku_code,"
                " platform_price, platform_stock, sync_status, last_sync_at, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    sku_id,
                    pid,
                    platform,
                    code,
                    float(b.get("platform_price") or 0),
                    int(b.get("platform_stock") or 0),
                    b.get("sync_status", "pending"),
                    db.now() if b.get("sync_status") == "synced" else None,
                    db.now(),
                ),
            )
            action = "create_sku_map"
        db.audit(
            req.actor,
            req.role,
            action,
            "sku_map",
            mid,
            {"sku_id": sku_id, "platform": platform, "code": code},
        )
        return ok(_sku_map_groups(pid), msg="规格映射已保存")

    @app.route("PUT", "/api/sku-map/{mid}")
    def update_sku_map(req):
        mid = int(req.params["mid"])
        row = db.query_one("SELECT * FROM sku_platform_map WHERE id=?", (mid,))
        if not row:
            raise HTTPError(404, "映射记录不存在", "not_found")
        b = req.json({})
        sets, params = [], []
        for k in (
            "platform_sku_code",
            "platform_price",
            "platform_stock",
            "sync_status",
        ):
            if k in b:
                sets.append(f"{k}=?")
                params.append(b[k])
        if "platform" in b:
            if b["platform"] not in _VALID_PLATFORM:
                raise HTTPError(
                    400,
                    f"平台不合法，可选：{'/'.join(_VALID_PLATFORM)}",
                    "invalid_field",
                )
            sets.append("platform=?")
            params.append(b["platform"])
        if not sets:
            raise HTTPError(400, "没有可更新的字段", "invalid_field")
        if "sync_status" in b:
            sets.append("last_sync_at=?")
            params.append(db.now() if b["sync_status"] == "synced" else None)
        params.append(mid)
        db.execute(f"UPDATE sku_platform_map SET {', '.join(sets)} WHERE id=?", params)
        db.audit(
            req.actor,
            req.role,
            "update_sku_map",
            "sku_map",
            mid,
            {k: b.get(k) for k in b if k != "reason"},
        )
        return ok(_sku_map_groups(row["product_id"]), msg="映射已更新")

    @app.route("DELETE", "/api/sku-map/{mid}")
    def delete_sku_map(req):
        mid = int(req.params["mid"])
        row = db.query_one("SELECT * FROM sku_platform_map WHERE id=?", (mid,))
        if not row:
            raise HTTPError(404, "映射记录不存在", "not_found")
        db.execute("DELETE FROM sku_platform_map WHERE id=?", (mid,))
        db.audit(
            req.actor,
            req.role,
            "delete_sku_map",
            "sku_map",
            mid,
            {"platform": row["platform"], "code": row["platform_sku_code"]},
        )
        return ok(_sku_map_groups(row["product_id"]), msg="映射已移除")

    @app.route("POST", "/api/products/{pid}/sku-map/sync")
    def sync_sku_map(req):
        """批量同步：把待同步 / 同步失败的映射标记为已同步。
        注意：本项目不保存任何平台明文凭据，因此这里只推进本地同步状态并留痕，
        真正的平台侧推送需要接入官方开放平台（授权与推送不在本演示范围内）。"""
        pid = int(req.params["pid"])
        _product_or_404(pid)
        b = req.json({})
        only = b.get("ids")
        sql = (
            "UPDATE sku_platform_map SET sync_status='synced', last_sync_at=?"
            " WHERE product_id=? AND sync_status IN ('pending','failed')"
        )
        params: list = [db.now(), pid]
        if only:
            if not isinstance(only, list):
                raise HTTPError(400, "ids 必须是数组", "invalid_field")
            marks = ",".join("?" for _ in only)
            sql += f" AND id IN ({marks})"
            params.extend(int(i) for i in only)
        db.execute(sql, params)
        n = db.query_one("SELECT changes() AS c")["c"]
        db.audit(req.actor, req.role, "sync_sku_map", "product", pid, {"synced": n})
        return ok(_sku_map_groups(pid), msg=f"已同步 {n} 条映射")

    @app.route("POST", "/api/products/{pid}/skus")
    def create_sku(req):
        pid = int(req.params["pid"])
        _product_or_404(pid)
        sid = _insert_sku(pid, req.json({}), req.actor)
        db.audit(req.actor, req.role, "create_sku", "product", pid, {"sku_id": sid})
        return ok({"id": sid}, msg="SKU 已新增")

    @app.route("PUT", "/api/skus/{sid}")
    def update_sku(req):
        sid = int(req.params["sid"])
        sku = db.query_one("SELECT * FROM skus WHERE id=?", (sid,))
        if not sku:
            raise HTTPError(404, "SKU 不存在", "not_found")
        body = req.json({})
        sets, params = [], []
        for k in ("spec_name", "spec_value", "price", "safety_stock", "status"):
            if k in body:
                sets.append(f"{k}=?")
                params.append(body[k])
        new_stock = None
        if "stock" in body:
            new_stock = int(body["stock"] or 0)
            if new_stock < 0:
                raise HTTPError(400, "库存不能为负", "invalid_field")
            sets.append("stock=?")
            params.append(new_stock)
        if not sets:
            raise HTTPError(400, "没有可更新的字段", "invalid_field")
        params.append(sid)
        db.execute(f"UPDATE skus SET {', '.join(sets)} WHERE id=?", params)
        if new_stock is not None and new_stock != sku["stock"]:
            db.execute(
                "INSERT INTO stock_logs(sku_id, product_id, change_qty, after_stock, reason, operator, created_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (
                    sid,
                    sku["product_id"],
                    new_stock - sku["stock"],
                    new_stock,
                    body.get("reason", "手工调整"),
                    req.actor,
                    db.now(),
                ),
            )
        db.audit(
            req.actor,
            req.role,
            "update_sku",
            "sku",
            sid,
            {k: body.get(k) for k in body if k != "reason"},
        )
        return ok(
            db.query_one("SELECT * FROM skus WHERE id=?", (sid,)), msg="SKU 已更新"
        )

    @app.route("GET", "/api/products/{pid}/stock-logs")
    def stock_logs(req):
        pid = int(req.params["pid"])
        return ok(
            db.query(
                "SELECT l.*, s.sku_code, s.spec_value FROM stock_logs l JOIN skus s ON s.id=l.sku_id"
                " WHERE l.product_id=? ORDER BY l.id DESC LIMIT 100",
                (pid,),
            )
        )


def _register_competitors(app) -> None:
    # ---------------------------------------------------------- 竞品
    @app.route("GET", "/api/products/{pid}/competitors")
    def list_competitors(req):
        pid = int(req.params["pid"])
        rows = db.query(
            "SELECT * FROM competitors WHERE product_id=? ORDER BY price", (pid,)
        )
        for r in rows:
            r["params_json"] = db.jload(r.get("params_json"), {})
            r["selling_points"] = db.jload(r.get("selling_points"), [])
            r["weak_points"] = db.jload(r.get("weak_points"), [])
        self_p = db.query_one("SELECT sell_price FROM products WHERE id=?", (pid,))
        prices = [r["price"] for r in rows if r["price"]]
        return ok(
            {
                "competitors": rows,
                "stats": {
                    "count": len(rows),
                    "avg_price": round(sum(prices) / len(prices), 2) if prices else 0,
                    "min_price": min(prices) if prices else 0,
                    "max_price": max(prices) if prices else 0,
                    "self_price": (self_p or {}).get("sell_price", 0),
                    "total_monthly_sales": sum(
                        int(r.get("monthly_sales") or 0) for r in rows
                    ),
                },
            }
        )

    @app.route("POST", "/api/products/{pid}/competitors")
    def create_competitor(req):
        pid = int(req.params["pid"])
        _product_or_404(pid)
        b = req.json({})
        title = (b.get("title") or "").strip()
        if not title:
            raise HTTPError(400, "竞品标题不能为空", "invalid_field")
        cid = db.execute(
            "INSERT INTO competitors(product_id, platform, shop_name, title, price, monthly_sales, rating,"
            " review_count, params_json, selling_points, weak_points, url, captured_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                pid,
                b.get("platform", ""),
                b.get("shop_name", ""),
                title,
                float(b.get("price") or 0),
                int(b.get("monthly_sales") or 0),
                float(b.get("rating") or 0),
                int(b.get("review_count") or 0),
                db.jdump(b.get("params") or {}),
                db.jdump(b.get("selling_points") or []),
                db.jdump(b.get("weak_points") or []),
                b.get("url", ""),
                db.now(),
            ),
        )
        db.audit(
            req.actor,
            req.role,
            "create_competitor",
            "product",
            pid,
            {"competitor_id": cid, "title": title},
        )
        return ok({"id": cid}, msg="竞品已录入")

    @app.route("PUT", "/api/competitors/{cid}")
    def update_competitor(req):
        cid = int(req.params["cid"])
        if not db.query_one("SELECT id FROM competitors WHERE id=?", (cid,)):
            raise HTTPError(404, "竞品记录不存在", "not_found")
        b = req.json({})
        sets, params = [], []
        for k in (
            "platform",
            "shop_name",
            "title",
            "price",
            "monthly_sales",
            "rating",
            "review_count",
            "url",
        ):
            if k in b:
                sets.append(f"{k}=?")
                params.append(b[k])
        for k, col in (
            ("params", "params_json"),
            ("selling_points", "selling_points"),
            ("weak_points", "weak_points"),
        ):
            if k in b:
                sets.append(f"{col}=?")
                params.append(db.jdump(b[k]))
        if not sets:
            raise HTTPError(400, "没有可更新的字段", "invalid_field")
        params.append(cid)
        db.execute(f"UPDATE competitors SET {', '.join(sets)} WHERE id=?", params)
        db.audit(req.actor, req.role, "update_competitor", "competitor", cid, {})
        return ok({"id": cid}, msg="竞品信息已保存")

    @app.route("DELETE", "/api/competitors/{cid}")
    def delete_competitor(req):
        cid = int(req.params["cid"])
        row = db.query_one("SELECT * FROM competitors WHERE id=?", (cid,))
        if not row:
            raise HTTPError(404, "竞品记录不存在", "not_found")
        db.execute("DELETE FROM competitors WHERE id=?", (cid,))
        db.audit(
            req.actor,
            req.role,
            "delete_competitor",
            "competitor",
            cid,
            {"title": row["title"]},
        )
        return ok({"id": cid}, msg="竞品已移除")


def _register_timeline(app) -> None:
    # ---------------------------------------------------------- 全链路时间线
    @app.route("GET", "/api/products/{pid}/timeline")
    def timeline(req):
        """单品全链路时间线（用于工作台状态机展示）。"""
        pid = int(req.params["pid"])
        events: list[dict] = []

        for t in db.query(
            "SELECT id, version, created_at, status, engine FROM diagnoses WHERE product_id=? ORDER BY id",
            (pid,),
        ):
            events.append(
                {
                    "stage": "diagnosis",
                    "stage_label": "智能诊断",
                    "title": f"结构化诊断 v{t['version']}（{t['engine'] or '-'}）",
                    "status": t["status"],
                    "at": t["created_at"],
                    "ref_id": t["id"],
                }
            )
        for c in db.query(
            "SELECT id, kind, title, direction, status, created_at FROM creatives WHERE product_id=? ORDER BY id",
            (pid,),
        ):
            events.append(
                {
                    "stage": "creative",
                    "stage_label": "创意方案",
                    "title": f"{'主图' if c['kind'] == 'main_image' else '脚本'} · {c['title']}",
                    "status": c["status"],
                    "at": c["created_at"],
                    "ref_id": c["id"],
                }
            )
        for t in db.query(
            "SELECT id, title, task_type, status, progress, enqueued_at, finished_at FROM gen_tasks WHERE product_id=? ORDER BY id",
            (pid,),
        ):
            events.append(
                {
                    "stage": "task",
                    "stage_label": "异步素材任务",
                    "title": f"[{t['task_type']}] {t['title']}",
                    "status": t["status"],
                    "at": t["finished_at"] or t["enqueued_at"],
                    "ref_id": t["id"],
                    "progress": t["progress"],
                }
            )
        for a in db.query(
            "SELECT id, name, status, created_at FROM assets WHERE product_id=? ORDER BY id",
            (pid,),
        ):
            events.append(
                {
                    "stage": "asset",
                    "stage_label": "素材审核",
                    "title": a["name"],
                    "status": a["status"],
                    "at": a["created_at"],
                    "ref_id": a["id"],
                }
            )
        for c in db.query(
            "SELECT id, title, status, created_at, reviewed_at, reviewed_by FROM campaigns WHERE product_id=? ORDER BY id",
            (pid,),
        ):
            events.append(
                {
                    "stage": "campaign",
                    "stage_label": "投放审批",
                    "title": c["title"],
                    "status": c["status"],
                    "at": c["reviewed_at"] or c["created_at"],
                    "ref_id": c["id"],
                    "actor": c["reviewed_by"],
                }
            )
        for m in db.query(
            "SELECT id, period_start, period_end, gmv, created_at FROM metrics WHERE product_id=? ORDER BY id",
            (pid,),
        ):
            events.append(
                {
                    "stage": "metric",
                    "stage_label": "经营数据回填",
                    "title": f"{m['period_start']} ~ {m['period_end']}",
                    "status": "recorded",
                    "at": m["created_at"],
                    "ref_id": m["id"],
                }
            )
        for r in db.query(
            "SELECT id, title, status, created_at FROM reviews WHERE product_id=? ORDER BY id",
            (pid,),
        ):
            events.append(
                {
                    "stage": "review",
                    "stage_label": "闭环复盘",
                    "title": r["title"],
                    "status": r["status"],
                    "at": r["created_at"],
                    "ref_id": r["id"],
                }
            )

        order = {
            "diagnosis": 1,
            "creative": 2,
            "task": 3,
            "asset": 4,
            "campaign": 5,
            "metric": 6,
            "review": 7,
        }
        events.sort(key=lambda e: (e.get("at") or "", order.get(e["stage"], 9)))
        return ok({"events": events, "stage_order": list(order.keys())})
