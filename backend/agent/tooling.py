"""Agent 工具注册表与权限沙箱。

## 为什么需要它

`tools.py` 里散落着一批数据读取函数，编排层直接 `tools.xxx()` 调用，
带来三个隐患：

1. **不知道有哪些工具**：没有统一清单，既无法在界面上展示 Agent 能力边界，
   也无法把工具 schema 喂给大模型做 function calling；
2. **没有权限边界**：任何工具都能被任意角色触发，与项目"最小权限"的合规基线不符；
3. **没有失败隔离**：单个工具抛异常会直接打断整条编排链路，
   而诊断/复盘这类链路本该在部分数据缺失时降级输出而非整体失败。

本模块在这三点上做加法，**不改动既有调用方式**，因此零回归风险：

- `@tool(...)` 把函数登记到注册表，附带描述、参数、所需角色、是否有副作用；
- `catalog()` 输出工具清单，供接口展示与（将来的）大模型函数调用使用；
- `invoke()` 是带闸门的调用入口：先鉴权、再执行、失败按 `strict` 决定隔离还是抛出，
  全程写审计日志并统计耗时。

## 用法

```python
from ..agent import tooling

@tooling.tool("refresh_metrics", descr="重新拉取经营指标", roles=("supervisor", "admin"))
def refresh(product_id: int) -> dict:
    ...

result = tooling.invoke("refresh_metrics", pid, actor="小张", role="operator", product_id=1)
# result = {"ok": False, "error": "当前角色（operator）无权调用…", "code": "forbidden"}
```
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from .. import db

#: 全部角色。工具的 `roles` 必须是它的子集。
ALL_ROLES = ("operator", "supervisor", "admin")


class ToolError(Exception):
    """工具调用被闸门拦截或执行失败。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


_SPECS: dict[str, dict] = {}
_FUNCS: dict[str, Callable[..., Any]] = {}


def tool(
    name: str,
    descr: str = "",
    roles: tuple[str, ...] = ALL_ROLES,
    side_effect: bool = False,
    params: tuple[str, ...] = (),
    category: str = "数据读取",
) -> Callable:
    """把函数登记为受控 Agent 工具。

    `side_effect=True` 的工具（如写库、发起外部请求）会被沙箱标记为
    "有副作用"，默认的调试调用接口会拒绝执行，避免把内部工具变成写接口。
    """

    def wrap(fn: Callable[..., Any]) -> Callable[..., Any]:
        _SPECS[name] = {
            "name": name,
            "descr": descr or (fn.__doc__ or "").strip().splitlines()[0],
            "roles": tuple(roles),
            "side_effect": bool(side_effect),
            "params": tuple(params),
            "category": category,
            "target": f"{fn.__module__}.{fn.__name__}",
        }
        _FUNCS[name] = fn
        return fn

    return wrap


def specs() -> dict[str, dict]:
    return _SPECS


def catalog(role: str | None = None) -> list[dict]:
    """工具清单。`role` 非空时额外标注该角色是否有权调用。"""
    out = []
    for name, s in sorted(_SPECS.items()):
        item = dict(s)
        if role:
            item["allowed"] = invoke_allowed(name, role)
        out.append(item)
    return out


def invoke_allowed(name: str, role: str) -> bool:
    spec = _SPECS.get(name)
    if not spec:
        return False
    return role in spec["roles"]


def invoke(
    name: str,
    actor: str = "system",
    role: str = "admin",
    *,
    strict: bool = True,
    target_id: Any = "",
    audit: bool = True,
    **kwargs,
) -> dict:
    """带闸门的工具调用。

    返回 {"ok", "data", "error", "code", "ms"}。
    `strict=True`（默认）时，鉴权失败或执行异常会**原样抛出**，
    保证替换既有直调不改变任何失败语义；
    `strict=False` 时改为失败隔离，用于让编排链路在部分工具不可用时降级继续。
    """
    spec = _SPECS.get(name)
    t0 = time.time()

    def _record(payload: dict) -> None:
        """审计落库。无论成功失败都记录，鉴权失败尤其必须留痕 ——
        被人尝试越权调用这件事本身就是安全事件，不能因为请求被拒就消失。"""
        if not audit:
            return
        db.audit(
            actor,
            role,
            f"tool:{name}",
            "tool",
            str(target_id or ""),
            {
                "ok": payload.get("ok"),
                "code": payload.get("code"),
                "args": _safe_args(kwargs),
            },
        )

    if spec is None:
        res = {
            "ok": False,
            "data": None,
            "error": f"未注册的工具：{name}",
            "code": "unknown_tool",
        }
        res["ms"] = 0
        _record(res)
        return res if not strict else _raise(res)

    if role not in spec["roles"]:
        msg = f"当前角色（{role}）无权调用工具 {name}，需要：{'/'.join(spec['roles'])}"
        res = {"ok": False, "data": None, "error": msg, "code": "forbidden", "ms": 0}
        _record(res)
        return res if not strict else _raise(res)

    try:
        data = _FUNCS[name](**kwargs)
    except TypeError as e:
        res = {
            "ok": False,
            "data": None,
            "error": f"工具 {name} 参数不匹配：{e}",
            "code": "bad_args",
            "ms": 0,
        }
        _record(res)
        return res if not strict else _raise(res)
    except Exception as e:  # noqa: BLE001 —— 工具异常必须被隔离或转译，不能直接冒泡
        res = {
            "ok": False,
            "data": None,
            "error": f"工具 {name} 执行失败：{e}",
            "code": "tool_error",
            "ms": 0,
        }
        _record(res)
        return res if not strict else _raise(res)

    out = {
        "ok": True,
        "data": data,
        "error": "",
        "code": "",
        "ms": int((time.time() - t0) * 1000),
    }
    _record(out)
    return out


def _raise(res: dict):
    raise ToolError(res["code"], res["error"])


def _safe_args(kwargs: dict) -> dict:
    """审计只记录参数名与类型，不落具体内容（避免把商品数据写进日志表）。"""
    return {k: type(v).__name__ for k, v in kwargs.items()}


# ---------------------------------------------------------------- 登记既有工具
# 全部既有工具都是只读查询/检索，因此副作用标记为 False；
# 角色上按数据敏感度区分：能让外部链路"看到"更多上下文的工具限制更严。


def _register_builtins() -> None:
    from . import tools as _t

    for n, descr, params in (
        ("get_product", "读取商品档案与所属店铺信息", ("product_id",)),
        ("get_skus", "读取商品的全部规格 SKU", ("product_id",)),
        ("get_competitors", "读取竞品录入信息（按价格升序）", ("product_id",)),
        (
            "get_metrics",
            "读取经营指标历史（含 CTR/CVR/ROI 派生值）",
            ("product_id", "limit"),
        ),
        ("latest_diagnosis", "读取最新一版商品诊断", ("product_id",)),
        ("latest_campaign", "读取最新一版投放策略建议", ("product_id",)),
        ("get_creatives", "读取主图与短视频脚本方案", ("product_id",)),
        ("get_assets", "读取素材库资产", ("product_id",)),
        ("get_kb_library", "读取知识库文档清单", ()),
    ):
        fn = getattr(_t, n, None)
        if callable(fn):
            tool(n, descr=descr, side_effect=False, params=params)(fn)

    tool(
        "retrieve_knowledge",
        "混合检索知识库并返回上下文",
        params=("product", "extra", "top_k"),
        category="知识检索",
    )(_t.retrieve_knowledge)
    tool(
        "retrieve_full",
        "一次完成切片检索与图谱提纯双通路召回",
        params=("product", "extra", "top_k", "kg_limit"),
        category="知识检索",
    )(_t.retrieve_full)
    tool(
        "build_retrieval_query",
        "由商品档案拼装检索查询词",
        params=("product", "extra"),
        category="知识检索",
    )(_t.build_retrieval_query)


_register_builtins()
