"""LLM 客户端抽象。

两种模式：
1. `openai_compatible`：标准 /chat/completions 接口（OpenAI、DeepSeek、通义、vLLM 等均可）；
2. `offline`：内置确定性推理引擎（offline_engine），无需网络与密钥即可产出
   结构完整、数据驱动的运营内容，保证项目在任何环境可运行演示。

上层（orchestrator）只依赖 `generate(scene, ctx)`，不感知底层差异。
"""

from __future__ import annotations

import json
import re
import time

from .. import db


class LLMError(RuntimeError):
    pass


class LLMClient:
    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or db.get_setting("llm")

    @property
    def provider(self) -> str:
        return str(self.cfg.get("provider", "offline"))

    @property
    def engine_name(self) -> str:
        if self.provider == "openai_compatible" and self.cfg.get("api_key"):
            return f"openai-compatible:{self.cfg.get('model')}"
        return "offline:rule-synthesis-v2"

    @property
    def online(self) -> bool:
        return (
            self.provider == "openai_compatible"
            and bool(self.cfg.get("api_key"))
            and bool(self.cfg.get("enabled", True))
        )

    # ------------------------------------------------------------ 底层调用
    def chat(
        self,
        messages: list[dict],
        temperature: float | None = None,
        json_mode: bool = True,
    ) -> str:
        if not self.online:
            raise LLMError("当前为离线模式，未配置可用的大模型服务")
        body = {
            "model": self.cfg.get("model"),
            "messages": messages,
            "temperature": float(
                temperature
                if temperature is not None
                else self.cfg.get("temperature", 0.4)
            ),
            "max_tokens": int(self.cfg.get("max_tokens", 4096)),
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}

        import urllib.request

        base = str(self.cfg.get("base_url") or "").rstrip("/")
        req = urllib.request.Request(
            f"{base}/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.cfg.get('api_key')}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                req, timeout=float(self.cfg.get("timeout_sec", 90))
            ) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            raise LLMError(f"调用大模型失败：{e}") from e
        try:
            return payload["choices"][0]["message"]["content"]
        except Exception as e:
            raise LLMError(f"大模型返回结构异常：{str(payload)[:300]}") from e

    # ------------------------------------------------------------ 结构化生成
    def generate(self, scene: str, ctx: dict) -> tuple[dict, str]:
        """返回 (结构化结果, 使用的引擎名)。在线失败自动降级为离线引擎。"""
        from . import offline_engine, prompts

        pid = (ctx.get("product") or {}).get("id")
        t0 = time.time()
        if self.online:
            try:
                messages = prompts.build(scene, ctx)
                raw = self.chat(messages)
                data = _extract_json(raw)
                db.log_ai_usage(
                    scene, pid, self.engine_name, int((time.time() - t0) * 1000), True
                )
                return data, self.engine_name
            except Exception as e:  # noqa: BLE001
                db.log_ai_usage(
                    scene,
                    pid,
                    self.engine_name,
                    int((time.time() - t0) * 1000),
                    False,
                    str(e),
                )
        data = offline_engine.synthesize(scene, ctx)
        db.log_ai_usage(
            scene,
            pid,
            "offline:rule-synthesis-v2",
            int((time.time() - t0) * 1000),
            True,
        )
        return data, "offline:rule-synthesis-v2"

    def polish(self, scene: str, ctx: dict, target: dict) -> tuple[dict, str]:
        """对已有内容做二次加工（在线模式重写，离线模式做规范化润色）。"""
        from . import offline_engine, prompts

        pid = (ctx.get("product") or {}).get("id")
        t0 = time.time()
        if self.online:
            try:
                messages = prompts.build(scene, {**ctx, "rewrite_target": target})
                raw = self.chat(messages)
                data = _extract_json(raw)
                db.log_ai_usage(
                    scene, pid, self.engine_name, int((time.time() - t0) * 1000), True
                )
                return data, self.engine_name
            except Exception as e:  # noqa: BLE001
                db.log_ai_usage(
                    scene,
                    pid,
                    self.engine_name,
                    int((time.time() - t0) * 1000),
                    False,
                    str(e),
                )
        data = offline_engine.polish(scene, target)
        db.log_ai_usage(
            scene,
            pid,
            "offline:rule-synthesis-v2",
            int((time.time() - t0) * 1000),
            True,
        )
        return data, "offline:rule-synthesis-v2"


def _extract_json(raw: str) -> dict:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    try:
        return json.loads(raw)
    except Exception:
        m = re.search(r"\{[\s\S]*\}", raw)
        if m:
            return json.loads(m.group(0))
        raise LLMError("无法从模型输出中解析 JSON 结构")
