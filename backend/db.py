"""SQLite 数据访问层：连接管理、建表、通用查询辅助。"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterable
from contextlib import contextmanager
from typing import Any

from .config import DB_PATH, DEFAULT_SETTINGS

_local = threading.local()
# 全局连接登记表：用于进程退出 / 演示脚本收尾时统一关闭，
# 否则 Windows 上仍被占用的 db / wal / shm 文件无法删除。
_ALL_CONNS: list[sqlite3.Connection] = []
_ALL_LOCK = threading.Lock()

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

-- ============ 店铺与授权（仅存接入标识与脱敏状态，严禁明文凭据） ============
CREATE TABLE IF NOT EXISTS shops (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  name          TEXT NOT NULL,
  platform      TEXT NOT NULL,            -- 天猫/抖音/京东/拼多多/淘宝
  seller_id     TEXT NOT NULL,            -- 平台接入标识（脱敏后）
  category_focus TEXT DEFAULT '',
  auth_status   TEXT DEFAULT 'authorized',-- authorized | pending | expired
  auth_scope    TEXT DEFAULT '',          -- 授权范围描述
  last_sync_at  TEXT,
  created_at    TEXT NOT NULL
);

-- ============ 商品主数据 ============
CREATE TABLE IF NOT EXISTS products (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  shop_id       INTEGER NOT NULL REFERENCES shops(id),
  title         TEXT NOT NULL,
  category      TEXT DEFAULT '',
  brand         TEXT DEFAULT '',
  season        TEXT DEFAULT '',
  list_price    REAL DEFAULT 0,           -- 吊牌价
  sell_price    REAL DEFAULT 0,           -- 在售价格
  cost_price    REAL DEFAULT 0,
  price_band    TEXT DEFAULT '',          -- 价格带
  main_sku      TEXT DEFAULT '',
  status        TEXT DEFAULT 'draft',     -- draft | on_sale | off_sale | archived
  lifecycle     TEXT DEFAULT 'cold_start',-- cold_start 冷启动 | growth 成长期 | mature 成熟期 | defense 防守期
  selling_points TEXT DEFAULT '[]',       -- JSON 数组
  target_audience TEXT DEFAULT '',
  description   TEXT DEFAULT '',
  cover_url     TEXT DEFAULT '',
  tags          TEXT DEFAULT '[]',
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);

-- ============ 多规格 SKU 与库存流水 ============
CREATE TABLE IF NOT EXISTS skus (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  sku_code      TEXT NOT NULL,
  spec_name     TEXT DEFAULT '规格',
  spec_value    TEXT DEFAULT '',
  price         REAL DEFAULT 0,
  stock         INTEGER DEFAULT 0,
  safety_stock  INTEGER DEFAULT 10,
  status        TEXT DEFAULT 'on_sale',
  created_at    TEXT NOT NULL
);

-- 多平台规格映射：同一规格在各平台侧的编码 / 售价 / 可售库存 / 同步状态。
-- 为什么要单独建表而不是给 skus 加一列 platform：
--   skus 是「规格本体」，平台无关；一个规格往往同时挂在 2~3 个平台店铺上，
--   各平台的 outer_id、活动价、分仓库存、同步状态都不同。若把 platform 塞进 skus，
--   同一规格就要复制多行，规格本体与上架信息耦合，改价改库存会互相踩踏。
--   这里用 (sku_id, platform) 唯一约束做映射，规格本体保持单行。
CREATE TABLE IF NOT EXISTS sku_platform_map (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  sku_id            INTEGER NOT NULL REFERENCES skus(id) ON DELETE CASCADE,
  product_id        INTEGER NOT NULL,     -- 冗余：便于按商品直接查询与级联清理
  platform          TEXT NOT NULL,        -- 天猫/抖音/京东/拼多多…
  platform_sku_code TEXT NOT NULL,        -- 平台侧商品编码（outer id）
  platform_price    REAL DEFAULT 0,       -- 平台侧售价（可与统一售价不同：活动价/佣金差异）
  platform_stock    INTEGER DEFAULT 0,    -- 平台侧可售库存（分仓占用）
  sync_status       TEXT DEFAULT 'pending', -- pending 待同步 | synced 已同步 | failed 同步失败 | offline 已下架
  last_sync_at      TEXT,
  created_at        TEXT NOT NULL,
  UNIQUE(sku_id, platform)
);

CREATE TABLE IF NOT EXISTS stock_logs (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  sku_id        INTEGER NOT NULL REFERENCES skus(id) ON DELETE CASCADE,
  product_id    INTEGER NOT NULL,
  change_qty    INTEGER NOT NULL,
  after_stock   INTEGER NOT NULL,
  reason        TEXT DEFAULT '',          -- 手工调整 | 批量导入 | 销售扣减 | 补货
  operator      TEXT DEFAULT '',
  created_at    TEXT NOT NULL
);

-- ============ 竞品公开数据 ============
CREATE TABLE IF NOT EXISTS competitors (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  platform      TEXT DEFAULT '',
  shop_name     TEXT DEFAULT '',
  title         TEXT NOT NULL,
  price         REAL DEFAULT 0,
  monthly_sales INTEGER DEFAULT 0,
  rating        REAL DEFAULT 0,
  review_count  INTEGER DEFAULT 0,
  params_json   TEXT DEFAULT '{}',        -- 公开参数：防晒指数/材质/克重…
  selling_points TEXT DEFAULT '[]',
  weak_points   TEXT DEFAULT '[]',        -- 公开评价中归纳的痛点
  url           TEXT DEFAULT '',
  captured_at   TEXT NOT NULL
);

-- ============ AI 商品诊断 ============
CREATE TABLE IF NOT EXISTS diagnoses (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  version       INTEGER DEFAULT 1,
  status        TEXT DEFAULT 'succeeded', -- running | succeeded | failed | adopted | archived
  engine        TEXT DEFAULT '',          -- 使用的模型/引擎
  data_json     TEXT DEFAULT '{}',        -- 结构化诊断结果
  rag_refs      TEXT DEFAULT '[]',        -- 引用的知识库片段
  trace_json    TEXT DEFAULT '[]',        -- Agent 执行轨迹
  ai_edited     INTEGER DEFAULT 0,        -- 是否被运营人员人工修改
  created_by    TEXT DEFAULT '',
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);

-- ============ 创意方案（主图方向 / 短视频分镜） ============
CREATE TABLE IF NOT EXISTS creatives (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  diagnosis_id  INTEGER REFERENCES diagnoses(id),
  kind          TEXT NOT NULL,            -- main_image | video_script
  round_no      INTEGER DEFAULT 1,
  title         TEXT NOT NULL,
  direction     TEXT DEFAULT '',
  content_json  TEXT DEFAULT '{}',
  status        TEXT DEFAULT 'draft',     -- draft | adopted | archived
  ai_edited     INTEGER DEFAULT 0,
  edited_by     TEXT DEFAULT '',
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);

-- ============ 异步生成任务 ============
CREATE TABLE IF NOT EXISTS gen_tasks (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  creative_id   INTEGER REFERENCES creatives(id),
  task_type     TEXT NOT NULL,            -- image | video
  title         TEXT DEFAULT '',
  prompt        TEXT DEFAULT '',
  params_json   TEXT DEFAULT '{}',
  status        TEXT NOT NULL DEFAULT 'pending', -- pending|running|succeeded|failed|timeout|canceled
  progress      INTEGER DEFAULT 0,
  retry_count   INTEGER DEFAULT 0,
  max_retry     INTEGER DEFAULT 2,
  timeout_sec   INTEGER DEFAULT 120,
  result_json   TEXT DEFAULT '{}',
  error_msg     TEXT DEFAULT '',
  engine        TEXT DEFAULT '',
  enqueued_at   TEXT NOT NULL,
  started_at    TEXT,
  finished_at   TEXT,
  heartbeat_at  TEXT,
  cancel_flag   INTEGER DEFAULT 0,
  not_before    TEXT,
  created_by    TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_task_status ON gen_tasks(status);

CREATE TABLE IF NOT EXISTS task_events (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id       INTEGER NOT NULL REFERENCES gen_tasks(id) ON DELETE CASCADE,
  status        TEXT NOT NULL,
  message       TEXT DEFAULT '',
  progress      INTEGER DEFAULT 0,
  created_at    TEXT NOT NULL
);

-- ============ 素材库 ============
CREATE TABLE IF NOT EXISTS assets (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  task_id       INTEGER REFERENCES gen_tasks(id),
  creative_id   INTEGER REFERENCES creatives(id),   -- 归属创意，用于版本归组
  version       INTEGER DEFAULT 1,        -- 同创意下的素材版本号（素材版本管理）
  kind          TEXT DEFAULT 'image',     -- image | video
  name          TEXT NOT NULL,
  file_path     TEXT DEFAULT '',
  mime          TEXT DEFAULT 'image/svg+xml',
  width         INTEGER DEFAULT 0,
  height        INTEGER DEFAULT 0,
  duration_sec  REAL DEFAULT 0,
  status        TEXT DEFAULT 'pending',   -- pending | approved | rejected | archived
  tags          TEXT DEFAULT '[]',
  meta_json     TEXT DEFAULT '{}',
  reviewed_by   TEXT DEFAULT '',
  reviewed_at   TEXT,
  review_note   TEXT DEFAULT '',
  created_at    TEXT NOT NULL
);

-- ============ 投放实验建议 ============
CREATE TABLE IF NOT EXISTS campaigns (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  creative_ids  TEXT DEFAULT '[]',
  title         TEXT NOT NULL,
  objective     TEXT DEFAULT '',
  scenario      TEXT DEFAULT '',
  audience_json TEXT DEFAULT '{}',
  bid_json      TEXT DEFAULT '{}',
  budget_json   TEXT DEFAULT '{}',
  ab_test_json  TEXT DEFAULT '{}',
  expected_json TEXT DEFAULT '{}',
  risk_level    TEXT DEFAULT 'medium',
  status        TEXT DEFAULT 'pending_approval', -- draft|pending_approval|approved|rejected|executed
  reviewed_by   TEXT DEFAULT '',
  reviewed_at   TEXT,
  review_note   TEXT DEFAULT '',
  source        TEXT DEFAULT 'ai',
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);

-- ============ 经营数据回填 ============
CREATE TABLE IF NOT EXISTS metrics (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  campaign_id   INTEGER REFERENCES campaigns(id),
  channel       TEXT DEFAULT '综合',
  period_start  TEXT NOT NULL,
  period_end    TEXT NOT NULL,
  impressions   INTEGER DEFAULT 0,
  clicks        INTEGER DEFAULT 0,
  conversions   INTEGER DEFAULT 0,
  gmv           REAL DEFAULT 0,
  spend         REAL DEFAULT 0,
  stock_left    INTEGER DEFAULT 0,
  expected_json TEXT DEFAULT '{}',
  source        TEXT DEFAULT 'manual',    -- manual | import
  note          TEXT DEFAULT '',
  created_by    TEXT DEFAULT '',
  created_at    TEXT NOT NULL
);

-- ============ 闭环复盘报告 ============
CREATE TABLE IF NOT EXISTS reviews (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  metrics_id    INTEGER REFERENCES metrics(id),
  title         TEXT NOT NULL,
  data_json     TEXT DEFAULT '{}',
  markdown      TEXT DEFAULT '',
  status        TEXT DEFAULT 'draft',     -- draft | published
  carried_to_diagnosis_id INTEGER,
  created_at    TEXT NOT NULL
);

-- ============ 批量导入批次 ============
CREATE TABLE IF NOT EXISTS import_batches (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  kind          TEXT NOT NULL,            -- product | sku | metrics
  filename      TEXT DEFAULT '',
  total_rows    INTEGER DEFAULT 0,
  ok_rows       INTEGER DEFAULT 0,
  error_rows    INTEGER DEFAULT 0,
  mapping_json  TEXT DEFAULT '{}',
  errors_json   TEXT DEFAULT '[]',
  status        TEXT DEFAULT 'preview',   -- preview | committed | rolled_back
  created_by    TEXT DEFAULT '',
  created_at    TEXT NOT NULL
);

-- ============ 系统配置 ============
CREATE TABLE IF NOT EXISTS app_settings (
  key           TEXT PRIMARY KEY,
  value_json    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  updated_by    TEXT DEFAULT ''
);

-- ============ 平台授权占位（脱敏） ============
CREATE TABLE IF NOT EXISTS platform_auths (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  platform      TEXT NOT NULL,
  merchant_hint TEXT DEFAULT '',          -- 脱敏商户标识，如 tmall_****8821
  auth_type     TEXT DEFAULT 'oauth_placeholder',
  credential_ref TEXT DEFAULT '',         -- 仅保存密钥引用/占位，不存明文
  status        TEXT DEFAULT 'not_configured',
  expire_at     TEXT,
  updated_at    TEXT NOT NULL
);

-- ============ RAG 知识库 ============
CREATE TABLE IF NOT EXISTS kb_documents (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  title         TEXT NOT NULL,
  category      TEXT DEFAULT '',
  source        TEXT DEFAULT '',
  content       TEXT NOT NULL,
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kb_chunks (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id        INTEGER NOT NULL REFERENCES kb_documents(id) ON DELETE CASCADE,
  seq           INTEGER NOT NULL,
  text          TEXT NOT NULL,
  embedding     TEXT DEFAULT '[]'
);

-- ============ 知识图谱提纯层（轻量版，对应课程的 Neo4j 位置） ============
-- scope 的作用等价于课程里的 item_name：隔离不同上下文下的同名实体，
-- 避免把「冷启动」在投放语境与商品语境下的两套含义混在图上。
-- 唯一索引在 graph._ensure_indexes() 中建立（放在重建时，容忍历史脏数据）。
CREATE TABLE IF NOT EXISTS kg_entities (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  scope         TEXT NOT NULL,             -- 归属上下文（文档标题）
  name          TEXT NOT NULL,             -- 规范实体名
  etype         TEXT DEFAULT 'CONCEPT',    -- 实体类型（闭集见 graph.ENTITY_TYPES）
  description   TEXT DEFAULT '',           -- 原文细节，保留步骤/警告的完整表述
  chunk_id      INTEGER,                   -- 反查原始切片，答案仍有原文作证据
  doc_id        INTEGER,
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kg_relations (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  scope         TEXT NOT NULL,
  head          TEXT NOT NULL,
  relation      TEXT NOT NULL,             -- 关系类型（闭集见 graph.RELATIONS）
  tail          TEXT NOT NULL,
  evidence      TEXT DEFAULT '',           -- 支撑该关系的原文片段
  chunk_id      INTEGER,
  doc_id        INTEGER,
  created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_kg_ent_name ON kg_entities(name);
CREATE INDEX IF NOT EXISTS idx_kg_rel_head ON kg_relations(scope, head);
CREATE INDEX IF NOT EXISTS idx_kg_rel_tail ON kg_relations(scope, tail);

-- ============ 操作审计 ============
CREATE TABLE IF NOT EXISTS audit_logs (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  actor         TEXT DEFAULT '',
  role          TEXT DEFAULT 'operator',
  action        TEXT NOT NULL,
  target_type   TEXT DEFAULT '',
  target_id     TEXT DEFAULT '',
  detail_json   TEXT DEFAULT '{}',
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_usage_logs (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  scene         TEXT NOT NULL,            -- diagnosis | main_image | video_script | campaign | review
  product_id    INTEGER,
  engine        TEXT DEFAULT '',
  latency_ms    INTEGER DEFAULT 0,
  ok            INTEGER DEFAULT 1,
  error_msg     TEXT DEFAULT '',
  created_at    TEXT NOT NULL
);
"""


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def get_conn() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        _local.conn = conn
        with _ALL_LOCK:
            _ALL_CONNS.append(conn)
    return conn


def close_all() -> None:
    """关闭所有线程已建立的连接（含工作线程），并合并 WAL 回主库文件。

    主要用于演示脚本收尾：不关闭连接时 Windows 无法删除临时存储目录。
    """
    with _ALL_LOCK:
        conns, _ALL_CONNS[:] = list(_ALL_CONNS), []
    for conn in conns:
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass
    if hasattr(_local, "conn"):
        _local.conn = None


def query(sql: str, params: Iterable[Any] = ()) -> list[dict]:
    cur = get_conn().execute(sql, tuple(params))
    return [dict(r) for r in cur.fetchall()]


def query_one(sql: str, params: Iterable[Any] = ()) -> dict | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def _commit(conn: sqlite3.Connection) -> None:
    """事务进行中则跳过提交，交由 transaction() 在结束时统一提交。"""
    if not getattr(_local, "tx_depth", 0):
        conn.commit()


@contextmanager
def transaction():
    """把一批写操作合成一个事务：任一步失败整体回滚。

    为什么需要：execute() 默认每条语句各自 commit，中途报错会留下"删了一半"的
    中间状态 —— 重置数据集时若某张表撞外键约束，前面几张表已经清空、后面没动，
    这种半成品比直接失败更难排查。这里借 sqlite3 的隐式事务（legacy 模式会在
    首条 DML 前自动 BEGIN），事务期间跳过逐条提交，结束时统一提交或回滚。
    暂不支持嵌套savepoint：内层回滚会把外层已做的改动一起撤销。
    """
    conn = get_conn()
    depth = getattr(_local, "tx_depth", 0)
    _local.tx_depth = depth + 1
    try:
        yield conn
    except Exception:
        _local.tx_depth = depth
        conn.rollback()
        raise
    else:
        _local.tx_depth = depth
        _commit(conn)


def execute(sql: str, params: Iterable[Any] = ()) -> int:
    conn = get_conn()
    cur = conn.execute(sql, tuple(params))
    _commit(conn)
    return cur.lastrowid or cur.rowcount


def executemany(sql: str, seq: Iterable[Iterable[Any]]) -> None:
    conn = get_conn()
    conn.executemany(sql, [tuple(s) for s in seq])
    _commit(conn)


def execute_affected(sql: str, params: Iterable[Any] = ()) -> int:
    """执行写操作并返回受影响行数（用于原子抢占任务等场景）。"""
    conn = get_conn()
    cur = conn.execute(sql, tuple(params))
    _commit(conn)
    return cur.rowcount


def jload(raw: Any, default: Any = None):
    if raw is None or raw == "":
        return default if default is not None else {}
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return default if default is not None else {}


def jdump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


# 轻量前向迁移：为已存在的旧库补齐后加字段（CREATE TABLE IF NOT EXISTS 不会改动已有表）
_MIGRATIONS: list[tuple[str, str, str]] = [
    ("assets", "creative_id", "INTEGER REFERENCES creatives(id)"),
    ("assets", "version", "INTEGER DEFAULT 1"),
]


def _migrate() -> None:
    for table, column, decl in _MIGRATIONS:
        try:
            cols = {r["name"] for r in query(f"PRAGMA table_info({table})")}
        except Exception:
            continue
        if not cols or column in cols:
            continue
        try:
            execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
            print(f"     [迁移] {table}.{column} 已补齐")
        except Exception as exc:  # 迁移失败不应阻塞启动
            print(f"     [迁移] {table}.{column} 失败：{exc}")


def init_db() -> None:
    conn = get_conn()
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    _migrate()
    # 写入默认系统配置（仅首次）
    for key, val in DEFAULT_SETTINGS.items():
        row = query_one("SELECT key FROM app_settings WHERE key=?", (key,))
        if not row:
            execute(
                "INSERT INTO app_settings(key, value_json, updated_at, updated_by) VALUES(?,?,?,?)",
                (key, jdump(val), now(), "system"),
            )


def get_setting(key: str) -> dict:
    row = query_one("SELECT value_json FROM app_settings WHERE key=?", (key,))
    if not row:
        return dict(DEFAULT_SETTINGS.get(key, {}))
    merged = dict(DEFAULT_SETTINGS.get(key, {}))
    merged.update(jload(row["value_json"], {}))
    return merged


def set_setting(key: str, value: dict, actor: str = "system") -> dict:
    merged = dict(DEFAULT_SETTINGS.get(key, {}))
    merged.update(value or {})
    existing = query_one("SELECT key FROM app_settings WHERE key=?", (key,))
    if existing:
        execute(
            "UPDATE app_settings SET value_json=?, updated_at=?, updated_by=? WHERE key=?",
            (jdump(merged), now(), actor, key),
        )
    else:
        execute(
            "INSERT INTO app_settings(key, value_json, updated_at, updated_by) VALUES(?,?,?,?)",
            (key, jdump(merged), now(), actor),
        )
    return merged


def audit(
    actor: str,
    role: str,
    action: str,
    target_type: str = "",
    target_id: Any = "",
    detail: Any = None,
):
    execute(
        "INSERT INTO audit_logs(actor, role, action, target_type, target_id, detail_json, created_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (
            actor,
            role,
            action,
            target_type,
            str(target_id or ""),
            jdump(detail or {}),
            now(),
        ),
    )


def log_ai_usage(
    scene: str,
    product_id: int | None,
    engine: str,
    latency_ms: int,
    ok: bool,
    err: str = "",
):
    execute(
        "INSERT INTO ai_usage_logs(scene, product_id, engine, latency_ms, ok, error_msg, created_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (scene, product_id, engine, latency_ms, 1 if ok else 0, err, now()),
    )
