"""向量存储抽象层（零第三方依赖）。

## 为什么需要它

课程方案里向量检索交给 Milvus 这类专业向量库。本项目坚持零第三方依赖，
但如果 `kb_chunks` 的暴力余弦扫描直接写死在 `retriever` 里，将来要换成
专业矢量库就得改动检索主体，耦合过重。

这里抽出一层极薄的存储接口：

| 职责 | 谁来做 |
| --- | --- |
| 打分与融合策略 | `retriever` |
| 怎么找到候选集 | `vectorstore`（本模块） |

于是换索引只是换一个配置项，而不是重写检索逻辑。

## 内置实现

- `FlatStore`：全量暴力比对，**召回率 100%**，作为基线。当前语料（数百切片）
  规模下它就是最优解。
- `IVFStore`：倒排文件索引（Inverted File Index，即 Milvus 的 IVF_FLAT）。
  先用 k-means 把向量空间划成 `nlist` 个桶，查询时只扫最近 `nprobe` 个桶。
  召回率略降，但当语料涨到万级以上时能把线性扫描降为近似 sub-linear。

两者对上层输出完全同构，可以直接用 `recall_vs_flat()` 量化"换速度丢了多少召回"，
避免凭感觉选型。

## 接入外部向量库

```python
from backend.rag import vectorstore

class MilvusStore(vectorstore.VectorStore):
    ...                      # 实现 add / scores / search / clear / stats

vectorstore.register_store("milvus", MilvusStore)
```

随后在「系统与服务配置 → rag.vector_store」填 `milvus` 即可切换。
"""

from __future__ import annotations

import random
from collections.abc import Callable, Iterable, Sequence

from . import embedder

# IVF 默认参数。`nprobe < nlist` 才有剪枝效果；`nprobe = nlist` 退化为 Flat。
IVF_NLIST = 8
IVF_NPROBE = 4
IVF_ITERS = 12


class VectorStore:
    """向量库接口：只负责"给出候选与分值"，不参与混合融合策略。"""

    name = "abstract"

    def add(self, ids: Sequence[int], vectors: Iterable[list[float]]) -> None:
        raise NotImplementedError

    def remove(self, ids: Sequence[int]) -> None:
        raise NotImplementedError

    def clear(self) -> None:
        raise NotImplementedError

    def scores(self, query: list[float]) -> list[float]:
        """对全部向量打分，返回与 add 顺序对齐的分值数组。

        近似索引会对未落在候选桶内的向量返回 0.0，这是它的取舍，不是 bug。
        """
        raise NotImplementedError

    def search(self, query: list[float], top_k: int = 10) -> list[tuple[int, float]]:
        raise NotImplementedError

    def stats(self) -> dict:
        return {"store": self.name, "size": 0}

    # ---------------------------------------------------------------- 便捷方法
    def add_many(self, pairs: Iterable[tuple[int, list[float]]]) -> None:
        ids, vecs = [], []
        for i, v in pairs:
            ids.append(i)
            vecs.append(v)
        if ids:
            self.add(ids, vecs)

    def top(self, query: list[float], top_k: int = 10) -> list[tuple[int, float]]:
        scored = [(i, s) for i, s in enumerate(self.scores(query)) if s > 0.0]
        scored.sort(key=lambda x: (-x[1], x[0]))
        return scored[: max(1, top_k)]


class FlatStore(VectorStore):
    """全量暴力比对。小规模语料的默认选择：实现最短、召回无损。"""

    name = "flat"

    def __init__(self) -> None:
        self._ids: list[int] = []
        self._vecs: list[list[float]] = []

    def add(self, ids, vectors) -> None:
        for i, v in zip(ids, vectors):
            self._ids.append(i)
            self._vecs.append(v)

    def remove(self, ids) -> None:
        keep = set(map(int, ids))
        pairs = [(i, v) for i, v in zip(self._ids, self._vecs) if i not in keep]
        self._ids = [p[0] for p in pairs]
        self._vecs = [p[1] for p in pairs]

    def clear(self) -> None:
        self._ids.clear()
        self._vecs.clear()

    def scores(self, query) -> list[float]:
        return [embedder.cosine(query, v) for v in self._vecs]

    def search(self, query, top_k=10) -> list[tuple[int, float]]:
        return [(int(i), s) for i, s in self.top(query, top_k)]

    def stats(self) -> dict:
        return {"store": self.name, "size": len(self._ids), "approximate": False}


class IVFStore(VectorStore):
    """倒排文件索引（对应 Milvus 的 IVF_FLAT）。

    训练：k-means 把向量聚成 `nlist` 个簇；检索：只比对最近 `nprobe` 个簇，
    未被探测到的簇直接给 0 分，以此换取更小的计算量。

    k-means 用固定随机种子做确定初始化，保证同一批数据多次建库结果一致
    （演示与评测要求可复现）。
    """

    name = "ivf"

    def __init__(
        self, nlist: int = IVF_NLIST, nprobe: int = IVF_NPROBE, seed: int = 20240924
    ):
        self.nlist = max(1, int(nlist))
        self.nprobe = max(1, min(int(nprobe), self.nlist))
        self.seed = int(seed)
        self._items: list[tuple[int, list[float]]] = []
        self._centroids: list[list[float]] = []
        self._buckets: list[list[int]] = []

    # ------------------------------------------------------------ 训练
    def _kmeans(self, vecs: list[list[float]]) -> list[list[float]]:
        if len(vecs) <= self.nlist:
            # 样本比簇还少时，每个样本自己就是一簇，等价于 Flat
            return [list(v) for v in vecs]
        rng = random.Random(self.seed)
        picks = rng.sample(range(len(vecs)), self.nlist)
        centroids = [list(vecs[p]) for p in picks]
        assign = [0] * len(vecs)
        for _ in range(IVF_ITERS):
            moved = False
            for i, v in enumerate(vecs):
                best, bd = 0, None
                for c, cen in enumerate(centroids):
                    d = 1.0 - embedder.cosine(v, cen)  # 已归一化，余弦距离
                    if bd is None or d < bd:
                        best, bd = c, d
                if assign[i] != best:
                    assign[i] = best
                    moved = True
            if not moved:
                break
            dim = len(centroids[0])
            for c in range(self.nlist):
                members = [vecs[i] for i, a in enumerate(assign) if a == c]
                if not members:
                    continue  # 空簇保留旧质心，避免出现除零
                centroids[c] = [
                    sum(m[d] for m in members) / len(members) for d in range(dim)
                ]
                _unit(centroids[c])
        return centroids

    def _rebuild(self) -> None:
        vecs = [v for _, v in self._items]
        if not vecs:
            self._centroids, self._buckets = [], []
            return
        self._centroids = self._kmeans(vecs)
        self._buckets = [[] for _ in self._centroids]
        for idx, (_, v) in enumerate(self._items):
            best, bd = 0, None
            for c, cen in enumerate(self._centroids):
                d = 1.0 - embedder.cosine(v, cen)
                if bd is None or d < bd:
                    best, bd = c, d
            self._buckets[best].append(idx)

    # ------------------------------------------------------------ 接口
    def add(self, ids, vectors) -> None:
        self._items.extend((int(i), list(v)) for i, v in zip(ids, vectors))
        self._rebuild()

    def remove(self, ids) -> None:
        keep = set(map(int, ids))
        self._items = [(i, v) for i, v in self._items if i not in keep]
        self._rebuild()

    def clear(self) -> None:
        self._items.clear()
        self._centroids, self._buckets = [], []

    def scores(self, query) -> list[float]:
        if not self._items:
            return []
        if len(self._items) <= self.nlist:
            return [embedder.cosine(query, v) for _, v in self._items]
        out = [0.0] * len(self._items)
        probe = min(self.nprobe, len(self._centroids))
        order = sorted(
            range(len(self._centroids)),
            key=lambda c: -embedder.cosine(query, self._centroids[c]),
        )[:probe]
        for c in order:
            for idx in self._buckets[c]:
                out[idx] = embedder.cosine(query, self._items[idx][1])
        return out

    def search(self, query, top_k=10) -> list[tuple[int, float]]:
        scored = [
            (int(self._items[i][0]), s)
            for i, s in enumerate(self.scores(query))
            if s > 0.0
        ]
        scored.sort(key=lambda x: (-x[1], x[0]))
        return scored[: max(1, top_k)]

    def stats(self) -> dict:
        sizes = [len(b) for b in self._buckets]
        return {
            "store": self.name,
            "size": len(self._items),
            "approximate": True,
            "nlist": self.nlist,
            "nprobe": self.nprobe,
            "clusters": len(self._buckets),
            "max_bucket": max(sizes) if sizes else 0,
            "avg_bucket": round(sum(sizes) / len(sizes), 2) if sizes else 0,
        }


def _unit(v: list[float]) -> None:
    n = sum(x * x for x in v) ** 0.5
    if n > 1e-12:
        for i in range(len(v)):
            v[i] /= n


# ---------------------------------------------------------------- 注册表

_STORES: dict[str, Callable[..., VectorStore]] = {
    "flat": FlatStore,
    "ivf": IVFStore,
}


def register_store(name: str, cls: Callable[..., VectorStore]) -> None:
    """注册外部向量库适配器（例如 Milvus / FAISS 的 HTTP 封装）。

    适配器只需实现 `add / remove / clear / scores / stats`，
    `top()` 与融合逻辑由基类提供，不必重复实现。
    """
    _STORES[str(name)] = cls


def stores() -> list[str]:
    return sorted(_STORES)


def create(name: str = "flat", **kwargs) -> VectorStore:
    """按名称创建实例；未知名称安全回落为 flat，避免配置写错就起不来。"""
    cls = _STORES.get(str(name or "flat").lower())
    if cls is None:
        cls = FlatStore
    try:
        return cls(**kwargs)
    except TypeError:
        return FlatStore()


def build(name: str, pairs: Iterable[tuple[int, list[float]]], **kwargs) -> VectorStore:
    store = create(name, **kwargs)
    store.add_many(pairs)
    return store


def recall_vs_flat(
    name: str,
    pairs: Sequence[tuple[int, list[float]]],
    queries: Sequence[list[float]],
    top_k: int = 10,
) -> dict:
    """量化近似索引相对全量基线的召回率 —— 选型要用数字，不要凭感觉。"""
    exact = build("flat", pairs)
    approx = build(name, pairs)
    tot = hit = 0
    for q in queries:
        base = {i for i, _ in exact.top(q, top_k)}
        found = {i for i, _ in approx.top(q, top_k)}
        if base:
            tot += len(base)
            hit += len(base & found)
    return {
        "store": approx.name,
        "queries": len(queries),
        "top_k": top_k,
        "recall": round(hit / tot, 4) if tot else 1.0,
    }


if __name__ == "__main__":  # pragma: no cover —— 手工自检入口
    from . import embedder as emb

    texts = [
        "如何设置冷启动期的投放出价",
        "主图构图的三种版式有哪些",
        "详情页首屏要检查什么",
        "库存预警怎么分级",
        "A/B 实验样本量要求",
    ]
    vecs = [emb.local_embed(t) for t in texts]
    pairs = list(enumerate(vecs))
    q = vecs[0]
    print("flat top3:", [(i, round(s, 4)) for i, s in build("flat", pairs).top(q, 3)])
    print("ivf  top3:", [(i, round(s, 4)) for i, s in build("ivf", pairs).top(q, 3)])
    print("recall:", recall_vs_flat("ivf", pairs, vecs, top_k=3))
    print("stats:", build("ivf", pairs).stats())
