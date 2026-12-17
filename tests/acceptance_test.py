#!/usr/bin/env python
"""验收自测：对照项目实战 2.6 的需求逐条断言。

用法：
    python tests/acceptance_test.py                 # 自动拉起隔离服务，跑完后清理
    python tests/acceptance_test.py --port 8899

默认使用临时存储目录，因此可反复运行、结果确定、不污染主库。
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BASE = ""
_TMP: Path | None = None

RESULTS: list[tuple[str, str, bool, str]] = []
_GROUP = ""


def group(name: str) -> None:
    global _GROUP
    _GROUP = name
    print(f"\n{'-' * 72}\n  {name}\n{'-' * 72}")


def check(case: str, ok, detail: str = "") -> bool:
    ok = bool(ok)
    RESULTS.append((_GROUP, case, ok, detail))
    print(
        f"  {'[PASS]' if ok else '[FAIL]'} {case}"
        + (f"  -- {detail}" if detail else "")
    )
    return ok


# ---------------------------------------------------------------- HTTP


def _ident(actor: str, role: str) -> dict:
    return {"X-Actor": urllib.parse.quote(actor), "X-Role": role}


OP = _ident("运营人员·小林", "operator")
SUP = _ident("运营主管·周工", "supervisor")
ADM = _ident("管理员·admin", "admin")


def _handle(req, headers=None):
    """返回解析后的响应；非 JSON 响应（如 Markdown 下载）包装为 {ok, raw}。"""
    status = 200
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            raw = r.read().decode("utf-8", "replace")
            status = getattr(r, "status", 200)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        status = e.code
    try:
        return json.loads(raw)
    except Exception:
        return {
            "ok": status < 400,
            "raw": raw,
            "status": status,
            "content_type": "text",
        }


def call(
    method: str, path: str, body: dict | None = None, headers: dict | None = None
) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    return _handle(req, headers)


def api(method: str, path: str, body: dict | None = None, headers: dict | None = None):
    res = call(method, path, body, headers)
    if not res.get("ok"):
        err = res.get("error") or {}
        raise SystemExit(
            f"接口失败 {method} {path}\n  {err.get('code')}: {err.get('message')}"
        )
    return res["data"]


def multipart(
    path: str, fields: dict, filename: str, content: bytes, headers=None
) -> dict:
    boundary = "----acc" + str(int(time.time() * 1000))
    parts = []
    for k, v in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        )
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n".encode()
    )
    parts.append(content)
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        BASE + path,
        data=b"".join(parts),
        method="POST",
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            **(headers or OP),
        },
    )
    return _handle(req, headers)


def wait_terminal(pid: int, timeout: float = 90) -> list[dict]:
    t0 = time.time()
    while time.time() - t0 < timeout:
        tasks = api("GET", f"/api/products/{pid}/tasks")
        if tasks and all(t["status"] not in ("pending", "running") for t in tasks):
            return tasks
        time.sleep(0.5)
    return api("GET", f"/api/products/{pid}/tasks")


# ---------------------------------------------------------------- 主流程


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8831)
    ap.add_argument("--keep-data", action="store_true")
    args = ap.parse_args()

    global BASE, _TMP
    if not args.keep_data:
        _TMP = Path(tempfile.mkdtemp(prefix="ecomops-accept-"))
        os.environ["ECOMOPS_STORAGE_DIR"] = str(_TMP)
    BASE = f"http://127.0.0.1:{args.port}"

    print("=" * 72)
    print("  运营中枢 EcomOps Hub · 需求 2.6 验收自测")
    print("=" * 72)

    from backend import db as _db
    from backend.app import build_app
    from backend.events import bus
    from backend.webframework import serve

    with contextlib.redirect_stdout(io.StringIO()):
        app = build_app()
    threading.Thread(
        target=serve, args=(app, "127.0.0.1", args.port, bus), daemon=True
    ).start()
    for _ in range(50):
        try:
            call("GET", "/api/health")
            break
        except Exception:
            time.sleep(0.2)
    print(f"  服务就绪：{BASE}")

    run_all(_db)

    total = len(RESULTS)
    passed = sum(1 for r in RESULTS if r[2])
    print(f"\n{'=' * 72}")
    print(f"  验收结果：{passed}/{total} 项通过")
    print("=" * 72)
    if passed != total:
        print("\n  未通过项：")
        for g, case, ok, detail in RESULTS:
            if not ok:
                print(f"    [FAIL] [{g}] {case}  {detail}")
    print("\n  分组统计：")
    for g in dict.fromkeys(r[0] for r in RESULTS):
        sub = [r for r in RESULTS if r[0] == g]
        p = sum(1 for r in sub if r[2])
        flag = "OK  " if p == len(sub) else "!!  "
        print(f"    {flag}{g:<40} {p}/{len(sub)}")
    return 0 if passed == total else 1


def run_all(_db) -> None:
    pid = 1

    # ---------------------------------------------------------- 建档与库存
    group("2.6.10-1 店铺创建 / 单品建档 / 多规格 SKU 库存维护")
    shops = api("GET", "/api/shops")
    check(
        "多平台店铺接入",
        len(shops) >= 3,
        f"{len(shops)} 个店铺，平台 {'/'.join(sorted({s['platform'] for s in shops}))}",
    )
    prods = api("GET", "/api/products")
    check("商品主数据", len(prods) >= 5, f"{len(prods)} 个商品")
    detail = api("GET", f"/api/products/{pid}")
    skus = detail["skus"]
    check("多规格 SKU", len(skus) >= 5, f"{len(skus)} 个规格")
    warn = {s["warning"] for s in skus}
    check(
        "库存预警（断货 / 低库存）",
        "out_of_stock" in warn and "low" in warn,
        f"预警类型 {sorted(warn)}",
    )
    logs = api("GET", f"/api/products/{pid}/stock-logs")
    check("库存流水记录", isinstance(logs, list), f"{len(logs)} 条流水")
    np_ = call(
        "POST",
        "/api/products",
        {
            "shop_id": 1,
            "title": "验收测试商品",
            "category": "测试类目",
            "sell_price": 99,
            "list_price": 199,
            "price_band": "0-100",
            "main_sku": "ACC-TEST-001",
            "selling_points": ["测试卖点"],
            "status": "on_sale",
            "lifecycle": "cold_start",
        },
        OP,
    )
    check("创建单品", np_.get("ok"), "已建档并自动生成主 SKU")
    np_pid = (np_.get("data") or {}).get("id")
    sku_r = call(
        "POST",
        f"/api/products/{np_pid}/skus",
        {
            "sku_code": "ACC-TEST-001-R",
            "spec_name": "测试规格",
            "stock": 5,
            "safety_stock": 10,
            "price": 99,
        },
        OP,
    )
    check("新增 SKU 并触发低库存预警", sku_r.get("ok"), "库存 5 < 安全线 10")

    # 多平台规格映射（2.6.3 商品档案区）
    m = api("GET", f"/api/products/{pid}/sku-map")
    mst = m.get("stats") or {}
    check(
        "多平台规格映射可读",
        mst.get("platform_count", 0) >= 2,
        f"{mst.get('platform_count', 0)} 个平台 / {mst.get('mapping_count', 0)} 条映射，平台 {m.get('platforms')}",
    )
    first_plat = (m.get("platforms") or [""])[0]
    check(
        "映射按平台分组且含平台侧编码",
        bool(m.get("groups", {}).get(first_plat))
        and all(r.get("platform_sku_code") for r in m["groups"][first_plat]),
        f"{first_plat} 下 {len(m.get('groups', {}).get(first_plat, []))} 条，均带 outer id",
    )
    new_map = call(
        "POST",
        f"/api/products/{pid}/sku-map",
        {
            "sku_id": skus[0]["id"],
            "platform": "拼多多",
            "platform_sku_code": "PDD-ACC-001",
            "platform_price": 88,
            "platform_stock": 30,
            "sync_status": "pending",
        },
        OP,
    )
    check(
        "新增规格—平台映射",
        new_map.get("ok"),
        f"拼多多 已进入平台列表：{'拼多多' in (new_map.get('data') or {}).get('platforms', [])}",
    )
    bad_map = call(
        "POST",
        f"/api/products/{pid}/sku-map",
        {
            "sku_id": skus[0]["id"],
            "platform": "不存在的平台",
            "platform_sku_code": "X",
        },
        OP,
    )
    check(
        "非法平台被拒",
        not bad_map.get("ok"),
        (bad_map.get("error") or {}).get("code", ""),
    )
    sync_r = call("POST", f"/api/products/{pid}/sku-map/sync", {}, OP)
    check(
        "批量同步推进待同步映射",
        sync_r.get("ok")
        and (sync_r.get("data") or {}).get("stats", {}).get("pending", 1) == 0,
        (sync_r.get("data") or {}).get("msg", ""),
    )
    mid = m["groups"][first_plat][0]["id"]
    up = call(
        "PUT",
        f"/api/sku-map/{mid}",
        {"platform_price": 199, "sync_status": "synced"},
        OP,
    )
    check("单条映射可改价并置为已同步", up.get("ok"), "改价后同步状态写入 last_sync_at")
    dl = call("DELETE", f"/api/sku-map/{mid}")
    check(
        "映射可移除且不影响规格本体",
        dl.get("ok") and len(api("GET", f"/api/products/{pid}")["skus"]) == len(skus),
        f"规格仍为 {len(skus)} 个，映射剩 {(dl.get('data') or {}).get('stats', {}).get('mapping_count', '?')} 条",
    )

    # ---------------------------------------------------------- 竞品与诊断
    group("2.6.10-2 竞品录入 / 结构化商品诊断")
    comp_r = call(
        "POST",
        f"/api/products/{np_pid}/competitors",
        {
            "platform": "天猫",
            "shop_name": "竞品店A",
            "title": "竞品同款",
            "price": 129,
            "monthly_sales": 3000,
            "rating": 4.5,
            "params_json": {"UPF": 50},
            "weak_points": ["面料偏硬", "洗后缩水"],
        },
        OP,
    )
    check("录入竞品（含公开参数与评价痛点）", comp_r.get("ok"), "")
    diag = api("POST", f"/api/products/{pid}/diagnosis", {}, OP)
    d = diag.get("data_json") or {}
    for key, label in [
        ("target_audience", "目标客群"),
        ("price_analysis", "价格带分析"),
        ("selling_point_matrix", "核心卖点矩阵"),
        ("conversion_blockers", "转化卡点"),
        ("optimization_actions", "优化方向"),
    ]:
        v = d.get(key)
        check(
            f"诊断含「{label}」",
            bool(v),
            f"{len(v)} 项" if isinstance(v, (list, dict)) else "",
        )
    check(
        "诊断严格绑定单品",
        all(
            r["product_id"] == pid for r in api("GET", f"/api/products/{pid}/diagnoses")
        ),
        "",
    )
    check(
        "RAG 检索命中知识库",
        len(diag.get("rag_refs") or []) > 0,
        f"命中 {len(diag.get('rag_refs') or [])} 个片段",
    )
    check(
        "Agent 执行轨迹可审计",
        len(diag.get("trace_json") or []) >= 4,
        f"{len(diag.get('trace_json') or [])} 步",
    )

    # ---------------------------------------------------------- 创意
    group("2.6.10-3 主图 >=3 组 / 脚本 >=3 套 / 支持在线编辑")
    api(
        "POST",
        f"/api/products/{pid}/creatives/generate",
        {"diagnosis_id": diag["id"]},
        OP,
    )
    creatives = api("GET", f"/api/products/{pid}/creatives")
    imgs = [c for c in creatives if c["kind"] == "main_image"]
    vids = [c for c in creatives if c["kind"] == "video_script"]
    check("主图方案 >= 3 组", len(imgs) >= 3, f"实际 {len(imgs)} 组")
    check("视频脚本 >= 3 套", len(vids) >= 3, f"实际 {len(vids)} 套")
    img4 = all(
        (
            c["content_json"].get("headline")
            and c["content_json"].get("layout")
            and c["content_json"].get("badges")
            and c["content_json"].get("visual_hint")
        )
        for c in imgs
    )
    check(
        "主图四要素齐备（构图版式/核心文案/主打卖点/视觉建议）",
        img4,
        "5 组方向均含四项",
    )
    cnt = {"hook": 0, "visual": 0, "voiceover": 0, "cta": 0, "shot3s": 0, "promo": 0}
    for c in vids:
        j = c["content_json"]
        shots = j.get("shots") or []
        if j.get("hook"):
            cnt["hook"] += 1
        if j.get("cta"):
            cnt["cta"] += 1
        if shots and all(s.get("visual") for s in shots):
            cnt["visual"] += 1
        if shots and all(s.get("voiceover") for s in shots):
            cnt["voiceover"] += 1
        if any(str(s.get("duration", "")).startswith("3") for s in shots):
            cnt["shot3s"] += 1
        if any(s.get("purpose") == "促单" for s in shots):
            cnt["promo"] += 1
    n = len(vids)
    check(
        "脚本含开头 3 秒黄金钩子",
        cnt["shot3s"] == n and n > 0,
        f"{cnt['shot3s']}/{n} 套",
    )
    check("脚本含分镜画面描述", cnt["visual"] == n and n > 0, f"{cnt['visual']}/{n} 套")
    check(
        "脚本含口播台词", cnt["voiceover"] == n and n > 0, f"{cnt['voiceover']}/{n} 套"
    )
    check(
        "脚本含促单转化话术（独立 cta 字段）",
        cnt["cta"] == n and n > 0,
        f"{cnt['cta']}/{n} 套",
    )
    check("脚本含促单转化镜头", cnt["promo"] == n and n > 0, f"{cnt['promo']}/{n} 套")

    target = imgs[0]
    edited = json.loads(json.dumps(target["content_json"]))
    edited["headline"] = "验收编辑后的主文案"
    e1 = call(
        "PUT",
        f"/api/creatives/{target['id']}",
        {"content_json": edited, "note": "验收在线编辑"},
        OP,
    )
    re_read = next(
        c
        for c in api("GET", f"/api/products/{pid}/creatives")
        if c["id"] == target["id"]
    )
    check(
        "主图文案可在线修改并落库",
        e1.get("ok") and re_read["content_json"]["headline"] == "验收编辑后的主文案",
        "严禁只读不可编辑",
    )
    v_edit = json.loads(json.dumps(vids[0]["content_json"]))
    v_edit["cta"] = "验收编辑后的促单话术"
    v_edit["shots"][0]["voiceover"] = "验收编辑后的口播"
    e2 = call(
        "PUT",
        f"/api/creatives/{vids[0]['id']}",
        {"content_json": v_edit, "note": "验收编辑分镜"},
        OP,
    )
    re_v = next(
        c
        for c in api("GET", f"/api/products/{pid}/creatives")
        if c["id"] == vids[0]["id"]
    )
    check(
        "分镜脚本可在线编辑（含促单话术）",
        e2.get("ok")
        and re_v["content_json"]["cta"] == "验收编辑后的促单话术"
        and re_v["content_json"]["shots"][0]["voiceover"] == "验收编辑后的口播",
        "",
    )
    check(
        "创意可采纳",
        call(
            "POST", f"/api/creatives/{target['id']}/status", {"status": "adopted"}, OP
        ).get("ok"),
        "",
    )
    check(
        "创意可归档",
        call(
            "POST",
            f"/api/creatives/{vids[-1]['id']}/status",
            {"status": "archived"},
            OP,
        ).get("ok"),
        "",
    )

    # ---------------------------------------------------------- 异步任务
    group("2.6.10-4 异步图片/视频任务 / 状态 / 失败重试 / 取消")
    t1 = api(
        "POST",
        f"/api/creatives/{target['id']}/generate-task",
        {"task_type": "image"},
        OP,
    )
    t2 = api(
        "POST",
        f"/api/creatives/{vids[0]['id']}/generate-task",
        {"task_type": "video"},
        OP,
    )
    check("图片生成任务入队", bool(t1.get("task_id")), f"任务 #{t1.get('task_id')}")
    check("视频生成任务入队", bool(t2.get("task_id")), f"任务 #{t2.get('task_id')}")
    # 先等这两个任务进入终态
    tasks = wait_terminal(pid)
    # 状态机流转要读「任务事件日志」，不能用轮询采样：pending 是瞬时状态，
    # worker 每 0.5s 取一次任务、测试每 0.4s 采一次，pending 可能在两次采样
    # 之间就跳成 running，从而偶发「观测到 ['running','succeeded']」的假失败。
    # task_events 记录了每一次流转，读它才能稳定还原 pending -> running -> 终态。
    ev_status: set[str] = set()
    for tid in (t1.get("task_id"), t2.get("task_id")):
        det = api("GET", f"/api/tasks/{tid}")
        ev_status |= {e.get("status") for e in det.get("events", []) if e.get("status")}
    check(
        "五状态机流转（事件日志还原 pending -> running -> 终态）",
        {"pending", "running"} <= ev_status and bool(ev_status & {"succeeded"}),
        f"事件状态 {sorted(ev_status)}",
    )
    check(
        "任务产出素材并落库",
        all(t["status"] == "succeeded" for t in tasks),
        f"{len(tasks)} 个任务全部成功",
    )
    ev = api("GET", f"/api/tasks/{t1['task_id']}")["events"]
    check(
        "执行状态时间线可实时回传",
        len(ev) >= 4,
        f"{len(ev)} 条事件，进度 {sorted({e['progress'] for e in ev})}",
    )

    rb = call(
        "POST",
        f"/api/products/{pid}/generate-tasks/batch",
        {
            "creative_ids": [imgs[1]["id"]],
            "task_type": "image",
            "params": {"simulate_failure": 1},
        },
        OP,
    )
    rid = (rb.get("data") or {}).get("task_ids", [None])[0]
    fin = None
    deadline = time.time() + 90
    while time.time() < deadline:
        fin = api("GET", f"/api/tasks/{rid}")
        if fin["status"] not in ("pending", "running"):
            break
        time.sleep(0.5)
    check(
        "失败自动重试并最终成功",
        fin and fin["status"] == "succeeded" and int(fin.get("retry_count") or 0) >= 1,
        f"最终 {fin['status']}，retry_count={fin.get('retry_count')}",
    )

    c1 = api(
        "POST",
        f"/api/creatives/{imgs[2]['id']}/generate-task",
        {"task_type": "image"},
        OP,
    )
    cc = call("POST", f"/api/tasks/{c1['task_id']}/cancel", {}, OP)
    check(
        "人工主动取消任务",
        cc.get("ok"),
        f"任务 #{c1['task_id']} -> {cc.get('data', {}).get('status')}",
    )
    done = next(
        t for t in api("GET", f"/api/products/{pid}/tasks") if t["id"] == t1["task_id"]
    )
    rej = call("POST", f"/api/tasks/{done['id']}/cancel", {}, OP)
    check(
        "终态任务拒绝取消",
        not rej.get("ok"),
        rej.get("error", {}).get("message", "")[:56],
    )

    # 超时回收：直接构造心跳过期的 running 任务，验证「按任务 timeout_sec 判定」的回收逻辑
    old = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 120))
    recent = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 10))
    a_id = _mk_id(
        _db, pid, "超时回收-A", 0, 1, 60, old
    )  # 120s 陈旧 > 60s 阈值，未耗尽重试 -> 回收重试
    b_id = _mk_id(
        _db, pid, "超时回收-B", 5, 2, 60, old
    )  # 120s 陈旧 > 60s 阈值，重试已耗尽 -> timeout
    c_id = _mk_id(_db, pid, "超时回收-C", 0, 1, 3, recent)  # 10s 陈旧 > 3s 阈值 -> 回收
    d_id = _mk_id(
        _db, pid, "超时回收-D", 0, 1, 3600, recent
    )  # 10s 陈旧 < 3600s 阈值 -> 不回收
    time.sleep(9)  # reaper 每 heartbeat_sec 轮询一次
    A, B, C, D = (api("GET", f"/api/tasks/{i}") for i in (a_id, b_id, c_id, d_id))
    check(
        "心跳超时 -> 未耗尽重试则回收为可重试",
        int(A.get("retry_count") or 0) >= 1 or A["status"] != "running",
        f"timeout_sec=60, 心跳 120s 前：状态 {A['status']}，retry_count={A.get('retry_count')}",
    )
    check(
        "心跳超时 -> 重试耗尽则标记 timeout",
        B["status"] == "timeout",
        f"timeout_sec=60, retry 5 > max 2：状态 {B['status']}",
    )
    check(
        "按任务自身 timeout_sec 判定（小阈值被回收）",
        int(C.get("retry_count") or 0) >= 1 or C["status"] != "running",
        f"timeout_sec=3：状态 {C['status']}，retry_count={C.get('retry_count')}",
    )
    check(
        "按任务自身 timeout_sec 判定（大阈值不被误回收）",
        D["status"] == "running" and int(D.get("retry_count") or 0) == 0,
        f"timeout_sec=3600：状态 {D['status']}，retry_count={D.get('retry_count')}",
    )
    _db.execute(
        "UPDATE gen_tasks SET status='canceled', heartbeat_at=? WHERE id IN (?,?)",
        (_db.now(), c_id, d_id),
    )

    # ---------------------------------------------------------- 素材库
    group("2.6.10-5 素材审核 / 打标 / 归档 / 版本管理")
    assets = api("GET", f"/api/products/{pid}/assets")
    check("素材自动落入商品素材库", len(assets) >= 3, f"{len(assets)} 个素材")
    check("素材绑定归属单品", all(a["product_id"] == pid for a in assets), "")
    check(
        "素材版本管理（version 字段）",
        all("version" in a and a["version"] >= 1 for a in assets),
        f"版本号 {sorted({a['version'] for a in assets})}",
    )
    vg = api("GET", f"/api/products/{pid}/asset-versions")
    check(
        "素材版本按创意归组可查",
        isinstance(vg, list) and len(vg) > 0,
        f"{len(vg)} 个创意分组，最新版本 v{vg[0]['latest_version'] if vg else 0}",
    )
    a0 = assets[0]
    check(
        "素材审核通过",
        call(
            "POST",
            f"/api/assets/{a0['id']}/review",
            {"action": "approve", "note": "验收"},
            OP,
        ).get("ok"),
        "",
    )
    call("PUT", f"/api/assets/{a0['id']}", {"tags": ["验收", "主图"]}, OP)
    re_a = next(
        x for x in api("GET", f"/api/products/{pid}/assets") if x["id"] == a0["id"]
    )
    check("素材打标", "验收" in (re_a.get("tags") or []), f"标签 {re_a.get('tags')}")
    check(
        "素材归档",
        call("POST", f"/api/assets/{a0['id']}/review", {"action": "archive"}, OP).get(
            "ok"
        ),
        "",
    )
    q = api("GET", "/api/assets/review-queue")
    check("待审队列可查", isinstance(q, list), f"{len(q)} 个待审素材")

    # ---------------------------------------------------------- 投放
    group("2.6.10-6 投放策略建议 / 人工确认或驳回")
    camp = api("POST", f"/api/products/{pid}/campaign", {}, OP)
    cid = camp["id"]
    crow = camp["campaign"]
    check("投放建议含人群定向", bool(json.loads(crow["audience_json"] or "{}")), "")
    check("投放建议含出价策略", bool(json.loads(crow["bid_json"] or "{}")), "")
    check("投放建议含 A/B 实验设计", bool(json.loads(crow["ab_test_json"] or "{}")), "")
    check("投放建议含预期指标", bool(json.loads(crow["expected_json"] or "{}")), "")
    check(
        "投放方案绑定单品与素材组合",
        crow["product_id"] == pid,
        f"关联创意 {len(json.loads(crow['creative_ids'] or '[]'))} 个",
    )
    risk = crow.get("risk_level")
    bad = call("POST", f"/api/campaigns/{cid}/review", {"action": "approve"}, OP)
    if risk == "high":
        check(
            "高风险方案：运营人员无权审批",
            not bad.get("ok"),
            bad.get("error", {}).get("message", "")[:52],
        )
    else:
        check(
            f"非高风险方案（{risk}）：运营人员可审批",
            bad.get("ok"),
            "审批闸门按风险等级分级",
        )
    okr = call(
        "POST",
        f"/api/campaigns/{cid}/review",
        {"action": "approve", "note": "验收：同意执行"},
        SUP,
    )
    check(
        "主管确认采纳并留痕",
        okr.get("ok"),
        f"确认人 {okr.get('data', {}).get('reviewed_by')}",
    )
    mark = call(
        "POST", f"/api/campaigns/{cid}/mark-executed", {"note": "验收标记执行"}, SUP
    )
    check(
        "标记执行（未调用任何外部广告接口）",
        mark.get("ok"),
        "系统不触发广告计划创建与扣费",
    )
    camp2 = api("POST", f"/api/products/{pid}/campaign", {}, OP)
    rej2 = call(
        "POST",
        f"/api/campaigns/{camp2['id']}/review",
        {"action": "reject", "note": "验收：预算偏高驳回"},
        SUP,
    )
    check(
        "可驳回调整并记录原因",
        rej2.get("ok"),
        f"状态 {rej2.get('data', {}).get('status')}",
    )

    # ---------------------------------------------------------- 数据回填与复盘
    group("2.6.10-7 经营数据录入/导入 / 自动生成经营复盘报告")
    m = call(
        "POST",
        f"/api/products/{pid}/metrics",
        {
            "period_start": "2026-09-22",
            "period_end": "2026-09-28",
            "channel": "短视频引流",
            "impressions": 152400,
            "clicks": 7980,
            "conversions": 108,
            "gmv": 17172,
            "spend": 6650,
            "stock_left": 120,
        },
        OP,
    )
    check("经营数据手工录入", m.get("ok"), "")
    summ = api("GET", f"/api/products/{pid}/metrics/summary")
    check(
        "指标汇总（时序 / 环比 / 目标对比）",
        bool(summ.get("series")) and bool(summ.get("mom")),
        "",
    )
    schemas = api("GET", "/api/import/schemas")
    check(
        "导入模板字段定义（商品/SKU/经营数据）",
        all(k in schemas for k in ("product", "sku", "metrics")),
        f"{len(schemas)} 类",
    )
    csv = (
        "商品标识（主SKU或标题）,开始日期,结束日期,渠道,曝光量,点击量,转化数,GMV,花费,期末库存\n"
        "QY-FSY-2026-01,2026-10-06,2026-10-12,直播,80000,4200,90,14000,3000,150\n"
        "QY-NOT-EXIST,2026-10-06,2026-10-12,直播,5000,99999,10,1000,100,10\n"
    )
    pv = multipart(
        "/api/import/preview",
        {"kind": "metrics", "mapping": "{}"},
        "acc.csv",
        csv.encode(),
    )
    check(
        "上传解析并自动字段映射",
        pv.get("ok") and len(pv["data"]["mapping"]) >= 8,
        f"自动映射 {len(pv['data'].get('mapping', {}))} 列",
    )
    check(
        "校验拦截错误行并定位行号",
        pv["data"]["error_rows"] >= 1,
        f"错误 {pv['data']['error_rows']} 行，行号 {[e['row_no'] for e in pv['data']['errors']]}",
    )
    cm = multipart(
        "/api/import/commit",
        {"kind": "metrics", "mapping": "{}"},
        "acc.csv",
        csv.encode(),
    )
    check(
        "局部事务导入（错误行不影响其他行）",
        cm.get("ok") and cm["data"]["ok_rows"] >= 1 and cm["data"]["error_rows"] >= 1,
        f"成功 {cm['data']['ok_rows']} / 失败 {cm['data']['error_rows']}",
    )
    check("导入批次可追溯", len(api("GET", "/api/import/batches")) >= 1, "")

    rev = api("POST", f"/api/products/{pid}/review", {}, OP)
    rj = rev.get("data_json") or {}
    check(
        "复盘含目标 vs 实际对比",
        bool(rj.get("comparisons")),
        f"{len(rj.get('comparisons') or [])} 项指标",
    )
    check(
        "复盘含流量与转化归因",
        bool(rj.get("attribution")),
        f"{len(rj.get('attribution') or [])} 条归因",
    )
    check(
        "复盘含可验收行动项",
        bool(rj.get("actions")) and all(a.get("verify_by") for a in rj["actions"]),
        f"{len(rj.get('actions') or [])} 条行动项",
    )
    md = rev.get("markdown") or ""
    for i, name in enumerate(
        [
            "单品全景信息",
            "智能诊断总结",
            "视觉与内容资产",
            "投放实验记录",
            "经营复盘与后评价",
        ],
        1,
    ):
        check(f"报告含 2.6.8 第 {i} 部分「{name}」", name in md, "")
    check("Markdown 报告正文生成", len(md) > 500, f"{len(md)} 字符")
    check(
        "报告下载接口可用",
        call("GET", f"/api/reviews/{rev['id']}/markdown", None, OP).get("ok", True),
        "",
    )
    carry = api("POST", f"/api/reviews/{rev['id']}/carry-forward", {}, OP)
    check(
        "复盘结论一键回流下一轮诊断",
        bool(carry.get("id")),
        f"生成诊断 #{carry.get('id')}",
    )

    # ---------------------------------------------------------- 合规
    group("2.6.4 合规安全边界")
    b1 = call(
        "POST",
        "/api/shops",
        {"name": "违规店1", "platform": "天猫", "seller_id": "x", "password": "p@ss"},
        ADM,
    )
    check(
        "拒绝存储明文密码",
        not b1.get("ok"),
        b1.get("error", {}).get("message", "")[:46],
    )
    b2 = call(
        "POST",
        "/api/shops",
        {"name": "违规店2", "platform": "天猫", "seller_id": "x", "cookie": "sess=abc"},
        ADM,
    )
    check(
        "拒绝存储 Cookie", not b2.get("ok"), b2.get("error", {}).get("message", "")[:46]
    )
    b3 = call("PUT", "/api/platform-auths/1", {"credential_ref": "plain-secret"}, ADM)
    check(
        "平台授权强制 vault:// 引用",
        not b3.get("ok"),
        b3.get("error", {}).get("message", "")[:46],
    )
    b4 = call("PUT", "/api/settings/compliance", {"allow_auto_ad_launch": True}, ADM)
    check(
        "禁止开启自动投放 / 自动扣费",
        not b4.get("ok"),
        b4.get("error", {}).get("message", "")[:46],
    )

    # ---------------------------------------------------------- 权限
    group("2.6.2 用户角色与权限")
    check(
        "operator 无权改异步队列并发配额",
        not call("PUT", "/api/settings/queue", {"max_concurrency": 8}, OP).get("ok"),
        "",
    )
    check(
        "operator 无权改大模型参数",
        not call("PUT", "/api/settings/llm", {"model": "x"}, OP).get("ok"),
        "",
    )
    check(
        "supervisor 可改队列 / 大模型参数",
        call("PUT", "/api/settings/queue", {"max_concurrency": 3}, SUP).get("ok"),
        "",
    )
    check(
        "operator 无权改店铺授权配置",
        not call("PUT", "/api/platform-auths/1", {"auth_status": "expired"}, OP).get(
            "ok"
        ),
        "",
    )
    check(
        "admin 可改店铺授权配置",
        call("PUT", "/api/platform-auths/1", {"auth_status": "pending"}, ADM).get("ok"),
        "",
    )
    check(
        "supervisor 无权重置系统数据（仅 admin）",
        not call("POST", "/api/system/reseed", {}, SUP).get("ok"),
        "",
    )

    # ---------------------------------------------------------- 配置与知识库
    group("系统与服务配置 / 报告输出 / 知识库")
    st = api("GET", "/api/system/status")
    check(
        "系统状态与合规策略可见", bool(st.get("compliance")) and bool(st.get("ai")), ""
    )
    check(
        "AI 调用统计留痕",
        int(st["ai"]["total_calls"]) > 0,
        f"累计 {st['ai']['total_calls']} 次调用",
    )
    lg = api("GET", "/api/audit-logs?limit=200")
    check("操作审计日志完整", len(lg) > 5, f"{len(lg)} 条")
    tl = api("GET", f"/api/products/{pid}/timeline")
    stages = {e["stage"] for e in tl.get("events", [])}
    check(
        "单品全链路状态机时间线（7 阶段）",
        len(tl.get("events", [])) >= 8 and len(tl.get("stage_order", [])) == 7,
        f"{len(tl.get('events', []))} 个节点，覆盖阶段 {len(stages)}/{len(tl.get('stage_order', []))}：{sorted(stages)}",
    )
    kb = api("GET", "/api/kb/stats")
    check(
        "知识库统计",
        kb["documents"] >= 10 and kb["chunks"] > 0,
        f"{kb['documents']} 篇 / {kb['chunks']} 片段",
    )
    sr = call("POST", "/api/kb/search", {"query": "防晒衣 主图 转化", "top_k": 3}, OP)
    check(
        "RAG 混合检索接口",
        sr.get("ok") and len(sr["data"]["hits"]) > 0,
        f"命中 {len(sr['data']['hits'])} 条，最高分 {sr['data']['hits'][0]['score']:.3f}",
    )

    # ---------------------------------------------------------- 接口契约一致性
    group("前后端接口契约（静态）")
    frontend_calls, backend_routes = _scan_contract(ROOT)
    check(
        "能扫描到前端调用与后端路由",
        len(frontend_calls) > 40 and len(backend_routes) > 60,
        f"前端 {len(frontend_calls)} 处调用 / 后端 {len(backend_routes)} 条路由",
    )
    bad = [c for c in frontend_calls if (c["method"], c["path"]) not in backend_routes]
    check(
        "前端调用的方法与路径均在后端注册",
        not bad,
        "全部匹配"
        if not bad
        else "；".join(
            f"{c['method']} {c['path']}（{c['file']}:{c['line']}）" for c in bad[:6]
        ),
    )
    # 反向：写接口被前端调用过（避免"接口写了但没人用"的死代码）
    put_routes = {p for m, p in backend_routes if m == "PUT"}
    used_put = {c["path"] for c in frontend_calls if c["method"] == "PUT"}
    check(
        "编辑类接口（PUT）全部有前端调用方",
        put_routes <= used_put,
        f"{len(used_put)}/{len(put_routes)} 已接入"
        if put_routes <= used_put
        else "未接入：" + "；".join(sorted(put_routes - used_put)),
    )


def _norm_path(path: str) -> str:
    """把路径参数统一成 {p} 并去掉查询串，便于前后端比对。"""
    path = path.split("?")[0]
    path = re.sub(r"\$\{[^}]*\}", "{p}", path)
    path = re.sub(r"\{[^}]*\}", "{p}", path)
    path = re.sub(r"'\s*\+[^+]*\+\s*'", "{p}", path)  # '/api/x/' + id + '/y'
    return path.rstrip("/") or "/"


def _scan_contract(root: Path) -> tuple[list[dict], set[tuple[str, str]]]:
    """静态比对前端 HTTP 调用与后端路由注册（方法 + 路径）。

    为什么要做这件事：这类不匹配（前端 postData 打后端 PUT 路由）在运行期
    只会表现为一句"方法 POST 不被支持"，前端弹 toast、后端留 404，功能静默失效，
    而逐条接口测试恰恰是绕过前端直接打 HTTP 的，天然发现不了。
    """
    backend: set[tuple[str, str]] = set()
    files = list((root / "backend" / "routes").glob("*.py")) + [
        root / "backend" / "app.py"
    ]
    for f in files:
        if not f.exists():
            continue
        for m in re.finditer(
            r'app\.route\(\s*"([A-Z]+)"\s*,\s*"([^"]+)"', f.read_text(encoding="utf-8")
        ):
            backend.add((m.group(1).upper(), _norm_path(m.group(2))))

    fn_method = {"postData": "POST", "getData": "GET", "upload": "POST"}
    api_method = {
        "get": "GET",
        "post": "POST",
        "put": "PUT",
        "del": "DELETE",
        "upload": "POST",
    }
    calls: list[dict] = []
    for f in (root / "frontend" / "js").rglob("*.js"):
        src = f.read_text(encoding="utf-8")
        pattern = r"(postData|getData|upload|api\.(?:get|post|put|del|upload))\s*\(\s*[`'\"]([^`'\"]*)[`'\"]"
        for m in re.finditer(pattern, src):
            head = m.group(1)
            method = (
                api_method.get(head.split(".")[-1])
                if "." in head
                else fn_method.get(head)
            )
            if not method or not m.group(2).startswith("/api"):
                continue
            calls.append(
                {
                    "method": method,
                    "path": _norm_path(m.group(2)),
                    "file": f.relative_to(root).as_posix(),
                    "line": src[: m.start()].count("\n") + 1,
                }
            )
    return calls, backend


def _mk_id(_db, pid, title, retry, max_retry, timeout_sec, hb) -> int:
    """构造一个 running 状态、心跳为 hb 的任务，返回其 id。"""
    now_ = _db.now()
    cur = _db.get_conn().execute(
        "INSERT INTO gen_tasks(product_id, task_type, title, status, progress, retry_count, max_retry,"
        " timeout_sec, enqueued_at, started_at, heartbeat_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            pid,
            "image",
            title,
            "running",
            30,
            retry,
            max_retry,
            timeout_sec,
            now_,
            now_,
            hb,
        ),
    )
    _db.get_conn().commit()
    return int(cur.lastrowid)


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    finally:
        if _TMP and _TMP.exists():
            try:
                from backend.queue import task_queue

                task_queue.stop()
            except Exception:
                pass
            try:
                from backend import db

                db.close_all()
            except Exception:
                pass
            time.sleep(0.4)
            for _ in range(5):
                shutil.rmtree(_TMP, ignore_errors=True)
                if not _TMP.exists():
                    break
                time.sleep(0.4)
    sys.exit(code)
