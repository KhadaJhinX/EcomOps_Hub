"""经营派生指标的唯一实现。

## 为什么要有这个文件

CTR / CVR / ROI 这类**派生指标**的口径，此前散落在四处各自内联实现：

- `backend/routes/dashboard.py`（大盘 KPI、趋势行、店铺卡）
- `backend/agent/tools.py`（Agent 取数）
- `backend/agent/offline_engine.py`（复盘推演，自带一个局部 `_pct`）
- `backend/agent/offline_engine.py` 内的 ROI

一旦口径要调整（比如 ROI 改成毛利口径、CVR 改成按成交订单而非转化数），
分散实现必然出现"大盘显示 4.2、复盘报告写 4.3"这种最难排查的不一致。
因此收敛为**唯一实现**，其余模块一律调用本模块。

同时统一了边界行为：**分母为 0 或缺失时返回 0.0**，
而不是抛 `ZeroDivisionError` 或返回 `None` 让前端拿到 null。
"""

from __future__ import annotations


def ratio(numerator, denominator, digits: int = 2) -> float:
    """安全比值：分母为 0 / None 时返回 0.0。"""
    n, d = float(numerator or 0), float(denominator or 0)
    return round(n / d, digits) if d else 0.0


def pct(numerator, denominator, digits: int = 2) -> float:
    """安全百分比：与 `ratio(n, d) * 100` 等价，但只在最后一步取整，
    避免先四舍五入比值再乘 100 带来的二次舍入误差。"""
    n, d = float(numerator or 0), float(denominator or 0)
    return round(n / d * 100, digits) if d else 0.0


def cpc(spend, clicks, digits: int = 2) -> float:
    """单次点击成本。"""
    return ratio(spend, clicks, digits)


def aov(gmv, conversions, digits: int = 2) -> float:
    """客单价（订单均价）。"""
    return ratio(gmv, conversions, digits)


def derive(row: dict, prefix: str = "") -> dict:
    """在 dict 上就地补齐 CTR / CVR / ROI / CPC / AOV。

    `prefix` 用于生成 `ctr_30d` 这类带周期后缀的字段，
    保证同一口径在不同命名下取值也完全一致。
    """
    row[f"{prefix}ctr"] = pct(row.get("clicks"), row.get("impressions"))
    row[f"{prefix}cvr"] = pct(row.get("conversions"), row.get("clicks"))
    row[f"{prefix}roi"] = ratio(row.get("gmv"), row.get("spend"))
    row[f"{prefix}cpc"] = cpc(row.get("spend"), row.get("clicks"))
    row[f"{prefix}aov"] = aov(row.get("gmv"), row.get("conversions"))
    return row
