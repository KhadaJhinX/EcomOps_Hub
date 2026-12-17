"""示例店铺与商品运营数据集（首次启动自动灌入，可重复执行）。"""

from __future__ import annotations

from . import db

SHOPS = [
    (
        "青野户外旗舰店",
        "天猫",
        "tmall_****8821",
        "户外服饰 / 防晒 / 露营",
        "authorized",
        "商品读写、订单只读、广告只读",
        "2026-09-23 21:10:00",
    ),
    (
        "青野运动专营店",
        "抖音",
        "douyin_****4107",
        "运动服饰 / 配件",
        "authorized",
        "商品读写、内容发布",
        "2026-09-23 20:42:00",
    ),
    (
        "极简数码优选",
        "京东",
        "jd_****6690",
        "数码配件 / 充电",
        "pending",
        "待授权（占位）",
        None,
    ),
]

# (shop_idx, title, category, brand, season, list_price, sell_price, cost, price_band, main_sku, status, lifecycle, points, audience, desc)
PRODUCTS = [
    (
        0,
        "青野 冰感凉感防晒衣 女款 UPF100+ 透气轻薄",
        "防晒服饰",
        "青野",
        "夏季",
        259.0,
        159.0,
        62.0,
        "100-200",
        "QY-FSY-2026-01",
        "on_sale",
        "cold_start",
        [
            "UPF100+ 原纱防晒",
            "凉感面料接触降温 3℃",
            "透气网眼腋下排汗",
            "可收纳成背包小体积",
        ],
        "22-35 岁城市女性 / 通勤骑行 / 周末轻户外",
        "2026 夏季主推款，主打凉感与透气，目标在防晒衣赛道以差异化体感切入。",
    ),
    (
        2,
        "极简 磁吸无线充电器 15W 温控版",
        "数码配件",
        "极简",
        "四季",
        129.0,
        89.0,
        34.5,
        "50-100",
        "JJ-WX-15W-02",
        "on_sale",
        "defense",
        [
            "15W 快充兼容 iPhone/MagSafe",
            "双 NTC 温控芯片",
            "磁吸对位自动吸附",
            "过温自动降功率",
        ],
        "25-40 岁数码尝鲜用户 / 都市通勤",
        "存量热销款，近期出现多个低价竞品，需强化安全温控心智防守。",
    ),
    (
        1,
        "青野 轻量折叠露营桌 铝合金",
        "露营装备",
        "青野",
        "四季",
        399.0,
        279.0,
        118.0,
        "200-300",
        "QY-LY-102",
        "on_sale",
        "growth",
        ["1.9kg 超轻铝合金", "3 秒折叠收纳", "承重 30kg", "桌板防泼水"],
        "25-40 岁家庭露营人群",
        "成长期单品，靠内容种草拉动，需要提升详情页转化率。",
    ),
    (
        1,
        "青野 高腰提臀瑜伽裤 无痕",
        "运动服饰",
        "青野",
        "四季",
        199.0,
        119.0,
        42.0,
        "100-200",
        "QY-YG-330",
        "on_sale",
        "mature",
        ["双面锦纶 无痕压胶", "高腰收腹", "深蹲不透", "四向弹力"],
        "20-35 岁健身女性",
        "成熟期基本盘，稳定动销，重点在复购与客单提升。",
    ),
    (
        0,
        "青野 儿童防晒空顶帽 大檐",
        "防晒服饰",
        "青野",
        "夏季",
        99.0,
        69.0,
        22.0,
        "50-100",
        "QY-ETM-07",
        "draft",
        "cold_start",
        ["UPF50+ 遮阳", "空顶透气不闷头", "可调节头围"],
        "3-12 岁儿童家长",
        "新品待建档完成，尚未上架。",
    ),
]

# product_sku → (sku_code, spec_name, spec_value, price, stock, safety_stock)
SKUS = {
    "QY-FSY-2026-01": [
        ("QY-FSY-2026-01-M", "尺码", "M", 159.0, 8, 20),
        ("QY-FSY-2026-01-L", "尺码", "L", 159.0, 132, 30),
        ("QY-FSY-2026-01-XL", "尺码", "XL", 159.0, 41, 25),
        ("QY-FSY-2026-01-XXL", "尺码", "XXL", 169.0, 0, 15),
        ("QY-FSY-2026-01-L-BK", "颜色/尺码", "雾霾蓝/L", 159.0, 5, 20),
    ],
    "JJ-WX-15W-02": [
        ("JJ-WX-15W-02-BK", "颜色", "曜石黑", 89.0, 460, 80),
        ("JJ-WX-15W-02-WH", "颜色", "月光白", 89.0, 320, 80),
        ("JJ-WX-15W-02-CL", "颜色", "透明探索版", 99.0, 12, 60),
    ],
    "QY-LY-102": [
        ("QY-LY-102-STD", "规格", "标准版", 279.0, 88, 30),
        ("QY-LY-102-PRO", "规格", "加宽版", 329.0, 26, 30),
    ],
    "QY-YG-330": [
        ("QY-YG-330-S", "尺码", "S", 119.0, 220, 50),
        ("QY-YG-330-M", "尺码", "M", 119.0, 310, 50),
        ("QY-YG-330-L", "尺码", "L", 119.0, 18, 50),
    ],
    "QY-ETM-07": [
        ("QY-ETM-07-52", "头围", "52-54cm", 69.0, 0, 10),
        ("QY-ETM-07-56", "头围", "54-56cm", 69.0, 0, 10),
    ],
}

# 多平台规格映射：main_sku → [(平台, 编码前缀, 售价系数, 库存占比, 同步状态)]
# 售价系数模拟各平台的活动价/佣金差异；库存占比模拟总仓向各平台分仓的配额。
SKU_PLATFORM = {
    "QY-FSY-2026-01": [
        ("天猫", "TM", 1.00, 0.60, "synced"),
        ("抖音", "DY", 0.94, 0.40, "synced"),
    ],
    "JJ-WX-15W-02": [
        ("京东", "JD", 1.00, 0.55, "synced"),
        ("天猫", "TM", 1.05, 0.45, "pending"),
    ],
    "QY-LY-102": [
        ("抖音", "DY", 1.00, 0.70, "synced"),
        ("天猫", "TM", 1.03, 0.30, "synced"),
    ],
    "QY-YG-330": [
        ("抖音", "DY", 1.00, 0.50, "synced"),
        ("天猫", "TM", 1.02, 0.30, "synced"),
        ("京东", "JD", 1.00, 0.20, "failed"),
    ],
    "QY-ETM-07": [("天猫", "TM", 1.00, 1.00, "pending")],
}

# main_sku → [(platform, shop_name, title, price, monthly_sales, rating, review_count, params, points, weak_points)]
COMPETITORS = {
    "QY-FSY-2026-01": [
        (
            "天猫",
            "蕉下官方旗舰店",
            "蕉下 冰丝防晒衣 女 UPF50+ 凉感",
            199.0,
            8200,
            4.8,
            34120,
            {
                "upf": "UPF50+",
                "fabric": "冰丝",
                "weight_g": 180,
                "breathability": "中",
                "hood": "可拆",
            },
            ["品牌心智强", "颜值高", "全脸防护"],
            ["闷热感投诉 4.2%", "UPF 指数偏低", "腋下不透气"],
        ),
        (
            "天猫",
            "ohsunny旗舰店",
            "ohsunny 防晒衣 UPF100+ 轻氧系列",
            259.0,
            5100,
            4.7,
            19870,
            {
                "upf": "UPF100+",
                "fabric": "原纱锦纶",
                "weight_g": 165,
                "breathability": "良",
                "hood": "一体",
            },
            ["UPF100+ 认证", "原纱工艺", "版型显瘦"],
            ["价格偏高", "尺码偏小 6.1% 反馈", "颜色选择少"],
        ),
        (
            "抖音",
            "觅橘服饰旗舰店",
            "觅橘 凉感防晒衣 轻薄透气 夏季",
            129.0,
            12600,
            4.6,
            8820,
            {
                "upf": "UPF50+",
                "fabric": "凉感聚酯",
                "weight_g": 150,
                "breathability": "良",
                "hood": "一体",
            },
            ["低价爆量", "直播转化强", "颜色多"],
            ["洗后起球", "防晒效果波动", "质检投诉多"],
        ),
    ],
    "JJ-WX-15W-02": [
        (
            "京东",
            "数码前线专营店",
            "无线充电器 15W 磁吸快充 通用",
            39.9,
            21000,
            4.5,
            15300,
            {"power": "15W", "temp_control": "无", "cert": "无 3C", "thickness_mm": 12},
            ["极致低价", "百亿补贴露出"],
            ["发热严重投诉 11%", "充电中断", "无温控芯片"],
        ),
        (
            "天猫",
            "贝尔金官方旗舰店",
            "Belkin 磁吸无线充 15W 温控",
            299.0,
            3200,
            4.9,
            9800,
            {
                "power": "15W",
                "temp_control": "双 NTC",
                "cert": "3C/CE",
                "thickness_mm": 9,
            },
            ["品质背书", "温控强", "售后好"],
            ["价格高", "磁吸力一般"],
        ),
    ],
    "QY-LY-102": [
        (
            "天猫",
            "牧高笛旗舰店",
            "牧高笛 铝合金折叠桌 便携",
            359.0,
            4300,
            4.8,
            12600,
            {"weight_g": 2100, "load_kg": 30, "fold_sec": 5},
            ["品牌专业", "结构稳"],
            ["重量略大", "价格高"],
        ),
    ],
    "QY-YG-330": [
        (
            "天猫",
            "Lululemon 旗舰店",
            "Align 高腰瑜伽裤",
            850.0,
            2200,
            4.9,
            5600,
            {"fabric": "Nulu", "waist": "高腰", "squat_proof": "是"},
            ["面料无敌", "品牌溢价"],
            ["价格高", "易起球"],
        ),
        (
            "抖音",
            "暴走的萝莉",
            "高腰提臀瑜伽裤 无痕",
            89.0,
            15800,
            4.6,
            23400,
            {"fabric": "锦纶", "waist": "高腰", "squat_proof": "是"},
            ["价格低", "款式多"],
            ["透光投诉 5.8%", "腰头卷边"],
        ),
    ],
}

# main_sku → [(period_start, period_end, channel, impressions, clicks, conversions, gmv, spend)]
# 历史经营数据（回填基线），用于复盘对比与趋势展示
HISTORY_METRICS = {
    "QY-FSY-2026-01": [
        ("2026-09-01", "2026-09-07", "自然搜索", 48200, 1730, 38, 6042.0, 0.0),
        ("2026-09-08", "2026-09-14", "短视频引流", 91500, 3920, 96, 15264.0, 3200.0),
        ("2026-09-15", "2026-09-21", "综合", 128400, 5010, 141, 22419.0, 5800.0),
    ],
    "JJ-WX-15W-02": [
        ("2026-09-01", "2026-09-07", "综合", 320500, 12540, 812, 72268.0, 12100.0),
        ("2026-09-08", "2026-09-14", "搜索广告", 288700, 10980, 664, 59096.0, 11800.0),
        ("2026-09-15", "2026-09-21", "综合", 264100, 9860, 588, 52332.0, 12400.0),
    ],
    "QY-LY-102": [
        ("2026-09-08", "2026-09-14", "内容种草", 76400, 2680, 62, 17298.0, 4200.0),
        ("2026-09-15", "2026-09-21", "综合", 88300, 3140, 79, 22041.0, 5100.0),
    ],
    "QY-YG-330": [
        ("2026-09-15", "2026-09-21", "综合", 203600, 8940, 512, 60928.0, 9300.0),
    ],
}

PLATFORM_AUTHS = [
    (
        "天猫",
        "tmall_****8821",
        "oauth_placeholder",
        "vault://tmall/qingye-8821",
        "authorized",
        "2027-03-01 00:00:00",
    ),
    (
        "抖音",
        "douyin_****4107",
        "oauth_placeholder",
        "vault://douyin/qingye-4107",
        "authorized",
        "2026-12-15 00:00:00",
    ),
    ("京东", "jd_****6690", "oauth_placeholder", "", "not_configured", None),
]


def is_seeded() -> bool:
    row = db.query_one("SELECT COUNT(*) AS c FROM shops")
    return bool(row and row["c"] > 0)


def seed_all(force: bool = False) -> bool:
    """灌入示例数据。返回 True 表示本次实际写入。"""
    if is_seeded() and not force:
        return False

    t = db.now()
    shop_ids: list[int] = []
    for name, platform, seller_id, focus, status, scope, sync in SHOPS:
        sid = db.execute(
            "INSERT INTO shops(name, platform, seller_id, category_focus, auth_status, auth_scope,"
            " last_sync_at, created_at) VALUES(?,?,?,?,?,?,?,?)",
            (name, platform, seller_id, focus, status, scope, sync, t),
        )
        shop_ids.append(sid)

    for p in PRODUCTS:
        (
            shop_idx,
            title,
            category,
            brand,
            season,
            list_price,
            sell_price,
            cost,
            band,
            main_sku,
            status,
            lifecycle,
            points,
            audience,
            desc,
        ) = p
        pid = db.execute(
            "INSERT INTO products(shop_id, title, category, brand, season, list_price, sell_price,"
            " cost_price, price_band, main_sku, status, lifecycle, selling_points, target_audience,"
            " description, tags, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                shop_ids[shop_idx],
                title,
                category,
                brand,
                season,
                list_price,
                sell_price,
                cost,
                band,
                main_sku,
                status,
                lifecycle,
                db.jdump(points),
                audience,
                desc,
                db.jdump([category, season, brand]),
                t,
                t,
            ),
        )
        for code, sname, sval, price, stock, safety in SKUS.get(main_sku, []):
            sid = db.execute(
                "INSERT INTO skus(product_id, sku_code, spec_name, spec_value, price, stock,"
                " safety_stock, status, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (pid, code, sname, sval, price, stock, safety, "on_sale", t),
            )
            db.execute(
                "INSERT INTO stock_logs(sku_id, product_id, change_qty, after_stock, reason, operator,"
                " created_at) VALUES(?,?,?,?,?,?,?)",
                (sid, pid, stock, stock, "期初建档", "system", t),
            )
            # 同一规格在每个上架平台各生成一条映射：编码带平台前缀、售价按系数、库存按分仓占比
            for platform, prefix, factor, ratio, sync in SKU_PLATFORM.get(main_sku, []):
                db.execute(
                    "INSERT INTO sku_platform_map(sku_id, product_id, platform, platform_sku_code,"
                    " platform_price, platform_stock, sync_status, last_sync_at, created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        sid,
                        pid,
                        platform,
                        f"{prefix}-{code}",
                        round(price * factor, 2),
                        int(stock * ratio),
                        sync,
                        t if sync == "synced" else None,
                        t,
                    ),
                )
        for c in COMPETITORS.get(main_sku, []):
            (
                platform,
                shop_name,
                ctitle,
                price,
                sales,
                rating,
                reviews,
                params,
                pts,
                weak,
            ) = c
            db.execute(
                "INSERT INTO competitors(product_id, platform, shop_name, title, price, monthly_sales,"
                " rating, review_count, params_json, selling_points, weak_points, url, captured_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    pid,
                    platform,
                    shop_name,
                    ctitle,
                    price,
                    sales,
                    rating,
                    reviews,
                    db.jdump(params),
                    db.jdump(pts),
                    db.jdump(weak),
                    "",
                    t,
                ),
            )
        for m in HISTORY_METRICS.get(main_sku, []):
            ps, pe, ch, imp, clk, conv, gmv, spend = m
            db.execute(
                "INSERT INTO metrics(product_id, channel, period_start, period_end, impressions, clicks,"
                " conversions, gmv, spend, source, note, created_by, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    pid,
                    ch,
                    ps,
                    pe,
                    imp,
                    clk,
                    conv,
                    gmv,
                    spend,
                    "import",
                    "历史期数据",
                    "system",
                    t,
                ),
            )

    for platform, hint, atype, cref, status, exp in PLATFORM_AUTHS:
        db.execute(
            "INSERT INTO platform_auths(platform, merchant_hint, auth_type, credential_ref, status,"
            " expire_at, updated_at) VALUES(?,?,?,?,?,?,?)",
            (platform, hint, atype, cref, status, exp, t),
        )

    db.execute(
        "INSERT INTO audit_logs(actor, role, action, target_type, target_id, detail_json, created_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (
            "system",
            "admin",
            "seed_dataset",
            "system",
            "-",
            db.jdump({"shops": len(SHOPS), "products": len(PRODUCTS)}),
            t,
        ),
    )
    return True
