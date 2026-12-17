"""异步任务调度引擎。

职责：
- **入队**：素材生成请求写入 gen_tasks（pending），并投递事件；
- **调度**：N 个工作线程按并发配额消费，原子抢占避免重复执行；
- **心跳保活**：执行中持续刷新 heartbeat_at 与 progress，前端可实时看到时间线；
- **失败重试**：异常按退避策略重新入队，超过 max_retry 置为 failed；
- **超时回收**：独立看门线程扫描心跳超时的任务，置为 timeout 并触发重试或终结；
- **人工取消**：置 cancel_flag=1，工作线程在下一个进度节点安全退出。

所有状态变更同时写入 task_events 表并发布到事件总线，前端可用轮询或 SSE 订阅。
"""

from __future__ import annotations

import threading
import time
import traceback

from .. import db
from ..events import bus
from ..services import media_service


class TaskQueue:
    def __init__(self):
        self._workers: list[threading.Thread] = []
        self._reaper: threading.Thread | None = None
        self._running = False
        self._lock = threading.Lock()
        self.active: set[int] = set()
        self.stats = {
            "processed": 0,
            "succeeded": 0,
            "failed": 0,
            "timeout": 0,
            "canceled": 0,
            "retried": 0,
        }
        self._started_at: str | None = None

    # ------------------------------------------------------------ 生命周期
    def start(self, concurrency: int | None = None) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
        cfg = db.get_setting("queue")
        n = int(
            concurrency if concurrency is not None else cfg.get("max_concurrency", 2)
        )
        self._started_at = db.now()
        for i in range(max(1, n)):
            t = threading.Thread(
                target=self._worker_loop, name=f"ecom-worker-{i + 1}", daemon=True
            )
            t.start()
            self._workers.append(t)
        self._reaper = threading.Thread(
            target=self._reaper_loop, name="ecom-reaper", daemon=True
        )
        self._reaper.start()
        print(
            f"  ▸ 异步任务调度引擎已启动：并发配额 {n}，超时回收 {cfg.get('task_timeout_sec')}s"
        )

    def stop(self) -> None:
        self._running = False

    def status(self) -> dict:
        cfg = db.get_setting("queue")
        counts = {
            r["status"]: r["c"]
            for r in db.query(
                "SELECT status, COUNT(*) AS c FROM gen_tasks GROUP BY status"
            )
        }
        return {
            "running": self._running,
            "started_at": self._started_at,
            "concurrency": int(cfg.get("max_concurrency", 2)),
            "active_workers": len(self.active),
            "queue_depth": counts.get("pending", 0),
            "counts": counts,
            "stats": dict(self.stats),
            "config": cfg,
        }

    # ------------------------------------------------------------ 入队
    def enqueue(
        self,
        *,
        product_id: int,
        creative_id: int | None,
        task_type: str,
        title: str,
        prompt: str,
        params: dict | None = None,
        actor: str = "运营人员",
        timeout_sec: int | None = None,
        max_retry: int | None = None,
    ) -> int:
        cfg = db.get_setting("queue")
        timeout = int(
            timeout_sec if timeout_sec is not None else cfg.get("task_timeout_sec", 120)
        )
        retry = int(max_retry if max_retry is not None else cfg.get("max_retry", 2))
        tid = db.execute(
            "INSERT INTO gen_tasks(product_id, creative_id, task_type, title, prompt, params_json, status,"
            " retry_count, max_retry, timeout_sec, enqueued_at, created_by)"
            " VALUES(?,?,?,?,?,?,'pending',0,?,?,?,?)",
            (
                product_id,
                creative_id,
                task_type,
                title,
                prompt,
                db.jdump(params or {}),
                retry,
                timeout,
                db.now(),
                actor,
            ),
        )
        self._event(tid, "pending", f"已入队：{title}", 0)
        bus.publish(
            "task",
            {"task_id": tid, "status": "pending", "progress": 0, "title": title},
            product_id,
        )
        db.audit(
            actor,
            "operator",
            "enqueue_task",
            "task",
            tid,
            {"type": task_type, "product_id": product_id, "creative_id": creative_id},
        )
        return tid

    # ------------------------------------------------------------ 事件
    def _event(self, task_id: int, status: str, message: str, progress: int) -> None:
        db.execute(
            "INSERT INTO task_events(task_id, status, message, progress, created_at) VALUES(?,?,?,?,?)",
            (task_id, status, message, progress, db.now()),
        )

    # ------------------------------------------------------------ 工作线程
    def _worker_loop(self) -> None:
        while self._running:
            cfg = db.get_setting("queue")
            poll = float(cfg.get("poll_interval_sec", 0.5))
            task = self._claim()
            if not task:
                time.sleep(poll)
                continue
            try:
                self._process(task)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            finally:
                self.active.discard(task["id"])

    def _claim(self) -> dict | None:
        now = db.now()
        rows = db.query(
            "SELECT * FROM gen_tasks WHERE status='pending' AND (not_before IS NULL OR not_before<=?)"
            " ORDER BY id ASC LIMIT 5",
            (now,),
        )
        for row in rows:
            affected = db.execute_affected(
                "UPDATE gen_tasks SET status='running', started_at=?, heartbeat_at=?, progress=1,"
                " not_before=NULL WHERE id=? AND status='pending'",
                (now, now, row["id"]),
            )
            if affected:
                self.active.add(row["id"])
                self._event(row["id"], "running", "开始执行，已分配工作线程", 1)
                bus.publish(
                    "task",
                    {
                        "task_id": row["id"],
                        "status": "running",
                        "progress": 1,
                        "title": row["title"],
                    },
                    row["product_id"],
                )
                return row
        return None

    def _process(self, task: dict) -> None:
        tid = task["id"]
        product = (
            db.query_one("SELECT * FROM products WHERE id=?", (task["product_id"],))
            or {}
        )
        creative = None
        if task.get("creative_id"):
            creative = db.query_one(
                "SELECT * FROM creatives WHERE id=?", (task["creative_id"],)
            )
            if creative:
                creative["content_json"] = db.jload(creative.get("content_json"), {})
        params = db.jload(task.get("params_json"), {})
        service = media_service.MediaService(task["task_type"])
        last_event = {"progress": 0, "ts": 0.0}

        def on_progress(pct: int, msg: str) -> None:
            # 人工取消检查点
            cur = db.query_one("SELECT cancel_flag FROM gen_tasks WHERE id=?", (tid,))
            if cur and cur.get("cancel_flag"):
                raise _Canceled()
            db.execute(
                "UPDATE gen_tasks SET progress=?, heartbeat_at=? WHERE id=?",
                (pct, db.now(), tid),
            )
            now_ts = time.time()
            if (
                pct - last_event["progress"] >= 15
                or now_ts - last_event["ts"] > 1.2
                or pct >= 100
            ):
                last_event.update(progress=pct, ts=now_ts)
                self._event(tid, "running", msg, pct)
                bus.publish(
                    "task",
                    {
                        "task_id": tid,
                        "status": "running",
                        "progress": pct,
                        "message": msg,
                        "title": task["title"],
                    },
                    task["product_id"],
                )

        try:
            result = service.generate(
                product=product,
                creative=creative,
                prompt=task.get("prompt", ""),
                params=params,
                task_id=tid,
                attempt=int(task.get("retry_count") or 0) + 1,
                on_progress=on_progress,
            )
            asset_ids = self._persist_assets(task, result, service)
            db.execute(
                "UPDATE gen_tasks SET status='succeeded', progress=100, result_json=?, engine=?, error_msg='',"
                " finished_at=?, heartbeat_at=? WHERE id=?",
                (
                    db.jdump(
                        {
                            "files": result["files"],
                            "meta": result["meta"],
                            "asset_ids": asset_ids,
                        }
                    ),
                    service.engine_name,
                    db.now(),
                    db.now(),
                    tid,
                ),
            )
            self.stats["succeeded"] += 1
            self._event(
                tid,
                "succeeded",
                f"生成成功，产出 {len(result['files'])} 个素材文件",
                100,
            )
            bus.publish(
                "task",
                {
                    "task_id": tid,
                    "status": "succeeded",
                    "progress": 100,
                    "title": task["title"],
                    "asset_ids": asset_ids,
                },
                task["product_id"],
            )
            db.audit(
                task.get("created_by") or "system",
                "operator",
                "task_succeeded",
                "task",
                tid,
                {"engine": service.engine_name, "files": len(result["files"])},
            )
        except _Canceled:
            db.execute(
                "UPDATE gen_tasks SET status='canceled', error_msg='用户主动取消', finished_at=? WHERE id=?",
                (db.now(), tid),
            )
            self.stats["canceled"] += 1
            self._event(
                tid,
                "canceled",
                "任务被人工取消，已释放资源",
                db.query_one("SELECT progress FROM gen_tasks WHERE id=?", (tid,))[
                    "progress"
                ],
            )
            bus.publish(
                "task",
                {"task_id": tid, "status": "canceled", "title": task["title"]},
                task["product_id"],
            )
        except Exception as e:  # noqa: BLE001
            self._fail(task, str(e))
        finally:
            self.stats["processed"] += 1

    def _fail(self, task: dict, err: str) -> None:
        tid = task["id"]
        cfg = db.get_setting("queue")
        retry = int(task.get("retry_count") or 0) + 1
        max_retry = int(
            task.get("max_retry")
            if task.get("max_retry") is not None
            else cfg.get("max_retry", 2)
        )
        if retry <= max_retry:
            backoff = float(cfg.get("retry_backoff_sec", 2)) * retry
            not_before = time.strftime(
                "%Y-%m-%d %H:%M:%S", time.localtime(time.time() + backoff)
            )
            db.execute(
                "UPDATE gen_tasks SET status='pending', retry_count=?, not_before=?, progress=0,"
                " error_msg=?, heartbeat_at=NULL WHERE id=?",
                (retry, not_before, err[:400], tid),
            )
            self.stats["retried"] += 1
            self._event(
                tid,
                "pending",
                f"第 {retry}/{max_retry} 次失败重试（{backoff:.0f}s 后）：{err[:80]}",
                0,
            )
            bus.publish(
                "task",
                {
                    "task_id": tid,
                    "status": "pending",
                    "progress": 0,
                    "message": f"失败重试 {retry}/{max_retry}",
                    "title": task["title"],
                },
                task["product_id"],
            )
        else:
            db.execute(
                "UPDATE gen_tasks SET status='failed', retry_count=?, error_msg=?, finished_at=? WHERE id=?",
                (retry - 1, err[:400], db.now(), tid),
            )
            self.stats["failed"] += 1
            self._event(tid, "failed", f"重试 {max_retry} 次后仍失败：{err[:120]}", 0)
            bus.publish(
                "task",
                {
                    "task_id": tid,
                    "status": "failed",
                    "title": task["title"],
                    "message": err[:120],
                },
                task["product_id"],
            )

    def _persist_assets(self, task: dict, result: dict, service) -> list[int]:
        ids: list[int] = []
        cid = task.get("creative_id")
        # 素材版本管理：同一次生成产出的全部文件共享同一版本号，
        # 同一创意下每重新生成一次即递增（v1 / v2 / v3 …）。
        if cid:
            row = db.query_one(
                "SELECT COALESCE(MAX(version),0)+1 AS v FROM assets WHERE product_id=? AND creative_id=?",
                (task["product_id"], cid),
            )
        else:
            row = db.query_one(
                "SELECT COALESCE(MAX(version),0)+1 AS v FROM assets"
                " WHERE product_id=? AND creative_id IS NULL AND kind=?",
                (task["product_id"], task["task_type"]),
            )
        version = int((row or {}).get("v") or 1)

        for f in result["files"]:
            kind = f.get("kind", task["task_type"])
            aid = db.execute(
                "INSERT INTO assets(product_id, task_id, creative_id, version, kind, name, file_path, mime,"
                " width, height, duration_sec, status, tags, meta_json, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,'pending',?,?,?)",
                (
                    task["product_id"],
                    task["id"],
                    cid,
                    version,
                    kind,
                    f.get("name", "asset"),
                    f.get("path", ""),
                    f.get("mime", "image/svg+xml"),
                    int(f.get("width") or 0),
                    int(f.get("height") or 0),
                    float(f.get("duration_sec") or 0),
                    db.jdump([f.get("direction")] if f.get("direction") else []),
                    db.jdump({**f, "meta": result["meta"]}),
                    db.now(),
                ),
            )
            ids.append(aid)
        return ids

    # ------------------------------------------------------------ 超时回收
    def _reaper_loop(self) -> None:
        while self._running:
            cfg = db.get_setting("queue")
            interval = max(1.0, float(cfg.get("heartbeat_sec", 3)))
            time.sleep(interval)
            if not self._running:
                break  # 已请求停止，不再访问数据库（避免停机后操作已关闭的连接）
            try:
                self._reap_once()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _reap_once(self) -> None:
        default_threshold = int(db.get_setting("queue").get("task_timeout_sec", 120))
        rows = db.query("SELECT * FROM gen_tasks WHERE status='running'")
        now_epoch = time.time()
        for r in rows:
            # 优先采用任务自身的 timeout_sec（入队时按任务类型写入），缺省回落全局配置
            threshold = int(r.get("timeout_sec") or default_threshold)
            hb = r.get("heartbeat_at") or r.get("started_at")
            if not hb:
                continue
            try:
                hb_epoch = time.mktime(time.strptime(hb, "%Y-%m-%d %H:%M:%S"))
            except Exception:
                continue
            if now_epoch - hb_epoch <= threshold:
                continue
            tid = r["id"]
            cfg = db.get_setting("queue")
            retry = int(r.get("retry_count") or 0) + 1
            max_retry = int(
                r.get("max_retry")
                if r.get("max_retry") is not None
                else cfg.get("max_retry", 2)
            )
            if retry <= max_retry:
                db.execute(
                    "UPDATE gen_tasks SET status='pending', retry_count=?, progress=0,"
                    " error_msg='心跳超时自动回收', heartbeat_at=NULL WHERE id=?",
                    (retry, tid),
                )
                msg = f"心跳超时（>{threshold}s）已回收，第 {retry}/{max_retry} 次重试"
                self.stats["retried"] += 1
            else:
                db.execute(
                    "UPDATE gen_tasks SET status='timeout', progress=0, error_msg='心跳超时自动回收',"
                    " finished_at=? WHERE id=?",
                    (db.now(), tid),
                )
                msg = f"心跳超时（>{threshold}s），重试次数已耗尽，标记为 timeout"
                self.stats["timeout"] += 1
            self._event(tid, "timeout", msg, 0)
            bus.publish(
                "task",
                {
                    "task_id": tid,
                    "status": "timeout",
                    "message": msg,
                    "title": r["title"],
                },
                r["product_id"],
            )
            db.audit(
                "system",
                "admin",
                "task_timeout_reaped",
                "task",
                tid,
                {"threshold_sec": threshold, "retry": retry},
            )

    # ------------------------------------------------------------ 人工操作
    def cancel(self, task_id: int, actor: str = "运营人员") -> dict:
        task = db.query_one("SELECT * FROM gen_tasks WHERE id=?", (task_id,))
        if not task:
            raise ValueError("任务不存在")
        if task["status"] in ("succeeded", "failed", "timeout", "canceled"):
            raise ValueError(f"任务已处于终态（{task['status']}），无法取消")
        if task["status"] == "pending":
            db.execute(
                "UPDATE gen_tasks SET status='canceled', cancel_flag=1, error_msg='用户主动取消',"
                " finished_at=? WHERE id=?",
                (db.now(), task_id),
            )
            self.stats["canceled"] += 1
            self._event(task_id, "canceled", "排队中的任务被人工取消", 0)
            bus.publish(
                "task",
                {"task_id": task_id, "status": "canceled", "title": task["title"]},
                task["product_id"],
            )
        else:
            db.execute("UPDATE gen_tasks SET cancel_flag=1 WHERE id=?", (task_id,))
            self._event(
                task_id,
                "running",
                "已标记取消，将在下一个进度节点安全退出",
                db.query_one("SELECT progress FROM gen_tasks WHERE id=?", (task_id,))[
                    "progress"
                ],
            )
        db.audit(
            actor,
            "operator",
            "cancel_task",
            "task",
            task_id,
            {"prev_status": task["status"]},
        )
        return db.query_one("SELECT * FROM gen_tasks WHERE id=?", (task_id,))

    def retry(self, task_id: int, actor: str = "运营人员") -> dict:
        task = db.query_one("SELECT * FROM gen_tasks WHERE id=?", (task_id,))
        if not task:
            raise ValueError("任务不存在")
        if task["status"] in ("pending", "running"):
            raise ValueError("任务尚未结束，无需重试")
        db.execute(
            "UPDATE gen_tasks SET status='pending', progress=0, cancel_flag=0, retry_count=0,"
            " error_msg='', not_before=NULL, started_at=NULL, finished_at=NULL, heartbeat_at=NULL WHERE id=?",
            (task_id,),
        )
        self._event(task_id, "pending", "运营人员手动触发重试", 0)
        bus.publish(
            "task",
            {
                "task_id": task_id,
                "status": "pending",
                "progress": 0,
                "message": "手动重试已入队",
                "title": task["title"],
            },
            task["product_id"],
        )
        db.audit(
            actor,
            "operator",
            "retry_task",
            "task",
            task_id,
            {"prev_status": task["status"]},
        )
        return db.query_one("SELECT * FROM gen_tasks WHERE id=?", (task_id,))


class _Canceled(Exception):
    pass


task_queue = TaskQueue()
