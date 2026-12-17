"""全局路径与运行参数配置。"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent  # EcomOps_Hub/
BACKEND_DIR = BASE_DIR / "backend"
FRONTEND_DIR = BASE_DIR / "frontend"
DATA_DIR = BASE_DIR / "data"
KB_DIR = DATA_DIR / "kb"
TEMPLATE_DIR = DATA_DIR / "templates"
# 存储根目录可用 ECOMOPS_STORAGE_DIR 覆盖（演示脚本据此使用隔离的临时目录，保证可重复运行）
STORAGE_DIR = Path(os.environ.get("ECOMOPS_STORAGE_DIR") or (BASE_DIR / "storage"))
ASSET_DIR = STORAGE_DIR / "assets"
DB_PATH = Path(os.environ.get("ECOMOPS_DB_PATH") or (STORAGE_DIR / "ecomops_hub.db"))

for _d in (DATA_DIR, KB_DIR, TEMPLATE_DIR, STORAGE_DIR, ASSET_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ---- 异步任务调度默认参数（可在「系统与服务配置页」动态覆盖）----
DEFAULT_SETTINGS = {
    "llm": {
        "provider": "offline",  # offline | openai_compatible
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "model": "gpt-4o-mini",
        "temperature": 0.4,
        "max_tokens": 4096,
        "timeout_sec": 90,
        "enabled": True,
    },
    "image_service": {
        "provider": "offline",  # offline | http_json
        "base_url": "",
        "api_key": "",
        "model": "image-gen-v1",
        "size": "1024x1024",
        "timeout_sec": 60,
        "simulated_latency_sec": 3,
        "enabled": True,
    },
    "video_service": {
        "provider": "offline",
        "base_url": "",
        "api_key": "",
        "model": "video-gen-v1",
        "duration_sec": 15,
        "timeout_sec": 180,
        "simulated_latency_sec": 6,
        "enabled": True,
    },
    "rag": {
        "provider": "local",  # local | openai_compatible
        "base_url": "",
        "api_key": "",
        "embedding_model": "text-embedding-3-small",
        "top_k": 5,
        "chunk_size": 320,
        "chunk_overlap": 60,
        # 偏离权重由离线网格搜索得出（tests/tune_rag.py，评测集 data/eval/qa.csv）。
        # 0.05~0.40 是同一指标平台，这里取平台右端 0.40：
        # 既吃到 BM25 对关键词命中的敏感度，又保住 40% 语义通道，
        # 避免为评测集分数把混合检索退化成纯稀疏检索。
        "hybrid_alpha": 0.40,  # 向量权重，BM25 权重 = 1 - alpha
        # BM25 超参：网格搜索显示二者在本语料上不敏感，沿用标准经验值
        "bm25_k1": 1.5,
        "bm25_b": 0.75,
        # 稠密通道索引：flat（精确全量）| ivf（近似倒排，语料上万后可切换）
        "vector_store": "flat",
    },
    "queue": {
        "max_concurrency": 2,  # 并行工作线程数（并发配额）
        "max_retry": 2,  # 失败自动重试次数
        "retry_backoff_sec": 2,
        "poll_interval_sec": 0.5,
        "heartbeat_sec": 3,
        "task_timeout_sec": 120,  # 超时回收阈值
    },
    "compliance": {
        "allow_auto_ad_launch": False,  # 硬开关：严禁自动创建广告计划/扣费
        "allow_plaintext_credential": False,
        "require_approval_for_campaign": True,
    },
}

# 允许写入的敏感字段白名单校验（合规：禁止保存明文密码 / Cookie）
FORBIDDEN_CREDENTIAL_KEYS = {
    "password",
    "passwd",
    "pwd",
    "cookie",
    "cookies",
    "session",
    "access_token",
    "refresh_token",
    "secret",
    "private_key",
    "登录密码",
    "密码",
}
