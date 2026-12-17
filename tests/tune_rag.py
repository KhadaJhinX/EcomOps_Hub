#!/usr/bin/env python
"""检索参数离线调优（网格搜索）。

## 为什么要在 Top-1 上调，而不是按线上配置调

`rag.top_k` 线上默认 5，但在本评测集上 Top-5 的 Context Recall 已经饱和到 1.0，
任何一组参数都拿满分，指标失去区分度，网格搜索就退化成随机挑一个。
因此默认在 **Top-1**（最严苛的深度）上做搜索：只有真正把正确片段排到第 1 位的
参数组合才能拿高分。搜完之后再用线上深度复核，确认没有被过拟合到浅层。

## 用法

    python tests/tune_rag.py                  # 默认网格，在 Top-1 上搜索
    python tests/tune_rag.py --top-k 3        # 指定搜索深度
    python tests/tune_rag.py --write          # 把最优参数写回 app_settings.rag
    python tests/tune_rag.py --quick          # 只搜 alpha（最快）
"""

from __future__ import annotations

import argparse
import itertools
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from rag_eval import load_cases, run_eval

from backend import db
from backend.rag import store

#: 权重按"先召回、再排序、最后精确率"的优先级组合，
#: 避免单一指标把参数带偏（例如只盯 Recall 会把所有片段都判为相关）。
SCORE_WEIGHTS = {"context_recall": 0.4, "mrr": 0.3, "context_precision": 0.3}


def objective(summary: dict) -> float:
    return round(sum(summary.get(k, 0.0) * w for k, w in SCORE_WEIGHTS.items()), 4)


def grid(quick: bool) -> tuple[str, list[list]]:
    """返回 (参数名列表, 取值列表)。"""
    if quick:
        return ["hybrid_alpha"], [[round(0.05 * i, 2) for i in range(1, 20)]]
    return (
        ["hybrid_alpha", "bm25_k1", "bm25_b"],
        [
            [round(0.05 * i, 2) for i in range(1, 20)],  # 0.05 ~ 0.95
            [0.8, 1.2, 1.5, 1.8, 2.2],
            [0.3, 0.5, 0.75, 0.9],
        ],
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="检索参数网格搜索")
    ap.add_argument("--top-k", type=int, default=1)
    ap.add_argument(
        "--verify-k", type=int, default=0, help="复核深度（默认等于线上 rag.top_k）"
    )
    ap.add_argument("--write", action="store_true", help="把最优参数写回系统配置")
    ap.add_argument("--quick", action="store_true", help="只搜混合权重 alpha")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--top", type=int, default=10, help="打印前 N 名")
    args = ap.parse_args()

    db.init_db()
    store.ensure_kb_index()
    cases = load_cases()
    if args.limit:
        cases = cases[: args.limit]
    verify_k = args.verify_k or int(db.get_setting("rag").get("top_k", 5) or 5)
    print(
        f"  ▸ 评测集 {len(cases)} 条｜搜索深度 Top-{args.top_k}｜复核深度 Top-{verify_k}"
    )

    names, values = grid(args.quick)
    combos = list(itertools.product(*values))
    print(f"  ▸ 网格规模：{'×'.join(str(len(v)) for v in values)} = {len(combos)} 组\n")

    ranked = []
    for combo in combos:
        cfg = dict(zip(names, combo))
        summary = run_eval(cases, cfg=cfg, top_k=args.top_k)["summary"]
        ranked.append({"score": objective(summary), "cfg": cfg, "summary": summary})
    ranked.sort(key=lambda r: (-r["score"], -r["summary"]["mrr"]))

    print(f"  {'排名':<5}{'综合分':<9}{'Recall':<9}{'Precision':<11}{'MRR':<9}参数")
    print("  " + "-" * 68)
    for i, r in enumerate(ranked[: args.top], 1):
        s = r["summary"]
        cfg_s = "  ".join(f"{k}={v}" for k, v in r["cfg"].items())
        print(
            f"  {i:<6}{r['score']:<10}{s['context_recall']:<10}{s['context_precision']:<12}{s['mrr']:<10}{cfg_s}"
        )

    current = run_eval(cases, cfg=None, top_k=args.top_k)["summary"]
    cur_score = objective(current)
    cur_rank = sum(1 for r in ranked if r["score"] > cur_score) + 1
    print("\n  " + "-" * 68)
    print(
        f"  现网配置（alpha={current['cfg']['hybrid_alpha']}, "
        f"k1={current['cfg']['bm25_k1']}, b={current['cfg']['bm25_b']}）"
        f" 综合分 {cur_score}  → 第 {cur_rank}/{len(ranked)} 名"
    )

    best = ranked[0]
    if best["score"] <= cur_score + 1e-9:
        print("  结论：现网参数已处于网格最优（或并列最优），无需改动。")
    else:
        verify = run_eval(cases, cfg=best["cfg"], top_k=verify_k)["summary"]
        base = run_eval(cases, cfg=None, top_k=verify_k)["summary"]
        print(f"\n  在 Top-{verify_k} 复核：")
        print(
            f"    候选 → recall={verify['context_recall']} precision={verify['context_precision']} mrr={verify['mrr']}"
        )
        print(
            f"    现网 → recall={base['context_recall']} precision={base['context_precision']} mrr={base['mrr']}"
        )
        if (
            verify["context_recall"] + verify["mrr"]
            >= base["context_recall"] + base["mrr"]
        ):
            print("    复核通过：浅层更优且深层未退化。")
            if args.write:
                rag = dict(db.get_setting("rag"))
                rag.update(
                    {
                        k: v
                        for k, v in best["cfg"].items()
                        if isinstance(v, (int, float))
                    }
                )
                db.set_setting("rag", rag, actor="tune_rag")
                print(
                    f"    已写回 app_settings.rag：{json.dumps(best['cfg'], ensure_ascii=False)}"
                )
            else:
                print(
                    f"    如需生效请加 --write：{json.dumps(best['cfg'], ensure_ascii=False)}"
                )
        else:
            print("    复核未通过：浅层提升但深层退化，判定为过拟合，保持现网参数。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
