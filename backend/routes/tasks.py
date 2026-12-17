"""异步任务与素材库接口。"""

from __future__ import annotations

import os
from pathlib import Path

from .. import db
from ..queue import task_queue
from ..utils.media import compliance_check
from ..webframework import HTTPError, Response, content_disposition, ok


def _task_or_404(tid: int) -> dict:
    r = db.query_one("SELECT * FROM gen_tasks WHERE id=?", (tid,))
    if not r:
        raise HTTPError(404, f"任务不存在：{tid}", "not_found")
    return r


def _decorate(t: dict) -> dict:
    t["params_json"] = db.jload(t.get("params_json"), {})
    t["result_json"] = db.jload(t.get("result_json"), {})
    creative = None
    if t.get("creative_id"):
        c = db.query_one(
            "SELECT kind, title, direction FROM creatives WHERE id=?",
            (t["creative_id"],),
        )
        creative = c
    t["creative"] = creative
    return t


def register(app) -> None:
    # ============================================================ 任务
    @app.route("GET", "/api/products/{pid}/tasks")
    def list_tasks(req):
        pid = int(req.params["pid"])
        status = req.q("status")
        sql = "SELECT * FROM gen_tasks WHERE product_id=?"
        params: list = [pid]
        if status:
            sql += " AND status=?"
            params.append(status)
        sql += " ORDER BY id DESC LIMIT 100"
        rows = db.query(sql, params)
        return ok([_decorate(t) for t in rows])

    @app.route("GET", "/api/tasks/{tid}")
    def get_task(req):
        tid = int(req.params["tid"])
        t = _decorate(_task_or_404(tid))
        t["events"] = db.query(
            "SELECT * FROM task_events WHERE task_id=? ORDER BY id", (tid,)
        )
        t["assets"] = db.query(
            "SELECT * FROM assets WHERE task_id=? ORDER BY id", (tid,)
        )
        for a in t["assets"]:
            a["tags"] = db.jload(a.get("tags"), [])
        return ok(t)

    @app.route("GET", "/api/tasks")
    def all_tasks(req):
        status = req.q("status")
        sql = "SELECT t.*, p.title AS product_title FROM gen_tasks t JOIN products p ON p.id=t.product_id"
        params: list = []
        if status:
            sql += " WHERE t.status=?"
            params.append(status)
        sql += " ORDER BY t.id DESC LIMIT 100"
        return ok([_decorate(t) for t in db.query(sql, params)])

    @app.route("POST", "/api/tasks/{tid}/cancel")
    def cancel_task(req):
        tid = int(req.params["tid"])
        t = task_queue.cancel(tid, req.actor)
        return ok(_decorate(t), msg="任务取消指令已下发")

    @app.route("POST", "/api/tasks/{tid}/retry")
    def retry_task(req):
        tid = int(req.params["tid"])
        t = task_queue.retry(tid, req.actor)
        return ok(_decorate(t), msg="任务已重新入队")

    @app.route("GET", "/api/tasks/queue/status")
    def queue_status(req):
        return ok(task_queue.status())

    @app.route("GET", "/api/tasks/events/recent")
    def recent_events(req):
        """轻量轮询接口（前端可选用轮询或 SSE）。"""
        since = req.q_int("since", 0)
        from ..events import bus

        return ok(
            {
                "events": bus.poll(since, req.q("product_id") or None),
                "server_time": db.now(),
            }
        )

    # ============================================================ 素材库
    @app.route("GET", "/api/products/{pid}/assets")
    def list_assets(req):
        pid = int(req.params["pid"])
        status = req.q("status")
        kind = req.q("kind")
        sql = "SELECT * FROM assets WHERE product_id=?"
        params: list = [pid]
        if status:
            sql += " AND status=?"
            params.append(status)
        if kind:
            sql += " AND kind=?"
            params.append(kind)
        sql += " ORDER BY id DESC"
        rows = db.query(sql, params)
        for r in rows:
            r["tags"] = db.jload(r.get("tags"), [])
            r["meta_json"] = db.jload(r.get("meta_json"), {})
            r["exists"] = bool(r.get("file_path")) and os.path.isfile(r["file_path"])
            task = (
                db.query_one(
                    "SELECT title, task_type, engine, prompt FROM gen_tasks WHERE id=?",
                    (r["task_id"],),
                )
                if r.get("task_id")
                else None
            )
            r["task"] = task
            creative = None
            if r.get("task_id"):
                creative = db.query_one(
                    "SELECT c.id, c.title, c.direction, c.kind FROM creatives c JOIN gen_tasks t ON t.creative_id=c.id"
                    " WHERE t.id=?",
                    (r["task_id"],),
                )
            r["creative"] = creative
            r["version"] = int(r.get("version") or 1)
            if r.get("creative_id"):
                tot = db.query_one(
                    "SELECT COUNT(DISTINCT version) AS c FROM assets WHERE product_id=? AND creative_id=?",
                    (pid, r["creative_id"]),
                )
            else:
                tot = None
            r["version_total"] = int((tot or {}).get("c") or 1)
        return ok(rows)

    @app.route("GET", "/api/products/{pid}/asset-versions")
    def asset_versions(req):
        """素材版本管理：按创意归组，列出每个创意的全部历史版本。"""
        pid = int(req.params["pid"])
        rows = db.query(
            "SELECT a.creative_id, a.version, a.id, a.kind, a.name, a.status, a.created_at,"
            "       c.title AS creative_title, c.direction"
            " FROM assets a LEFT JOIN creatives c ON c.id=a.creative_id"
            " WHERE a.product_id=? ORDER BY a.creative_id, a.version, a.id",
            (pid,),
        )
        groups: dict = {}
        for r in rows:
            key = r["creative_id"] if r["creative_id"] is not None else 0
            g = groups.setdefault(
                key,
                {
                    "creative_id": r["creative_id"],
                    "creative_title": r["creative_title"] or "（无归属创意）",
                    "direction": r["direction"] or "-",
                    "versions": {},
                },
            )
            g["versions"].setdefault(r["version"], []).append(
                {
                    "asset_id": r["id"],
                    "kind": r["kind"],
                    "name": r["name"],
                    "status": r["status"],
                    "created_at": r["created_at"],
                }
            )
        out = []
        for g in groups.values():
            vers = [
                {"version": v, "count": len(items), "assets": items}
                for v, items in sorted(g["versions"].items(), reverse=True)
            ]
            g["version_list"] = vers
            g["latest_version"] = vers[0]["version"] if vers else 0
            g.pop("versions")
            out.append(g)
        out.sort(key=lambda x: (-(x["latest_version"] or 0), str(x["creative_title"])))
        return ok(out)

    @app.route("GET", "/api/assets/{aid}/file")
    def asset_file(req):
        aid = int(req.params["aid"])
        a = db.query_one("SELECT * FROM assets WHERE id=?", (aid,))
        if not a:
            raise HTTPError(404, "素材不存在", "not_found")
        path = Path(a.get("file_path") or "")
        if not path.is_file():
            raise HTTPError(404, "素材文件缺失（可能已被清理）", "file_missing")
        data = path.read_bytes()
        return Response(
            data,
            content_type=a.get("mime") or "application/octet-stream",
            headers={
                "Content-Disposition": content_disposition(path.name, inline=True)
            },
        )

    @app.route("GET", "/api/assets/{aid}/download")
    def asset_download(req):
        aid = int(req.params["aid"])
        a = db.query_one("SELECT * FROM assets WHERE id=?", (aid,))
        if not a:
            raise HTTPError(404, "素材不存在", "not_found")
        path = Path(a.get("file_path") or "")
        if not path.is_file():
            raise HTTPError(404, "素材文件缺失", "file_missing")
        return Response(
            path.read_bytes(),
            content_type=a.get("mime") or "application/octet-stream",
            headers={
                "Content-Disposition": content_disposition(path.name, inline=False)
            },
        )

    @app.route("POST", "/api/assets/{aid}/review")
    def review_asset(req):
        """素材审核：通过 / 驳回 / 归档。"""
        aid = int(req.params["aid"])
        a = db.query_one("SELECT * FROM assets WHERE id=?", (aid,))
        if not a:
            raise HTTPError(404, "素材不存在", "not_found")
        body = req.json({})
        action = (body.get("action") or "").strip()
        if action not in ("approve", "reject", "archive", "pending"):
            raise HTTPError(
                400,
                "action 仅支持 approve / reject / archive / pending",
                "invalid_field",
            )
        note = (body.get("note") or "").strip()
        status = {
            "approve": "approved",
            "reject": "rejected",
            "archive": "archived",
            "pending": "pending",
        }[action]
        db.execute(
            "UPDATE assets SET status=?, reviewed_by=?, reviewed_at=?, review_note=? WHERE id=?",
            (status, req.actor, db.now(), note, aid),
        )
        db.audit(req.actor, req.role, f"{action}_asset", "asset", aid, {"note": note})
        return ok(
            db.query_one("SELECT * FROM assets WHERE id=?", (aid,)),
            msg=f"素材已{ {'approved': '审核通过', 'rejected': '驳回', 'archived': '归档', 'pending': '重置为待审'}[status] }",
        )

    @app.route("PUT", "/api/assets/{aid}")
    def update_asset(req):
        aid = int(req.params["aid"])
        a = db.query_one("SELECT * FROM assets WHERE id=?", (aid,))
        if not a:
            raise HTTPError(404, "素材不存在", "not_found")
        body = req.json({})
        sets, params = [], []
        if "name" in body:
            sets.append("name=?")
            params.append(body["name"])
        if "tags" in body:
            sets.append("tags=?")
            params.append(db.jdump(body["tags"]))
        if not sets:
            raise HTTPError(400, "没有可更新的字段", "invalid_field")
        params.append(aid)
        db.execute(f"UPDATE assets SET {', '.join(sets)} WHERE id=?", params)
        db.audit(req.actor, req.role, "update_asset", "asset", aid, {})
        return ok(
            db.query_one("SELECT * FROM assets WHERE id=?", (aid,)),
            msg="素材信息已更新",
        )

    @app.route("POST", "/api/assets/{aid}/compliance-check")
    def asset_compliance(req):
        aid = int(req.params["aid"])
        a = db.query_one("SELECT * FROM assets WHERE id=?", (aid,))
        if not a:
            raise HTTPError(404, "素材不存在", "not_found")
        meta = db.jload(a.get("meta_json"), {})
        # 只扫描素材自身文案与来源创意文，不扫描提示词尾部的合规要求说明
        task = (
            db.query_one(
                "SELECT creative_id FROM gen_tasks WHERE id=?", (a.get("task_id"),)
            )
            or {}
        )
        creative = (
            db.query_one(
                "SELECT content_json FROM creatives WHERE id=?",
                (task.get("creative_id"),),
            )
            or {}
        )
        cj = db.jload(creative.get("content_json"), {})
        copy_texts = [
            str(cj.get(k) or "")
            for k in ("headline", "sub_copy", "hook", "title", "visual_hint")
        ]
        for b in cj.get("badges") or []:
            copy_texts.append(str(b))
        for s in cj.get("shots") or []:
            copy_texts.append(str(s.get("voiceover") or ""))
            copy_texts.append(str(s.get("visual") or ""))
        issues = compliance_check(
            a.get("name", ""), " ".join(copy_texts), str(meta.get("direction") or "")
        )
        return ok(
            {"issues": issues, "passed": not issues},
            msg="合规自检通过" if not issues else f"命中 {len(issues)} 条风险项",
        )

    @app.route("GET", "/api/assets/review-queue")
    def review_queue(req):
        """待审核素材队列（跨商品）。"""
        rows = db.query(
            "SELECT a.*, p.title AS product_title, c.title AS creative_title, c.direction AS creative_direction"
            " FROM assets a JOIN products p ON p.id=a.product_id"
            " LEFT JOIN creatives c ON c.id=a.creative_id"
            " WHERE a.status='pending' ORDER BY a.id DESC LIMIT 60"
        )
        for r in rows:
            r["tags"] = db.jload(r.get("tags"), [])
            r["version"] = int(r.get("version") or 1)
            if r.get("creative_id"):
                tot = db.query_one(
                    "SELECT COUNT(DISTINCT version) AS c FROM assets WHERE product_id=? AND creative_id=?",
                    (r["product_id"], r["creative_id"]),
                )
                r["version_total"] = int((tot or {}).get("c") or 1)
            else:
                r["version_total"] = 1
        return ok(rows)
