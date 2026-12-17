"""多模态素材生成服务。

支持两种 provider：
- `offline`：本地矢量渲染（utils.media），零依赖、即时可用，产出可预览可下载的 SVG 素材；
- `http_json`：对接外部生图/生视频 HTTP 服务（POST {prompt, params} → {url|b64|svg}）。

无论哪种 provider，都返回统一的 (file_path, meta) 结构，上层队列与素材库无需感知差异。
"""

from __future__ import annotations

import base64
import json
import re
import time
import urllib.request
from pathlib import Path

from .. import db
from ..config import ASSET_DIR
from ..utils import media


def _slug(text: str, limit: int = 24) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "-", str(text or "")).strip("-")
    return (s or "asset")[:limit]


class MediaService:
    def __init__(self, kind: str = "image"):
        self.kind = kind
        self.cfg = db.get_setting(
            "image_service" if kind == "image" else "video_service"
        )
        self.provider = str(self.cfg.get("provider", "offline"))

    @property
    def engine_name(self) -> str:
        if self.provider == "http_json" and self.cfg.get("base_url"):
            return f"remote:{self.cfg.get('model')}"
        return "offline:vector-render-v1"

    @property
    def simulated_latency(self) -> float:
        return float(
            self.cfg.get("simulated_latency_sec", 3 if self.kind == "image" else 6)
        )

    def generate(
        self,
        *,
        product: dict,
        creative: dict | None,
        prompt: str,
        params: dict | None = None,
        task_id: int = 0,
        attempt: int = 1,
        on_progress=None,
    ) -> dict:
        """执行生成，返回 {files: [...], meta: {...}}。on_progress(percent, message) 用于心跳回传。

        `params.simulate_failure = N` 为联调/演示钩子：前 N 次尝试主动抛错，
        用于验证队列的失败重试与退避逻辑。
        """
        params = params or {}
        sim_fail = int(params.get("simulate_failure") or 0)
        if sim_fail and attempt <= sim_fail:
            raise RuntimeError(
                f"[simulate_failure] 生成服务返回 503（第 {attempt} 次尝试，配置要求前 {sim_fail} 次失败）"
            )
        stage_msgs = [
            (12, "解析提示词与商品上下文"),
            (35, "构建构图与视觉参数"),
            (58, "渲染画面主体"),
            (80, "合成文案与卖点角标"),
            (94, "后处理与合规自检"),
        ]
        total = max(0.6, self.simulated_latency)
        step_sleep = total / (len(stage_msgs) + 1)
        for pct, msg in stage_msgs:
            if on_progress:
                on_progress(pct, msg)
            time.sleep(step_sleep)

        out_dir = ASSET_DIR / str(product.get("id", 0))
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        results: list[dict] = []
        meta: dict = {
            "provider": self.provider,
            "engine": self.engine_name,
            "params": params,
        }

        if self.provider == "http_json" and self.cfg.get("base_url"):
            try:
                results, meta = self._remote(product, prompt, params, out_dir, stamp)
            except Exception as e:  # noqa: BLE001
                meta["remote_error"] = str(e)
                results = []

        if not results:
            results = self._offline(
                product, creative, prompt, params, out_dir, stamp, task_id
            )

        if on_progress:
            on_progress(100, "生成完成，写入素材库")
        meta["files_count"] = len(results)
        meta["elapsed_sec"] = round(total, 2)
        return {"files": results, "meta": meta}

    # ------------------------------------------------------------ 离线渲染
    def _offline(
        self, product, creative, prompt, params, out_dir: Path, stamp: str, task_id: int
    ) -> list[dict]:
        cj = (creative or {}).get("content_json") or {}
        idx = int(cj.get("index", params.get("index", 0)) or 0)
        kind = (creative or {}).get("kind") or (
            "video_script" if self.kind == "video" else "main_image"
        )
        files: list[dict] = []

        if self.kind == "image":
            plan = (
                cj
                if kind == "main_image"
                else {
                    "direction": cj.get("hook", "") or "AI 主图",
                    "layout": params.get("layout", "主体居中 + 左文右物"),
                    "headline": cj.get("hook", "核心卖点")[:12],
                    "sub_copy": (cj.get("title") or "")[:16],
                    "badges": [s.get("purpose", "") for s in (cj.get("shots") or [])][
                        :3
                    ]
                    or ["AI 生成"],
                    "visual_hint": params.get(
                        "visual_hint", "由脚本钩子推导的主图方向"
                    ),
                }
            )
            svg = media.render_main_image(plan, product, idx)
            name = f"主图_{_slug(plan.get('direction') or 'AI方案')}_{stamp}.svg"
            path = out_dir / f"task{task_id}_{name}"
            path.write_text(svg, encoding="utf-8")
            files.append(
                {
                    "name": name,
                    "path": str(path),
                    "mime": "image/svg+xml",
                    "width": 1024,
                    "height": 1024,
                    "kind": "image",
                    "direction": plan.get("direction", ""),
                    "layout": plan.get("layout", ""),
                }
            )
        else:
            script = (
                cj
                if kind == "video_script"
                else {
                    "title": cj.get("headline") or "短视频脚本",
                    "hook": cj.get("headline") or "",
                    "hook_type": cj.get("direction") or "痛点直击型",
                    "total_duration": "30s",
                    "shots": [],
                }
            )
            poster = media.render_video_poster(script, product, idx)
            sheet = media.render_storyboard(script, product, idx)
            p1 = (
                out_dir
                / f"task{task_id}_视频封面_{_slug(script.get('title'))}_{stamp}.svg"
            )
            p2 = (
                out_dir
                / f"task{task_id}_分镜接触印样_{_slug(script.get('title'))}_{stamp}.svg"
            )
            p1.write_text(poster, encoding="utf-8")
            p2.write_text(sheet, encoding="utf-8")
            shots = script.get("shots") or []
            files.append(
                {
                    "name": f"视频封面_{script.get('title')}_{stamp}.svg",
                    "path": str(p1),
                    "mime": "image/svg+xml",
                    "width": 1024,
                    "height": 1024,
                    "kind": "video",
                    "duration_sec": float(
                        re.sub(r"[^\d.]", "", str(script.get("total_duration") or "30"))
                        or 30
                    ),
                    "is_poster": True,
                }
            )
            files.append(
                {
                    "name": f"分镜接触印样_{script.get('title')}_{stamp}.svg",
                    "path": str(p2),
                    "mime": "image/svg+xml",
                    "width": 1120,
                    "height": 0,
                    "kind": "video",
                    "shots_count": len(shots),
                    "is_storyboard": True,
                }
            )
        return files

    # ------------------------------------------------------------ 远程服务
    def _remote(self, product, prompt, params, out_dir: Path, stamp: str):
        base = str(self.cfg.get("base_url")).rstrip("/")
        endpoint = f"{base}/{'images/generations' if self.kind == 'image' else 'videos/generations'}"
        body = {
            "model": self.cfg.get("model"),
            "prompt": prompt,
            "size": self.cfg.get("size", "1024x1024") if self.kind == "image" else None,
            "duration": self.cfg.get("duration_sec", 15)
            if self.kind == "video"
            else None,
            **{k: v for k, v in params.items() if k not in ("index",)},
        }
        req = urllib.request.Request(
            endpoint,
            data=json.dumps({k: v for k, v in body.items() if v is not None}).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.cfg.get('api_key', '')}",
            },
            method="POST",
        )
        with urllib.request.urlopen(
            req, timeout=float(self.cfg.get("timeout_sec", 60))
        ) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        meta = {
            "provider": "http_json",
            "engine": self.engine_name,
            "remote_response_keys": list(payload.keys()),
        }
        files: list[dict] = []
        items = payload.get("data") or payload.get("output") or []
        if isinstance(items, dict):
            items = [items]
        for i, item in enumerate(items):
            url = item.get("url") or item.get("image_url")
            b64 = item.get("b64_json") or item.get("base64") or item.get("svg")
            ext = "mp4" if self.kind == "video" else "png"
            name = f"{self.kind}_{_slug(str(i))}_{stamp}.{ext}"
            path = out_dir / f"remote_{name}"
            if url:
                with urllib.request.urlopen(url, timeout=120) as r:
                    path.write_bytes(r.read())
            elif b64:
                if isinstance(b64, str) and b64.strip().startswith("<svg"):
                    path = path.with_suffix(".svg")
                    path.write_text(b64, encoding="utf-8")
                else:
                    path.write_bytes(base64.b64decode(b64))
            else:
                continue
            files.append(
                {
                    "name": name,
                    "path": str(path),
                    "mime": "video/mp4" if self.kind == "video" else "image/png",
                    "kind": self.kind,
                    "width": 1024,
                    "height": 1024,
                }
            )
        return files, meta


def build_prompt(product: dict, creative: dict | None, extra: str = "") -> str:
    """由商品与创意方案拼装生成提示词，保证生成物与商品强绑定。"""
    cj = (creative or {}).get("content_json") or {}
    parts = [
        f"商品：{product.get('title')}",
        f"品类：{product.get('category')}｜品牌：{product.get('brand')}｜季节：{product.get('season')}",
        f"卖点：{'、'.join(str(x) for x in (product.get('selling_points') or []))}",
        f"目标人群：{product.get('target_audience')}",
    ]
    if creative:
        parts.append(
            f"创意类型：{'主图方案' if creative.get('kind') == 'main_image' else '短视频脚本'}"
        )
        parts.append(f"方向：{creative.get('direction') or cj.get('direction', '')}")
        for k, label in (
            ("headline", "主文案"),
            ("sub_copy", "副文案"),
            ("layout", "构图版式"),
            ("visual_hint", "视觉呈现"),
            ("hook", "开头钩子"),
            ("hook_type", "钩子类型"),
        ):
            if cj.get(k):
                parts.append(f"{label}：{cj[k]}")
        if cj.get("badges"):
            parts.append(f"卖点角标：{'、'.join(str(b) for b in cj['badges'][:3])}")
    if extra:
        parts.append(f"补充要求：{extra}")
    parts.append("要求：合规无绝对化用语、无指名竞品、画面干净、移动端可读。")
    return "\n".join(parts)
