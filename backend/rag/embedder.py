"""向量化器。

优先使用远程 Embedding 服务（OpenAI 兼容 /embeddings）；未配置时退回
本地哈希向量（hashing trick + 字符 n-gram），保证系统在完全离线环境下
依然可运行，检索质量对中文运营语料足够。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from collections.abc import Iterable

DIM = 768
_REMOTE_FAILED = False
_ASCII_WORD = re.compile(r"[a-zA-Z0-9_+\-]+")
_CJK = re.compile(r"[\u4e00-\u9fff]")

# 中文运营高频停用词（避免噪声主导向量）
_STOP = {
    "的",
    "了",
    "是",
    "在",
    "和",
    "与",
    "或",
    "及",
    "对",
    "为",
    "以",
    "把",
    "被",
    "一个",
    "我们",
    "可以",
    "需要",
    "进行",
    "通过",
    "以及",
    "并且",
    "the",
    "and",
    "for",
    "with",
}


def tokenize(text: str) -> list[str]:
    """中文 unigram + bigram，英文/数字按单词。"""
    text = text.lower()
    tokens: list[str] = []
    for w in _ASCII_WORD.findall(text):
        if w not in _STOP and len(w) > 1:
            tokens.append(w)
    cjk = _CJK.findall(text)
    for ch in cjk:
        if ch not in _STOP:
            tokens.append(ch)
    for i in range(len(cjk) - 1):
        bg = cjk[i] + cjk[i + 1]
        if bg not in _STOP:
            tokens.append(bg)
    # 数字+单位等关键组合
    tokens.extend(re.findall(r"\d+(?:\.\d+)?(?:%|w|万|元|℃|upf\d*)", text))
    return tokens


def _hash_idx(token: str) -> tuple[int, float]:
    h = hashlib.md5(token.encode("utf-8")).digest()
    idx = int.from_bytes(h[:4], "big") % DIM
    sign = 1.0 if h[4] % 2 == 0 else -1.0
    return idx, sign


def local_embed(text: str) -> list[float]:
    vec = [0.0] * DIM
    tokens = tokenize(text)
    if not tokens:
        return vec
    for t in tokens:
        idx, sign = _hash_idx(t)
        # 词的判别力加权：长词权重更高
        w = 1.0 if len(t) <= 2 else 1.6
        vec[idx] += sign * w
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


class Embedder:
    """带远程优先、本地兜底与批量缓存的嵌入器。"""

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or {}
        self.provider = str(self.cfg.get("provider", "local")).lower()
        self.model = self.cfg.get("embedding_model", "text-embedding-3-small")

    @property
    def name(self) -> str:
        if self.provider == "openai_compatible" and self.cfg.get("api_key"):
            return f"remote:{self.model}"
        return "local:hash-ngram-768"

    def embed(self, texts: Iterable[str]) -> list[list[float]]:
        texts = list(texts)
        if self.provider == "openai_compatible" and self.cfg.get("api_key"):
            try:
                return self._remote(texts)
            except Exception as exc:  # noqa: BLE001
                # 远程失败降级本地：必须在控制台留痕，否则用户以为接了在线向量化、
                # 实际检索质量已悄悄变了（静默降级比直接报错更难排查）。
                global _REMOTE_FAILED
                if not _REMOTE_FAILED:
                    _REMOTE_FAILED = True
                    print(
                        f"     [RAG] 远程 Embedding 调用失败，已降级为本地哈希向量：{exc}",
                        file=sys.stderr,
                    )
        return [local_embed(t) for t in texts]

    def embed_one(self, text: str) -> list[float]:
        return self.embed([text])[0]

    def _remote(self, texts: list[str]) -> list[list[float]]:
        # 与 agent/llm.py 保持一致：只用标准库，避免引入 httpx 等第三方依赖
        import urllib.request

        base = str(self.cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
        req = urllib.request.Request(
            f"{base}/embeddings",
            data=json.dumps(
                {"model": self.model, "input": texts}, ensure_ascii=False
            ).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.cfg.get('api_key')}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))["data"]
        return [d["embedding"] for d in sorted(data, key=lambda x: x["index"])]


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def dumps(vec: list[float]) -> str:
    return json.dumps([round(v, 6) for v in vec])


def loads(raw: str | None) -> list[float]:
    if not raw:
        return []
    try:
        return json.loads(raw)
    except Exception:
        return []
