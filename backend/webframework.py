"""零依赖微型 Web 框架（基于 Python 标准库 http.server）。

在无法安装 FastAPI/Flask 的离线环境下提供等价能力：
- 路径参数路由（/api/products/{pid}/skus）
- JSON / 表单 / multipart 文件上传解析
- 静态文件服务（含 Range 与缓存头）
- SSE 事件流（用于任务状态实时回传）
- 统一错误处理与请求上下文（角色权限）
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import socket
import threading
import time
import traceback
import urllib.parse
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

# ---------------------------------------------------------------- Response


class Response:
    def __init__(
        self,
        body: bytes | str = b"",
        status: int = 200,
        content_type: str = "application/json; charset=utf-8",
        headers: dict | None = None,
    ):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.body = body
        self.status = status
        self.content_type = content_type
        self.headers = headers or {}


def json_resp(data: Any, status: int = 200) -> Response:
    return Response(
        json.dumps(data, ensure_ascii=False, default=str),
        status=status,
        content_type="application/json; charset=utf-8",
    )


def err_resp(
    message: str, status: int = 400, code: str = "bad_request", **extra
) -> Response:
    return json_resp(
        {"ok": False, "error": {"code": code, "message": message, **extra}},
        status=status,
    )


def ok(data: Any = None, **extra) -> Response:
    payload = {"ok": True}
    if data is not None:
        payload["data"] = data
    payload.update(extra)
    return json_resp(payload)


def content_disposition(filename: str, inline: bool = False) -> str:
    """构造符合 RFC 6266 的 Content-Disposition。

    HTTP/1.1 的响应头只能按 latin-1 编码（`send_header` 用 strict 编码写入），
    而本项目的素材文件名是中文 —— 直接拼进响应头会抛 UnicodeEncodeError，
    并且此时 200 的状态行已经进了缓冲区，最终在同一个连接里拼出
    「200 响应头 + 400 JSON」两段内容，浏览器只能显示一张破图。

    因此这里同时给出两种形式的文件名：
      · `filename=`    ASCII 降级名，供不支持 `filename*` 的老客户端兜底；
      · `filename*=`   percent-encode 后的真实文件名，现代浏览器一律优先采用。
    """
    kind = "inline" if inline else "attachment"
    ascii_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename).strip("_") or "download"
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{urllib.parse.quote(filename, safe='')}"


class HTTPError(Exception):
    def __init__(self, status: int, message: str, code: str = "error"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


# ---------------------------------------------------------------- Request


class UploadedFile:
    def __init__(self, filename: str, content: bytes, content_type: str = ""):
        self.filename = filename
        self.content = content
        self.content_type = content_type


class Request:
    def __init__(
        self, method: str, raw_path: str, headers: dict, body: bytes, client: str = ""
    ):
        self.method = method
        self.raw_path = raw_path
        self.headers = {k.lower(): v for k, v in headers.items()}
        self.body = body or b""
        self.client = client
        parsed = urllib.parse.urlsplit(raw_path)
        self.path = urllib.parse.unquote(parsed.path)
        self.query: dict[str, str] = {
            k: v[0]
            for k, v in urllib.parse.parse_qs(
                parsed.query, keep_blank_values=True
            ).items()
        }
        self.params: dict[str, str] = {}
        self._json: Any = None
        self._form: dict | None = None
        self._files: dict[str, UploadedFile] = {}

    # ---- 身份（简化版角色体系：由前端切换并随请求头传递） ----
    # 注意：HTTP 头仅支持 latin-1，中文姓名需由客户端 percent-encode 后传递
    @property
    def actor(self) -> str:
        raw = self.headers.get("x-actor") or "运营人员·小林"
        try:
            return urllib.parse.unquote(raw)
        except Exception:
            return raw

    @property
    def role(self) -> str:
        raw = self.headers.get("x-role") or "operator"
        try:
            return urllib.parse.unquote(raw)
        except Exception:
            return raw

    def require_role(self, *roles: str) -> None:
        if self.role not in roles:
            raise HTTPError(
                403,
                f"当前角色（{self.role}）无权执行该操作，需要：{'/'.join(roles)}",
                "forbidden",
            )

    # ---- 数据解析 ----
    def json(self, default: Any = None) -> Any:
        if self._json is None:
            if not self.body:
                return default if default is not None else {}
            try:
                self._json = json.loads(self.body.decode("utf-8"))
            except Exception:
                return default if default is not None else {}
        return self._json

    def q(self, key: str, default: str = "") -> str:
        return self.query.get(key, default)

    def q_int(self, key: str, default: int = 0) -> int:
        try:
            return int(self.query.get(key, default))
        except Exception:
            return default

    def parse_form(self) -> None:
        if self._form is not None:
            return
        ctype = self.headers.get("content-type", "")
        self._form = {}
        if ctype.startswith("multipart/form-data"):
            self._parse_multipart(ctype)
        elif ctype.startswith("application/x-www-form-urlencoded"):
            self._form = {
                k: v[0]
                for k, v in urllib.parse.parse_qs(
                    self.body.decode("utf-8", "ignore")
                ).items()
            }
        elif ctype.startswith("application/json"):
            self._form = self.json({}) or {}

    def _parse_multipart(self, ctype: str) -> None:
        m = re.search(r"boundary=(?:\"([^\"]+)\"|([^;]+))", ctype)
        if not m:
            return
        boundary = (m.group(1) or m.group(2)).strip().encode()
        sep = b"--" + boundary
        parts = self.body.split(sep)
        for part in parts:
            if not part or part in (b"--", b"--\r\n", b"\r\n"):
                continue
            if part.startswith(b"\r\n"):
                part = part[2:]
            if part.endswith(b"\r\n"):
                part = part[:-2]
            if part in (b"", b"--"):
                continue
            head_end = part.find(b"\r\n\r\n")
            if head_end == -1:
                continue
            head = part[:head_end].decode("utf-8", "ignore")
            content = part[head_end + 4 :]
            disp = ""
            ptype = ""
            for line in head.splitlines():
                if line.lower().startswith("content-disposition:"):
                    disp = line
                elif line.lower().startswith("content-type:"):
                    ptype = line.split(":", 1)[1].strip()
            nm = re.search(r'name="([^"]*)"', disp)
            fn = re.search(r'filename="([^"]*)"', disp)
            name = nm.group(1) if nm else ""
            if fn:
                self._files[name] = UploadedFile(fn.group(1), content, ptype)
            elif name:
                self._form[name] = content.decode("utf-8", "ignore")

    def form(self, key: str, default: str = "") -> str:
        self.parse_form()
        return (self._form or {}).get(key, default)

    def files(self) -> dict[str, UploadedFile]:
        self.parse_form()
        return self._files


# ---------------------------------------------------------------- Router


class Router:
    def __init__(self):
        self.routes: list[tuple[str, re.Pattern, Callable]] = []

    def add(self, method: str, pattern: str, handler: Callable) -> None:
        regex = re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern)
        self.routes.append((method.upper(), re.compile(f"^{regex}$"), handler))

    def _decorator(self, method: str, pattern: str):
        def wrap(fn):
            self.add(method, pattern, fn)
            return fn

        return wrap

    def get(self, p):
        return self._decorator("GET", p)

    def post(self, p):
        return self._decorator("POST", p)

    def put(self, p):
        return self._decorator("PUT", p)

    def delete(self, p):
        return self._decorator("DELETE", p)

    def match(self, method: str, path: str):
        path_matched = False
        for m, rx, handler in self.routes:
            mo = rx.match(path)
            if not mo:
                continue
            path_matched = True
            if m == method.upper():
                return handler, mo.groupdict()
        if path_matched:
            raise HTTPError(
                405, f"方法 {method} 不被支持：{path}", "method_not_allowed"
            )
        return None, None


# ---------------------------------------------------------------- App


class App:
    def __init__(self, static_dir: str | None = None):
        self.router = Router()
        self.static_dir = static_dir
        self.sse_handlers: dict[str, Callable] = {}
        self.started_at = time.time()

    def route(self, method: str, pattern: str):
        return self.router._decorator(method, pattern)


_STREAM_PLACEHOLDER = object()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "EcomOpsHub/1.0"

    # 静默默认日志，改用自定义
    def log_message(self, fmt, *args):
        if os.environ.get("ECOM_HTTP_LOG") == "1":
            print(f"[http] {self.address_string()} {fmt % args}")

    @property
    def app(self) -> App:
        return self.server.app  # type: ignore[attr-defined]

    def _read_body(self) -> bytes:
        length = int(self.headers.get("content-length") or 0)
        if length <= 0:
            return b""
        buf = b""
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 1 << 20))
            if not chunk:
                break
            buf += chunk
            remaining -= len(chunk)
        return buf

    def _send(self, resp: Response) -> None:
        try:
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.content_type)
            self.send_header("Content-Length", str(len(resp.body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "*")
            self.send_header(
                "Access-Control-Allow-Methods", "GET,POST,PUT,DELETE,OPTIONS"
            )
            self.send_header("Cache-Control", "no-store")
            for k, v in resp.headers.items():
                self.send_header(k, v)
            self.end_headers()
        except (UnicodeEncodeError, ValueError):
            # 响应头必须能按 latin-1 编码。一旦某个 header 值不满足（最容易踩的是把中文
            # 文件名塞进 Content-Disposition），异常会发生在 end_headers() 之前 ——
            # 此时状态行与部分响应头**已经写进缓冲区**，若不清理就再发一个错误响应，
            # 同一个连接里会拼出两段响应，客户端拿到的是无法解析的垃圾（表现为图片全部显示不出来）。
            # 因此这里先丢弃半截响应头，再回一段干净、可解析的 JSON 错误。
            traceback.print_exc()
            body = json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "bad_header",
                        "message": "响应头包含 HTTP 不允许的字符（仅支持 latin-1）",
                    },
                },
                ensure_ascii=False,
            ).encode("utf-8")
            self._headers_buffer = []
            self.send_response(500)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.command != "HEAD":
            self.wfile.write(resp.body)

    # ---------- 静态文件 ----------
    def _serve_static(self, path: str) -> bool:
        static_dir = self.app.static_dir
        if not static_dir:
            return False
        rel = urllib.parse.unquote(path.lstrip("/"))
        if rel.startswith("api/"):
            return False
        if rel == "" or rel.endswith("/"):
            rel = rel + "index.html"
        target = os.path.normpath(os.path.join(static_dir, rel))
        if not target.startswith(os.path.normpath(static_dir)):
            return False  # 防目录穿越
        if os.path.isdir(target):
            target = os.path.join(target, "index.html")
        if not os.path.isfile(target):
            return False
        ctype = mimetypes.guess_type(target)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in (
            "application/javascript",
            "application/json",
        ):
            ctype += "; charset=utf-8"
        with open(target, "rb") as f:
            data = f.read()
        self._send(Response(data, 200, ctype))
        return True

    # ---------- 请求分发 ----------
    def _dispatch(self, method: str) -> None:
        try:
            body = self._read_body()
        except Exception:
            body = b""
        req = Request(
            method,
            self.path,
            dict(self.headers),
            body,
            self.client_address[0] if self.client_address else "",
        )
        try:
            if req.method == "OPTIONS":
                self._send(Response(b"", 204))
                return

            # SSE 事件流
            if req.path.startswith("/api/tasks/stream"):
                self._handle_sse(req)
                return

            handler, params = self.app.router.match(req.method, req.path)
            if handler is None:
                if self._serve_static(req.path):
                    return
                raise HTTPError(404, f"接口或资源不存在：{req.path}", "not_found")
            req.params = params or {}
            result = handler(req)
            if isinstance(result, Response):
                self._send(result)
            else:
                self._send(json_resp(result))
        except HTTPError as e:
            self._send(err_resp(e.message, e.status, e.code))
        except ValueError as e:
            # 业务校验类异常统一映射为 400，避免暴露为服务端错误
            self._send(err_resp(str(e), 400, "invalid_request"))
        except BrokenPipeError:
            pass
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._send(err_resp(f"服务内部错误：{e}", 500, "internal_error"))

    def _handle_sse(self, req: Request) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        last_id = req.q_int("since", 0)
        deadline = time.time() + 60
        try:
            while time.time() < deadline:
                events = self.server.event_bus.poll(
                    last_id, req.q("product_id") or None
                )  # type: ignore[attr-defined]
                if events:
                    for ev in events:
                        last_id = max(last_id, ev["id"])
                        payload = json.dumps(ev, ensure_ascii=False)
                        self.wfile.write(
                            f"id: {ev['id']}\ndata: {payload}\n\n".encode()
                        )
                    self.wfile.flush()
                else:
                    self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
                time.sleep(0.8)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def do_HEAD(self):
        self._dispatch("GET")


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128
    # Windows 的 SO_REUSEADDR 语义与 POSIX 不同：它允许「第二个进程绑定同一端口」，
    # 导致重复启动时两个实例静默共享端口、请求被随机分流（两边各有自己的队列与库连接）。
    # 因此 Windows 下关闭它并用 SO_EXCLUSIVEADDRUSE 独占，重复启动会立刻报错；
    # POSIX 下保留 True，仅用于快速重启时跳过 TIME_WAIT，不会造成端口劫持。
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass  # 不支持时退回默认行为，不影响启动
        super().server_bind()

    def __init__(self, addr, handler, app: App, event_bus):
        super().__init__(addr, handler)
        self.app = app
        self.event_bus = event_bus


class EventBus:
    """轻量事件总线：任务状态变更写入环形缓冲，供 SSE / 轮询消费。"""

    def __init__(self, capacity: int = 500):
        self._events: list[dict] = []
        self._seq = 0
        self._lock = threading.Lock()
        self._capacity = capacity

    def publish(self, topic: str, payload: dict, product_id: Any = None) -> None:
        with self._lock:
            self._seq += 1
            self._events.append(
                {
                    "id": self._seq,
                    "topic": topic,
                    "product_id": product_id,
                    "ts": time.strftime("%H:%M:%S"),
                    "payload": payload,
                }
            )
            if len(self._events) > self._capacity:
                self._events = self._events[-self._capacity :]

    def poll(self, since: int, product_id: str | None = None) -> list[dict]:
        with self._lock:
            items = [e for e in self._events if e["id"] > since]
        if product_id:
            items = [
                e for e in items if str(e.get("product_id")) in ("", "None", product_id)
            ]
        return items[:50]


def serve(
    app: App,
    host: str = "127.0.0.1",
    port: int = 8787,
    event_bus: EventBus | None = None,
    on_ready: Callable[[str], None] | None = None,
):
    """启动 HTTP 服务。

    绑定成功后才回调 `on_ready(base_url)`（用于打印地址 / 打开浏览器），
    这样端口被占用时不会先打出一条「地址：…」再抛错，避免误导使用者。
    """
    bus = event_bus or EventBus()
    httpd = _Server((host, port), _Handler, app, bus)  # 绑定失败会在此抛出 OSError
    print(f"  ▸ 服务已启动：http://{host}:{port}")
    if on_ready is not None:
        try:
            on_ready(f"http://{host}:{port}/")
        except Exception:  # noqa: BLE001 —— 回调失败不应影响服务
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  ▸ 正在关闭服务…")
    finally:
        httpd.shutdown()
        httpd.server_close()
    return httpd
