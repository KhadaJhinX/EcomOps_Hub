"""经营数据回填与批量导入接口（含模板下载、字段映射、校验预览）。"""

from __future__ import annotations

import io
import json
import re

from .. import db
from ..utils import metrics, xlsx
from ..webframework import HTTPError, Response, ok

# ---------------------------------------------------------------- 导入模板定义

IMPORT_SCHEMAS: dict[str, dict] = {
    "product": {
        "label": "商品信息",
        "desc": "批量建档商品基础属性。店铺名称需与系统中的店铺一致。",
        "fields": [
            {
                "key": "title",
                "label": "商品标题",
                "required": True,
                "type": "str",
                "aliases": ["商品标题", "标题", "商品名称", "title"],
            },
            {
                "key": "shop_name",
                "label": "所属店铺",
                "required": True,
                "type": "str",
                "aliases": ["所属店铺", "店铺", "店铺名称", "shop"],
            },
            {
                "key": "category",
                "label": "品类",
                "required": False,
                "type": "str",
                "aliases": ["品类", "类目", "category"],
            },
            {
                "key": "brand",
                "label": "品牌",
                "required": False,
                "type": "str",
                "aliases": ["品牌", "brand"],
            },
            {
                "key": "season",
                "label": "季节",
                "required": False,
                "type": "str",
                "aliases": ["季节", "season"],
            },
            {
                "key": "list_price",
                "label": "吊牌价",
                "required": False,
                "type": "float",
                "aliases": ["吊牌价", "原价", "list_price"],
            },
            {
                "key": "sell_price",
                "label": "在售价",
                "required": True,
                "type": "float",
                "aliases": ["在售价", "售价", "价格", "sell_price"],
            },
            {
                "key": "cost_price",
                "label": "成本价",
                "required": False,
                "type": "float",
                "aliases": ["成本价", "成本", "cost_price"],
            },
            {
                "key": "price_band",
                "label": "价格带",
                "required": False,
                "type": "str",
                "aliases": ["价格带", "price_band"],
            },
            {
                "key": "main_sku",
                "label": "主推SKU编码",
                "required": True,
                "type": "str",
                "aliases": ["主推SKU编码", "主SKU", "main_sku"],
            },
            {
                "key": "lifecycle",
                "label": "生命周期",
                "required": False,
                "type": "enum",
                "enum": ["cold_start", "growth", "mature", "defense"],
                "aliases": ["生命周期", "lifecycle"],
            },
            {
                "key": "status",
                "label": "状态",
                "required": False,
                "type": "enum",
                "enum": ["draft", "on_sale", "off_sale", "archived"],
                "aliases": ["状态", "status"],
            },
            {
                "key": "selling_points",
                "label": "卖点（分号分隔）",
                "required": False,
                "type": "list",
                "aliases": ["卖点", "核心卖点", "selling_points"],
            },
            {
                "key": "target_audience",
                "label": "目标人群",
                "required": False,
                "type": "str",
                "aliases": ["目标人群", "人群", "target_audience"],
            },
        ],
        "sample": [
            "青野 冰感防晒衣 2026 新款",
            "青野户外旗舰店",
            "防晒服饰",
            "青野",
            "夏季",
            259,
            159,
            62,
            "100-200",
            "QY-FSY-2026-02",
            "cold_start",
            "draft",
            "UPF100+ 原纱防晒;凉感降温 3℃;透气网眼排汗",
            "22-35 岁城市女性",
        ],
    },
    "sku": {
        "label": "SKU 库存",
        "desc": "按 SKU 编码更新库存与价格。不存在的编码会被拒绝并提示行号。",
        "fields": [
            {
                "key": "sku_code",
                "label": "SKU编码",
                "required": True,
                "type": "str",
                "aliases": ["SKU编码", "sku", "sku_code", "商家编码"],
            },
            {
                "key": "stock",
                "label": "库存",
                "required": True,
                "type": "int",
                "aliases": ["库存", "库存数量", "stock"],
            },
            {
                "key": "price",
                "label": "价格",
                "required": False,
                "type": "float",
                "aliases": ["价格", "售价", "price"],
            },
            {
                "key": "safety_stock",
                "label": "安全库存",
                "required": False,
                "type": "int",
                "aliases": ["安全库存", "safety_stock"],
            },
            {
                "key": "spec_value",
                "label": "规格值",
                "required": False,
                "type": "str",
                "aliases": ["规格值", "规格", "spec_value"],
            },
        ],
        "sample": ["QY-FSY-2026-01-M", 60, 159, 20, "M"],
    },
    "metrics": {
        "label": "经营数据",
        "desc": "回填单品经营数据。商品标识填主推 SKU 编码或商品标题。",
        "fields": [
            {
                "key": "product_key",
                "label": "商品标识（主SKU或标题）",
                "required": True,
                "type": "str",
                "aliases": ["商品标识", "主SKU", "SKU编码", "商品标题", "product"],
            },
            {
                "key": "period_start",
                "label": "开始日期",
                "required": True,
                "type": "date",
                "aliases": ["开始日期", "周期开始", "period_start"],
            },
            {
                "key": "period_end",
                "label": "结束日期",
                "required": True,
                "type": "date",
                "aliases": ["结束日期", "周期结束", "period_end"],
            },
            {
                "key": "channel",
                "label": "渠道",
                "required": False,
                "type": "str",
                "aliases": ["渠道", "来源", "channel"],
            },
            {
                "key": "impressions",
                "label": "曝光量",
                "required": True,
                "type": "int",
                "aliases": ["曝光量", "曝光", "impressions"],
            },
            {
                "key": "clicks",
                "label": "点击量",
                "required": True,
                "type": "int",
                "aliases": ["点击量", "点击", "clicks"],
            },
            {
                "key": "conversions",
                "label": "转化数",
                "required": True,
                "type": "int",
                "aliases": ["转化数", "成交量", "订单数", "conversions"],
            },
            {
                "key": "gmv",
                "label": "GMV",
                "required": True,
                "type": "float",
                "aliases": ["GMV", "成交金额", "gmv"],
            },
            {
                "key": "spend",
                "label": "花费",
                "required": False,
                "type": "float",
                "aliases": ["花费", "消耗", "spend"],
            },
            {
                "key": "stock_left",
                "label": "期末库存",
                "required": False,
                "type": "int",
                "aliases": ["期末库存", "剩余库存", "stock_left"],
            },
        ],
        "sample": [
            "QY-FSY-2026-01",
            "2026-09-22",
            "2026-09-28",
            "短视频引流",
            42000,
            1890,
            52,
            8268,
            2600,
            120,
        ],
    },
}


def _coerce(value: str, field: dict):
    t = field["type"]
    v = (value or "").strip() if isinstance(value, str) else value
    if v in (None, ""):
        return None
    if t == "int":
        try:
            return int(float(str(v).replace(",", "")))
        except Exception:
            raise ValueError(f"应为整数，实际「{value}」")
    if t == "float":
        try:
            return float(str(v).replace(",", "").replace("¥", ""))
        except Exception:
            raise ValueError(f"应为数字，实际「{value}」")
    if t == "date":
        s = str(v).strip().replace("/", "-").replace(".", "-")
        m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
        if not m:
            raise ValueError(f"日期格式应为 YYYY-MM-DD，实际「{value}」")
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    if t == "enum":
        s = str(v).strip()
        label_map = {
            "冷启动": "cold_start",
            "成长期": "growth",
            "成熟期": "mature",
            "防守期": "defense",
            "草稿": "draft",
            "在售": "on_sale",
            "下架": "off_sale",
            "归档": "archived",
        }
        s = label_map.get(s, s)
        if s not in field["enum"]:
            raise ValueError(f"取值须为 {'/'.join(field['enum'])}，实际「{value}」")
        return s
    if t == "list":
        return [x.strip() for x in re.split(r"[;；,，\n]", str(v)) if x.strip()]
    return str(v).strip()


def _auto_mapping(headers: list[str], kind: str) -> dict:
    fields = IMPORT_SCHEMAS[kind]["fields"]
    mapping: dict[str, str] = {}
    for h in headers:
        hh = (h or "").strip()
        if not hh:
            continue
        for f in fields:
            if hh in f["aliases"] or hh == f["label"] or hh.lower() == f["key"].lower():
                mapping[hh] = f["key"]
                break
        else:
            # 模糊匹配
            for f in fields:
                if any(a and (a in hh or hh in a) for a in f["aliases"]):
                    mapping[hh] = f["key"]
                    break
    return mapping


def _build_rows(
    kind: str, table: list[list[str]], mapping: dict[str, str]
) -> tuple[list[dict], list[str]]:
    """返回 (解析后的行, 表头)。"""
    if not table:
        return [], []
    headers = [str(h or "").strip() for h in table[0]]
    fields = {f["key"]: f for f in IMPORT_SCHEMAS[kind]["fields"]}
    rows: list[dict] = []
    for i, raw in enumerate(table[1:], start=2):
        if not any(str(c or "").strip() for c in raw):
            continue
        data: dict = {"_row_no": i}
        raw_errors: list[str] = []
        for col_idx, header in enumerate(headers):
            key = mapping.get(header)
            if not key or key not in fields:
                continue
            value = raw[col_idx] if col_idx < len(raw) else ""
            try:
                data[key] = _coerce(value, fields[key])
            except ValueError as e:
                raw_errors.append(f"「{fields[key]['label']}」{e}")
        if raw_errors:
            data["_coerce_errors"] = raw_errors
        rows.append(data)
    return rows, headers


def _validate(
    kind: str, rows: list[dict], mapping: dict[str, str]
) -> tuple[list[dict], list[dict]]:
    """校验：返回 (合格行, 错误行)。"""
    fields = IMPORT_SCHEMAS[kind]["fields"]
    required = [f for f in fields if f["required"]]
    mapped_keys = set(mapping.values())
    missing_cols = [f["label"] for f in required if f["key"] not in mapped_keys]

    oks: list[dict] = []
    errors: list[dict] = []
    seen: set = set()
    shops = {s["name"]: s["id"] for s in db.query("SELECT id, name FROM shops")}
    sku_map = {s["sku_code"]: s for s in db.query("SELECT * FROM skus")}
    product_map: dict[str, dict] = {}
    for p in db.query("SELECT id, title, main_sku FROM products"):
        product_map[str(p["main_sku"])] = p
        product_map[str(p["title"])] = p

    for row in rows:
        errs: list[str] = list(row.pop("_coerce_errors", []))
        if missing_cols:
            errs.append(f"缺少必填列：{'、'.join(missing_cols)}")
        for f in required:
            if row.get(f["key"]) in (None, ""):
                errs.append(f"「{f['label']}」不能为空")

        if kind == "product":
            shop_name = str(row.get("shop_name") or "").strip()
            if shop_name and shop_name not in shops:
                errs.append(f"店铺「{shop_name}」不存在，请先在系统中创建该店铺")
            if str(row.get("main_sku") or "") in seen:
                errs.append(f"本批次内 SKU 编码重复：{row.get('main_sku')}")
            seen.add(str(row.get("main_sku") or ""))
            if row.get("main_sku") and db.query_one(
                "SELECT id FROM products WHERE main_sku=?", (row["main_sku"],)
            ):
                errs.append(f"主推 SKU 编码已存在于系统：{row['main_sku']}")

        elif kind == "sku":
            code = str(row.get("sku_code") or "")
            if code:
                if code not in sku_map:
                    errs.append(f"SKU 编码未匹配到系统记录：{code}")
                if code in seen:
                    errs.append(f"本批次内 SKU 编码重复：{code}")
                seen.add(code)
                if row.get("stock") is not None and row["stock"] < 0:
                    errs.append("库存不能为负")

        elif kind == "metrics":
            key = str(row.get("product_key") or "").strip()
            if key and key not in product_map:
                errs.append(f"未找到对应商品：{key}（请填主推 SKU 编码或商品全标题）")
            imp, clk, conv = (
                row.get("impressions"),
                row.get("clicks"),
                row.get("conversions"),
            )
            if imp is not None and imp < 0:
                errs.append("曝光量不能为负")
            if imp is not None and clk is not None and clk > imp:
                errs.append(f"点击量（{clk}）不应大于曝光量（{imp}）")
            if clk is not None and conv is not None and conv > clk:
                errs.append(f"转化数（{conv}）不应大于点击量（{clk}）")
            ps, pe = row.get("period_start"), row.get("period_end")
            if ps and pe and ps > pe:
                errs.append("开始日期不能晚于结束日期")

        if errs:
            errors.append({"row_no": row["_row_no"], "errors": errs, "raw": row})
        else:
            oks.append(row)
    return oks, errors


def _preview_result(kind: str, table: list[list[str]], mapping: dict | None) -> dict:
    headers = [str(h or "").strip() for h in (table[0] if table else [])]
    auto = _auto_mapping(headers, kind)
    final_map = {**auto, **(mapping or {})}
    final_map = {k: v for k, v in final_map.items() if v}
    rows, _ = _build_rows(kind, table, final_map)
    oks, errors = _validate(kind, rows, final_map)

    fields = IMPORT_SCHEMAS[kind]["fields"]
    mapped_keys = set(final_map.values())
    return {
        "kind": kind,
        "kind_label": IMPORT_SCHEMAS[kind]["label"],
        "headers": headers,
        "mapping": final_map,
        "auto_mapping": auto,
        "fields": fields,
        "unmapped_columns": [h for h in headers if h and h not in final_map],
        "missing_required": [
            f["label"] for f in fields if f["required"] and f["key"] not in mapped_keys
        ],
        "total_rows": len(rows),
        "ok_rows": len(oks),
        "error_rows": len(errors),
        "errors": errors[:200],
        "sample": oks[:10],
    }


def register(app) -> None:
    """按子域分组注册路由。

    拆分动机：单个 register() 闭包一度长到 400+ 行，路由、校验、领域逻辑糊在一处，
    既难以按域阅读，也无法单独定位某条路由的注册顺序。这里只做「分组 + 顺序调度」，
    各分组仍是普通函数，行为与拆分前完全一致。
    """
    _register_metrics(app)
    _register_templates(app)
    _register_import(app)


def _register_metrics(app) -> None:
    # ============================================================ 经营数据
    @app.route("GET", "/api/products/{pid}/metrics")
    def list_metrics(req):
        pid = int(req.params["pid"])
        rows = db.query(
            "SELECT * FROM metrics WHERE product_id=? ORDER BY period_start DESC",
            (pid,),
        )
        for r in rows:
            metrics.derive(r)  # 派生口径统一在 utils.metrics
        return ok(rows)

    @app.route("POST", "/api/products/{pid}/metrics")
    def create_metrics(req):
        pid = int(req.params["pid"])
        if not db.query_one("SELECT id FROM products WHERE id=?", (pid,)):
            raise HTTPError(404, "商品不存在", "not_found")
        b = req.json({})
        for f in ("period_start", "period_end"):
            if not b.get(f):
                raise HTTPError(400, f"{f} 不能为空", "invalid_field")
        imp = int(b.get("impressions") or 0)
        clk = int(b.get("clicks") or 0)
        conv = int(b.get("conversions") or 0)
        if any(x < 0 for x in (imp, clk, conv)):
            raise HTTPError(400, "曝光 / 点击 / 转化不能为负", "invalid_field")
        if clk > imp:
            raise HTTPError(
                400, f"点击量（{clk}）不应大于曝光量（{imp}）", "invalid_data"
            )
        if conv > clk:
            raise HTTPError(
                400, f"转化数（{conv}）不应大于点击量（{clk}）", "invalid_data"
            )
        mid = db.execute(
            "INSERT INTO metrics(product_id, campaign_id, channel, period_start, period_end, impressions, clicks,"
            " conversions, gmv, spend, stock_left, expected_json, source, note, created_by, created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'manual',?,?,?)",
            (
                pid,
                b.get("campaign_id"),
                b.get("channel", "综合"),
                b["period_start"],
                b["period_end"],
                imp,
                clk,
                conv,
                float(b.get("gmv") or 0),
                float(b.get("spend") or 0),
                int(b.get("stock_left") or 0),
                db.jdump(b.get("expected") or {}),
                b.get("note", ""),
                req.actor,
                db.now(),
            ),
        )
        db.audit(
            req.actor,
            req.role,
            "create_metrics",
            "product",
            pid,
            {"metrics_id": mid, "period": f"{b['period_start']}~{b['period_end']}"},
        )
        return ok({"id": mid}, msg="经营数据已回填")

    @app.route("DELETE", "/api/metrics/{mid}")
    def delete_metrics(req):
        mid = int(req.params["mid"])
        r = db.query_one("SELECT * FROM metrics WHERE id=?", (mid,))
        if not r:
            raise HTTPError(404, "经营数据不存在", "not_found")
        db.execute("DELETE FROM metrics WHERE id=?", (mid,))
        db.audit(
            req.actor,
            req.role,
            "delete_metrics",
            "product",
            r["product_id"],
            {"metrics_id": mid},
        )
        return ok({"id": mid}, msg="经营数据已删除")

    @app.route("GET", "/api/products/{pid}/metrics/summary")
    def metrics_summary(req):
        pid = int(req.params["pid"])
        rows = db.query(
            "SELECT * FROM metrics WHERE product_id=? ORDER BY period_start", (pid,)
        )
        if not rows:
            return ok({"empty": True, "message": "该单品暂无经营数据，请先回填或导入"})
        series = []
        for r in rows:
            series.append(
                {
                    "period": f"{r['period_start']}~{r['period_end']}",
                    "impressions": r["impressions"],
                    "clicks": r["clicks"],
                    "conversions": r["conversions"],
                    "gmv": round(r["gmv"], 2),
                    "spend": round(r["spend"], 2),
                    "ctr": metrics.pct(r["clicks"], r["impressions"]),
                    "cvr": metrics.pct(r["conversions"], r["clicks"]),
                    "roi": metrics.ratio(r["gmv"], r["spend"]),
                    "aov": metrics.aov(r["gmv"], r["conversions"]),
                }
            )
        latest, prev = series[-1], (series[-2] if len(series) > 1 else None)
        mom = {}
        if prev:
            for k in ("impressions", "conversions", "gmv", "ctr", "cvr", "roi"):
                if prev.get(k):
                    mom[k] = round((latest[k] - prev[k]) / prev[k] * 100, 1)
        campaign = db.query_one(
            "SELECT * FROM campaigns WHERE product_id=? ORDER BY id DESC LIMIT 1",
            (pid,),
        )
        expected = db.jload((campaign or {}).get("expected_json"), {})
        target_vs_actual = []
        for label, tkey, akey in (
            ("曝光量", "impressions", "impressions"),
            ("转化率", "cvr", "cvr"),
            ("GMV", "gmv", "gmv"),
            ("ROI", "roi", "roi"),
        ):
            t, a = expected.get(tkey), latest.get(akey)
            target_vs_actual.append(
                {
                    "metric": label,
                    "target": t,
                    "actual": a,
                    "delta_pct": round((a - t) / t * 100, 1) if (t and a) else None,
                }
            )
        return ok(
            {
                "series": series,
                "latest": latest,
                "mom": mom,
                "campaign_expected": expected,
                "target_vs_actual": target_vs_actual,
            }
        )


def _register_templates(app) -> None:
    # ============================================================ 导入模板
    @app.route("GET", "/api/import/schemas")
    def import_schemas(req):
        return ok(
            {
                k: {"label": v["label"], "desc": v["desc"], "fields": v["fields"]}
                for k, v in IMPORT_SCHEMAS.items()
            }
        )

    @app.route("GET", "/api/import/templates/{kind}")
    def download_template(req):
        kind = req.params["kind"]
        if kind not in IMPORT_SCHEMAS:
            raise HTTPError(
                404,
                f"不支持的导入类型：{kind}（可选 {'/'.join(IMPORT_SCHEMAS)}）",
                "not_found",
            )
        schema = IMPORT_SCHEMAS[kind]
        fmt = req.q("format", "csv").lower()
        headers = [
            f["label"] + ("*" if f["required"] else "") for f in schema["fields"]
        ]
        if fmt == "xlsx":
            data = xlsx.write_xlsx(
                [(schema["label"], [headers, schema["sample"]])],
                col_widths={schema["label"]: [18] * len(headers)},
            )
            return Response(
                data,
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={
                    "Content-Disposition": f'attachment; filename="template-{kind}.xlsx"'
                },
            )
        buf = io.StringIO()
        buf.write(",".join(headers) + "\n")
        buf.write(",".join(str(x) for x in schema["sample"]) + "\n")
        return Response(
            "\ufeff" + buf.getvalue(),
            content_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="template-{kind}.csv"'
            },
        )


def _register_import(app) -> None:
    # ============================================================ 导入预览 / 提交
    def _load_upload(req) -> tuple[bytes, str, str]:
        files = req.files()
        if "file" not in files:
            raise HTTPError(400, "未接收到上传文件（字段名应为 file）", "invalid_field")
        up = files["file"]
        kind = req.form("kind") or req.q("kind")
        if kind not in IMPORT_SCHEMAS:
            raise HTTPError(
                400, "请指定合法的导入类型 kind=product|sku|metrics", "invalid_field"
            )
        return up.content, up.filename, kind

    @app.route("POST", "/api/import/preview")
    def import_preview(req):
        content, filename, kind = _load_upload(req)
        raw_mapping = req.form("mapping")
        mapping = None
        if raw_mapping:
            try:
                mapping = json.loads(raw_mapping)
            except Exception:
                mapping = None
        try:
            table = xlsx.read_table(content, filename)
        except Exception as e:
            raise HTTPError(400, f"文件解析失败：{e}", "parse_error") from e
        if not table:
            raise HTTPError(400, "文件内容为空", "parse_error")
        result = _preview_result(kind, table, mapping)
        result["filename"] = filename
        result["raw_preview"] = table[:12]
        return ok(result)

    @app.route("POST", "/api/import/commit")
    def import_commit(req):
        content, filename, kind = _load_upload(req)
        raw_mapping = req.form("mapping")
        mapping = json.loads(raw_mapping) if raw_mapping else None
        try:
            table = xlsx.read_table(content, filename)
        except Exception as e:
            raise HTTPError(400, f"文件解析失败：{e}", "parse_error") from e
        preview = _preview_result(kind, table, mapping)
        if preview["missing_required"]:
            raise HTTPError(
                400,
                f"缺少必填字段映射：{'、'.join(preview['missing_required'])}",
                "invalid_field",
            )

        oks, errors = _validate(
            kind,
            _build_rows(kind, table, preview["mapping"])[0],
            preview["mapping"],
        )

        inserted: list[dict] = []
        failed: list[dict] = list(errors)
        shops = {s["name"]: s["id"] for s in db.query("SELECT id, name FROM shops")}
        sku_map = {s["sku_code"]: s for s in db.query("SELECT * FROM skus")}
        product_map: dict[str, dict] = {}
        for p in db.query("SELECT id, title, main_sku FROM products"):
            product_map[str(p["main_sku"])] = p
            product_map[str(p["title"])] = p

        for row in oks:
            rowno = row.pop("_row_no")
            try:
                if kind == "product":
                    pid = db.execute(
                        "INSERT INTO products(shop_id, title, category, brand, season, list_price, sell_price,"
                        " cost_price, price_band, main_sku, status, lifecycle, selling_points, target_audience,"
                        " tags, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            shops.get(str(row.get("shop_name")), 0),
                            row.get("title"),
                            row.get("category", ""),
                            row.get("brand", ""),
                            row.get("season", ""),
                            row.get("list_price") or 0,
                            row.get("sell_price") or 0,
                            row.get("cost_price") or 0,
                            row.get("price_band", ""),
                            row.get("main_sku", ""),
                            row.get("status") or "draft",
                            row.get("lifecycle") or "cold_start",
                            db.jdump(row.get("selling_points") or []),
                            row.get("target_audience", ""),
                            db.jdump(["批量导入"]),
                            db.now(),
                            db.now(),
                        ),
                    )
                    inserted.append(
                        {
                            "row_no": rowno,
                            "action": "insert_product",
                            "id": pid,
                            "title": row.get("title"),
                        }
                    )
                elif kind == "sku":
                    sku = sku_map[str(row.get("sku_code"))]
                    new_stock = int(row.get("stock"))
                    if new_stock != sku["stock"]:
                        db.execute(
                            "UPDATE skus SET stock=? WHERE id=?", (new_stock, sku["id"])
                        )
                        db.execute(
                            "INSERT INTO stock_logs(sku_id, product_id, change_qty, after_stock, reason, operator,"
                            " created_at) VALUES(?,?,?,?,?,?,?)",
                            (
                                sku["id"],
                                sku["product_id"],
                                new_stock - sku["stock"],
                                new_stock,
                                "批量导入",
                                req.actor,
                                db.now(),
                            ),
                        )
                    extra_sets, extra_params = [], []
                    if row.get("price") is not None:
                        extra_sets.append("price=?")
                        extra_params.append(row["price"])
                    if row.get("safety_stock") is not None:
                        extra_sets.append("safety_stock=?")
                        extra_params.append(row["safety_stock"])
                    if extra_sets:
                        extra_params.append(sku["id"])
                        db.execute(
                            f"UPDATE skus SET {', '.join(extra_sets)} WHERE id=?",
                            extra_params,
                        )
                    inserted.append(
                        {
                            "row_no": rowno,
                            "action": "update_sku",
                            "id": sku["id"],
                            "sku_code": sku["sku_code"],
                            "stock": new_stock,
                        }
                    )
                elif kind == "metrics":
                    p = product_map[str(row.get("product_key")).strip()]
                    mid = db.execute(
                        "INSERT INTO metrics(product_id, channel, period_start, period_end, impressions, clicks,"
                        " conversions, gmv, spend, stock_left, source, note, created_by, created_at)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,'import',?,?,?)",
                        (
                            p["id"],
                            row.get("channel", "综合"),
                            row.get("period_start"),
                            row.get("period_end"),
                            int(row.get("impressions") or 0),
                            int(row.get("clicks") or 0),
                            int(row.get("conversions") or 0),
                            float(row.get("gmv") or 0),
                            float(row.get("spend") or 0),
                            int(row.get("stock_left") or 0),
                            f"批量导入 {filename}",
                            req.actor,
                            db.now(),
                        ),
                    )
                    inserted.append(
                        {
                            "row_no": rowno,
                            "action": "insert_metrics",
                            "id": mid,
                            "product": p["title"][:20],
                            "gmv": row.get("gmv"),
                        }
                    )
            except Exception as e:  # noqa: BLE001
                # 局部事务：单行失败不影响其他行
                failed.append(
                    {"row_no": rowno, "errors": [f"入库失败：{e}"], "raw": row}
                )

        bid = db.execute(
            "INSERT INTO import_batches(kind, filename, total_rows, ok_rows, error_rows, mapping_json, errors_json,"
            " status, created_by, created_at) VALUES(?,?,?,?,?,?,?,'committed',?,?)",
            (
                kind,
                filename,
                preview["total_rows"],
                len(inserted),
                len(failed),
                db.jdump(preview["mapping"]),
                db.jdump(failed[:200]),
                req.actor,
                db.now(),
            ),
        )
        db.audit(
            req.actor,
            req.role,
            "import_commit",
            "import",
            bid,
            {
                "kind": kind,
                "ok": len(inserted),
                "failed": len(failed),
                "file": filename,
            },
        )
        return ok(
            {
                "batch_id": bid,
                "kind": kind,
                "total": preview["total_rows"],
                "ok_rows": len(inserted),
                "error_rows": len(failed),
                "inserted": inserted[:100],
                "errors": failed[:200],
            },
            msg=f"导入完成：成功 {len(inserted)} 行，失败 {len(failed)} 行",
        )

    @app.route("GET", "/api/import/batches")
    def import_batches(req):
        rows = db.query(
            "SELECT id, kind, filename, total_rows, ok_rows, error_rows, status, created_by, created_at"
            " FROM import_batches ORDER BY id DESC LIMIT 50"
        )
        return ok(rows)

    @app.route("GET", "/api/import/batches/{bid}")
    def import_batch_detail(req):
        bid = int(req.params["bid"])
        r = db.query_one("SELECT * FROM import_batches WHERE id=?", (bid,))
        if not r:
            raise HTTPError(404, "导入批次不存在", "not_found")
        r["errors_json"] = db.jload(r.get("errors_json"), [])
        r["mapping_json"] = db.jload(r.get("mapping_json"), {})
        return ok(r)
