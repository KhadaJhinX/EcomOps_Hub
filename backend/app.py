"""应用装配与启动入口。"""

from __future__ import annotations

import socket
import sys
import webbrowser
from pathlib import Path

# 允许以 `python run.py` 直接启动
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import db, seed
from backend.config import FRONTEND_DIR
from backend.events import bus
from backend.queue import task_queue
from backend.rag import graph, store
from backend.routes import register
from backend.webframework import App, ok, serve


def build_app() -> App:
    print("=" * 66)
    print(
        "  电商运营中枢 EcomOps Hub · 智能运营工作台（前端 / 后端 / Agent / RAG 全栈）"
    )
    print("=" * 66)

    print("  ▸ 初始化数据库…")
    db.init_db()

    print("  ▸ 检查示例数据集…")
    if seed.seed_all():
        print("     已灌入示例店铺与商品运营数据集")
    else:
        print("     示例数据已存在，跳过")

    print("  ▸ 构建 RAG 知识库索引…")
    store.ensure_kb_index()
    stats = store.kb_stats()
    print(f"     知识库：{stats['documents']} 篇文档 / {stats['chunks']} 个检索片段")

    print("  ▸ 抽取知识图谱（关系提纯层）…")
    kg = graph.ensure_graph()
    if kg["extractor"] == "empty":
        print("     知识库为空，跳过图谱抽取")
    elif kg["rebuilt"]:
        print(
            f"     图谱：{kg['entities']} 个实体 / {kg['relations']} 条关系（新抽取）"
        )
    else:
        print(
            f"     图谱：{kg['entities']} 个实体 / {kg['relations']} 条关系（沿用缓存）"
        )

    app = App(static_dir=str(FRONTEND_DIR))
    register(app)

    @app.route("GET", "/api/health")
    def health(req):
        return ok(
            {
                "status": "ok",
                "kb": stats,
                "kg": {"entities": kg["entities"], "relations": kg["relations"]},
                "queue": task_queue.status()["concurrency"],
                "llm_engine": db.get_setting("llm").get("provider"),
            }
        )

    task_queue.start()
    return app


def _pick_port(host: str, port: int, tries: int = 10) -> tuple[int, list[str]]:
    """端口被占用时依次向后探测，返回 (可用端口, 提示列表)。

    与 KnowledgeBase_Hub 的 `_pick_port` 行为一致：两个项目默认端口都是 8787，
    谁后启动谁自动让位，因此可以同时运行、无需手动改端口。
    """
    msgs: list[str] = []
    remain = tries
    cur = port
    while True:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind((host, cur))
            sock.close()
            return cur, msgs
        except OSError:
            sock.close()
            if remain <= 0:
                raise RuntimeError(
                    f"端口 {port} ~ {cur} 均被占用，无法启动服务"
                ) from None
            msgs.append(f"   端口 {cur} 已被占用，尝试 {cur + 1} …")
            cur += 1
            remain -= 1


def main() -> None:
    import argparse
    import errno

    parser = argparse.ArgumentParser(
        description="电商运营中枢 EcomOps Hub · 全栈演示服务"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument(
        "--open",
        action="store_true",
        help="启动后自动打开浏览器（默认不打开，请自行访问控制台地址）",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="（兼容保留）显式不自动打开浏览器；现已是默认行为",
    )
    args = parser.parse_args()

    app = build_app()

    def _on_ready(ready_url: str) -> None:
        # 仅在端口绑定成功后才打印地址
        print(f"\n  ▸ 运营工作台地址：{ready_url}")
        print("  ▸ 按 Ctrl+C 停止服务\n")
        # 默认不自动打开浏览器（由使用者自行访问）；需要时用 --open 打开
        if args.open and not args.no_browser:
            try:
                webbrowser.open(ready_url)
            except Exception:
                pass

    # 端口探测：默认端口被占用时自动向后让位（与 KnowledgeBase_Hub 一致，两项目可同时启动）
    try:
        port, fallback_msgs = _pick_port(args.host, args.port, 10)
    except RuntimeError as exc:
        print(
            f"\n  ✗ {exc}\n    可用 --port 指定其它端口，例如：python run.py --port 8899\n",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc

    if port != args.port:
        print()
        for msg in fallback_msgs:
            print(msg)
        print(
            f"  ▸ 端口 {args.port} 已被占用，已自动切换到 {port}"
            "（如需固定端口可用 --port 指定）"
        )

    try:
        serve(app, host=args.host, port=port, event_bus=bus, on_ready=_on_ready)
    except OSError as exc:
        # 探测通过但绑定仍失败（Windows 保留端口段 / 竞态）时给出可操作提示，
        # 而不是抛一大段原始 traceback 让使用者无从下手。
        bind_errors = {errno.EADDRINUSE, errno.EACCES, 10048, 10013}
        if exc.errno in bind_errors:
            print(
                f"\n  ✗ 端口 {port} 无法绑定（已被其他程序占用，或被 Windows 保留端口段占用）。\n"
                f"    换个端口重试即可，例如：python run.py --port 8899\n",
                file=sys.stderr,
            )
            print(f"    查看占用者： netstat -ano | findstr :{port}", file=sys.stderr)
            print(
                "    查看系统保留端口段： netsh int ipv4 show excludedportrange protocol=tcp\n",
                file=sys.stderr,
            )
            raise SystemExit(1) from exc
        raise


if __name__ == "__main__":
    main()
