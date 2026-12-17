#!/usr/bin/env python
"""RAG 离线评估闭环（零第三方依赖）。

## 为什么需要它

光有混合检索，无法回答"改一个参数到底是变好了还是变坏了"。
本脚本用一份带标准答案的评测集，把检索质量变成可比较的数字，
从而支撑 `tests/tune_rag.py` 做参数网格搜索，而不是靠感觉调参。

## 指标口径（对齐 RAGAS）

| 指标 | 含义 | 是否需要大模型 |
| --- | --- | --- |
| Context Precision@K | 相关片段是否被排在前面（惩罚"相关但靠后"） | 否 |
| Context Recall@K | 标准答案的关键点有多少能被召回的原文覆盖 | 否 |
| Answer Supportability | 期望来源文档是否进入 Top-K | 否 |
| MRR@K / Hit@K | 首个相关片段的排名倒数 / 是否至少一个相关 | 否 |
| KG Hit | 知识图谱提纯层是否命中期望来源 | 否 |
| Faithfulness | 生成答案的每个主张能否在检索上下文中找到支撑 | 是 |
| Answer Relevancy | 生成答案是否切题 | 是 |
| Answer Correctness | 生成答案 vs 标准关键点的事实覆盖度 | 是 |

离线环境下前六项全量计算（确定性、可复现）；
后三项需要在线大模型产出被测答案，未配置时自动跳过并明确标注。

## 用法

    python tests/rag_eval.py                     # 全量评估，打印指标表 + Bad Case
    python tests/rag_eval.py --top-k 3           # 评估 Top-3
    python tests/rag_eval.py --answers           # 额外评估生成侧三项指标（需在线模型）
    python tests/rag_eval.py --graph             # 额外统计知识图谱提纯层命中
    python tests/rag_eval.py --report            # 同时输出 Markdown 报告到 docs/
    python tests/rag_eval.py --fail-under 0.8    # 低于阈值以非零码退出（CI 门禁）
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import db
from backend.rag import embedder, graph, retriever, store

QA_CSV = ROOT / "data" / "eval" / "qa.csv"
REPORT_MD = ROOT / "docs" / "RAG评估报告.md"

#: 归一化时需要剔除的字符：空格、Markdown 强调符、方括号、各类引号。
#: 剔除后 "冷启动（0-7 天）" 与 "冷启动（0-7天）"、"**不喜欢**" 与 "不喜欢"
#: 才能判定为同一语义片段 —— 否则比率先于实质不符而失真。
_STRIP = re.compile(r"[\s\*`\[\]\"““”‘’「」『』]+")


def norm(s: str) -> str:
    return _STRIP.sub("", s or "")


def parse_keys(raw: str) -> list[str]:
    return [k.strip() for k in (raw or "").split("|") if k.strip()]


def load_cases(path: Path = QA_CSV) -> list[dict]:
    with path.open(encoding="utf-8-sig") as f:
        return [
            {
                "id": r["id"],
                "category": r["category"],
                "question": r["question"],
                "ref_title": r["ref_title"],
                "keys": parse_keys(r["key_points"]),
            }
            for r in csv.DictReader(f)
            if (r.get("question") or "").strip()
        ]


# ---------------------------------------------------------------- 覆盖判定


def _hit(key: str, text: str, threshold: float = 0.72) -> bool:
    """关键点是否被原文覆盖。

    先做归一化子串判定（精确）；失败后退化为 3-gram 窗口覆盖率，
    容忍单位空格、小数点全半角、以及原文插入的补充说明。
    """
    nk, nt = norm(key), norm(text)
    if not nk or not nt:
        return False
    if nk in nt:
        return True
    if len(nk) < 3:
        return False
    grams = {nk[i : i + 3] for i in range(len(nk) - 2)}
    step = max(1, len(nk) // 4)
    for start in range(0, max(len(nt) - len(nk), 0) + 1, step):
        win = nt[start : start + len(nk)]
        covered = sum(1 for g in grams if g in win)
        if covered / len(grams) >= threshold:
            return True
    return False


def hits_in(text: str, keys: list[str]) -> set[int]:
    return {i for i, k in enumerate(keys) if _hit(k, text)}


# ---------------------------------------------------------------- 指标


def _context_precision(rels: list[bool]) -> float:
    """RAGAS 口径：对每个相关位置计算 precision@k 并按相关数归一。

    这样"相关片段排第 1"比"相关片段排第 5"得分更高，
    单独的平均准确率是做不到的——而排序位置恰恰是检索 tuned 的对象。
    """
    hits = [i for i, r in enumerate(rels) if r]
    if not hits:
        return 0.0
    total = 0.0
    for rank, i in enumerate(rels):
        if not i:
            continue
        total += sum(1 for j in rels[: rank + 1] if j) / (rank + 1)
    return total / len(hits)


def evaluate_case(
    case: dict, hits: list[dict], kg_triples: list[dict] | None = None
) -> dict:
    keys = case["keys"]
    texts = [h["text"] for h in hits]
    rels = []
    covered: set[int] = set()
    for t in texts:
        ih = hits_in(t, keys)
        covered |= ih
        rels.append(bool(ih))
    # 只要标题对得上，即使关键点被切分到相邻片段，也算给它一次机会
    src_ok = any(
        case["ref_title"] and norm(case["ref_title"]) in norm(h["title"]) for h in hits
    )
    mrr = 0.0
    for i, r in enumerate(rels):
        if r:
            mrr = 1.0 / (i + 1)
            break
    kg_ok = None
    if kg_triples is not None:
        kg_ok = any(
            norm(case["ref_title"]) in norm(t.get("source") or "") for t in kg_triples
        )
    return {
        "id": case["id"],
        "category": case["category"],
        "question": case["question"],
        "ref_title": case["ref_title"],
        "context_precision": round(_context_precision(rels), 4),
        "context_recall": round(len(covered) / len(keys), 4) if keys else 1.0,
        "source_recall": 1.0 if src_ok else 0.0,
        "mrr": round(mrr, 4),
        "hit": 1.0 if any(rels) else 0.0,
        "kg_hit": None if kg_ok is None else (1.0 if kg_ok else 0.0),
        "missed_keys": [keys[i] for i in sorted(set(range(len(keys))) - covered)],
        "top_titles": [f"{h['title']}({h['score']:.3f})" for h in hits[:3]],
    }


def _mean(rows: list[dict], field: str) -> float:
    vals = [r[field] for r in rows if r[field] is not None]
    return round(sum(vals) / len(vals), 4) if vals else 0.0


# ---------------------------------------------------------------- 答案侧（需在线模型）


def build_answer_messages(question: str, context: str) -> list[dict]:
    return [
        {
            "role": "system",
            "content": "你是电商运营专家。只能依据给定资料回答，不得引入外部知识；"
            "资料没有覆盖到的部分直接说明未提及。回答控制在 200 字以内。",
        },
        {"role": "user", "content": f"参考资料：\n{context}\n\n问题：{question}"},
    ]


def score_answer(answer: str, context: str, case: dict) -> dict:
    """答案侧三项指标的词法近似实现。

    - Faithfulness：把答案切成短句，逐句算其在上下文中的 3-gram 支撑率，
      取均值。数值型主张额外要求数字在上下文中出现，避免只蹭到文字没蹭到数值。
    - Answer Relevancy：问题关键词（去停用词）被答案覆盖的比例。
    - Answer Correctness：标准关键点被答案覆盖的比例（要不要落到实处）。
    """
    if not answer:
        return {
            "faithfulness": None,
            "answer_relevancy": None,
            "answer_correctness": None,
        }

    na, nc = norm(answer), norm(context)
    claims = [c for c in re.split(r"[。；\n!？]+", answer) if len(norm(c)) >= 6]
    faith = 0.0
    if claims:
        scores = []
        for c in claims:
            ncj = norm(c)
            grams = {ncj[i : i + 3] for i in range(max(len(ncj) - 2, 1))}
            scores.append(sum(1 for g in grams if g in nc) / len(grams))
        faith = sum(scores) / len(scores)
        # 数值一致性：答案里的数字若上下文完全没有，明显是编造
        nums = set(re.findall(r"\d+(?:\.\d+)?", answer))
        if nums:
            missing = [n for n in nums if n not in context]
            faith *= 1 - 0.5 * len(missing) / len(nums)

    q_terms = [t for t in embedder.tokenize(case["question"]) if len(t) >= 2][:20]
    relevancy = (
        sum(1 for t in q_terms if norm(t) in na) / len(q_terms) if q_terms else 0.0
    )

    covered = hits_in(answer, case["keys"])
    correctness = len(covered) / len(case["keys"]) if case["keys"] else 1.0

    return {
        "faithfulness": round(max(0.0, min(1.0, faith)), 4),
        "answer_relevancy": round(max(0.0, min(1.0, relevancy)), 4),
        "answer_correctness": round(max(0.0, min(1.0, correctness)), 4),
    }


# ---------------------------------------------------------------- 主评估流程


def run_eval(
    cases: list[dict] | None = None,
    cfg: dict | None = None,
    top_k: int = 5,
    with_graph: bool = False,
    with_answers: bool = False,
    verbose: bool = False,
) -> dict:
    cases = cases or load_cases()
    if with_graph:
        graph.ensure_graph()

    llm = None
    if with_answers:
        from backend.agent.llm import LLMClient

        llm = LLMClient()
        if not llm.online:
            if verbose:
                print(
                    "  ⚠ 未配置在线大模型，跳过答案侧 Faithfulness / Relevancy / Correctness"
                )
            llm = None

    rows: list[dict] = []
    t0 = time.time()
    for case in cases:
        hits = retriever.retrieve(case["question"], top_k=top_k, cfg=cfg)
        kg_triples = None
        if with_graph:
            try:
                triples, _ = graph.query_triples(case["question"], hops=2, limit=8)
                kg_triples = triples
            except Exception:  # noqa: BLE001 —— 图谱缺失不应中断检索侧评估
                kg_triples = []
        row = evaluate_case(case, hits, kg_triples)
        if llm:
            try:
                ctx_text = "\n\n".join(h["text"] for h in hits)
                answer = llm.chat(
                    build_answer_messages(case["question"], ctx_text), json_mode=False
                )
                row["answer"] = answer
                row.update(score_answer(answer, ctx_text, case))
            except Exception as e:  # noqa: BLE001
                row["answer_error"] = str(e)[:120]
        rows.append(row)

    summary = {
        "cases": len(rows),
        "top_k": top_k,
        "elapsed_sec": round(time.time() - t0, 2),
        "context_precision": _mean(rows, "context_precision"),
        "context_recall": _mean(rows, "context_recall"),
        "source_recall": _mean(rows, "source_recall"),
        "mrr": _mean(rows, "mrr"),
        "hit_rate": _mean(rows, "hit"),
        "cfg": retriever.cfg_of(cfg),
    }
    if with_graph:
        summary["kg_hit"] = _mean(rows, "kg_hit")
    if llm:
        summary["faithfulness"] = _mean(rows, "faithfulness")
        summary["answer_relevancy"] = _mean(rows, "answer_relevancy")
        summary["answer_correctness"] = _mean(rows, "answer_correctness")
    return {"summary": summary, "rows": rows}


# ---------------------------------------------------------------- 报告


def print_report(result: dict, bad_limit: int = 12) -> None:
    s = result["summary"]
    rows = result["rows"]
    print("\n" + "=" * 74)
    print(
        f"  RAG 离线评估结果 · {s['cases']} 条评测集 · Top-{s['top_k']} · 耗时 {s['elapsed_sec']}s"
    )
    print("=" * 74)
    print(
        f"  检索参数：alpha={s['cfg'].get('hybrid_alpha')}  "
        f"bm25_k1={s['cfg'].get('bm25_k1')}  bm25_b={s['cfg'].get('bm25_b')}  "
        f"dual_boost={s['cfg'].get('dual_boost')}"
    )
    print("-" * 74)
    print(
        f"  Context Precision@{s['top_k']}   {s['context_precision']:.4f}   相关片段是否排在前面"
    )
    print(
        f"  Context Recall@{s['top_k']}      {s['context_recall']:.4f}   关键点被召回原文覆盖的比例"
    )
    print(
        f"  Source Recall@{s['top_k']}       {s['source_recall']:.4f}   期望来源文档是否进入 Top-K"
    )
    print(f"  MRR@{s['top_k']}                 {s['mrr']:.4f}   首个相关片段的排名倒数")
    print(
        f"  Hit@{s['top_k']}                 {s['hit_rate']:.4f}   Top-K 中至少一个相关"
    )
    if "kg_hit" in s:
        print(
            f"  KG Hit                  {s['kg_hit']:.4f}   图谱提纯层是否命中期望来源"
        )
    for k in ("faithfulness", "answer_relevancy", "answer_correctness"):
        if k in s:
            print(f"  {k:<22} {s[k]:.4f}   （词法近似，需在线模型产出被测答案）")
    print("-" * 74)

    by_cat: dict[str, list[dict]] = {}
    for r in rows:
        by_cat.setdefault(r["category"], []).append(r)
    print("\n  分类维度召回率：")
    for cat, items in sorted(
        by_cat.items(), key=lambda x: _mean(x[1], "context_recall")
    ):
        print(
            f"    {cat:<10} n={len(items):<3} recall={_mean(items, 'context_recall'):.4f}  "
            f"precision={_mean(items, 'context_precision'):.4f}  "
            f"src={_mean(items, 'source_recall'):.4f}"
        )

    bad = sorted(rows, key=lambda r: (r["context_recall"], -r["mrr"]))[:bad_limit]
    print(f"\n  Bad Case 清单（按上下文召回升序，最多 {len(bad)} 条）：")
    for r in bad:
        if r["context_recall"] >= 0.999:
            continue
        print(f"    [{r['id']}] {r['question']}")
        print(f"        召回 {r['context_recall']:.2%}｜期望来源《{r['ref_title']}》")
        print(f"        实际 Top3：{' / '.join(r['top_titles']) or '(无命中)'}")
        if r["missed_keys"]:
            print(f"        未召回关键点：{'；'.join(r['missed_keys'][:4])}")
    print("=" * 74)


def write_report(result: dict, path: Path = REPORT_MD, bad_limit: int = 20) -> Path:
    s = result["summary"]
    rows = result["rows"]
    lines = [
        "# RAG 离线评估报告",
        "",
        f"- 评测集：`data/eval/qa.csv`（{s['cases']} 条，标准答案取自 `data/kb/*.md` 原文）",
        f"- 检索深度：Top-{s['top_k']}｜生成脚本：`python tests/rag_eval.py`",
        f"- 检索参数：`alpha={s['cfg'].get('hybrid_alpha')}`, "
        f"`bm25_k1={s['cfg'].get('bm25_k1')}`, `bm25_b={s['cfg'].get('bm25_b')}`, "
        f"`dual_boost={s['cfg'].get('dual_boost')}`",
        "",
        "## 一、总体指标",
        "",
        "| 指标 | 得分 | 说明 |",
        "| --- | --- | --- |",
        f"| Context Precision@{s['top_k']} | {s['context_precision']:.4f} | 相关片段是否被排在前面 |",
        f"| Context Recall@{s['top_k']} | {s['context_recall']:.4f} | 关键点被召回原文覆盖的比例 |",
        f"| Source Recall@{s['top_k']} | {s['source_recall']:.4f} | 期望来源文档是否进入 Top-K |",
        f"| MRR@{s['top_k']} | {s['mrr']:.4f} | 首个相关片段的排名倒数 |",
        f"| Hit@{s['top_k']} | {s['hit_rate']:.4f} | Top-K 中至少一个相关 |",
    ]
    if "kg_hit" in s:
        lines.append(f"| KG Hit | {s['kg_hit']:.4f} | 知识图谱提纯层是否命中期望来源 |")
    for k in ("faithfulness", "answer_relevancy", "answer_correctness"):
        if k in s:
            lines.append(f"| {k} | {s[k]:.4f} | 答案侧指标（词法近似，需在线模型） |")
    lines += [
        "",
        "## 二、分类维度",
        "",
        "| 分类 | 样本数 | Context Recall | Context Precision | Source Recall |",
        "| --- | --- | --- | --- | --- |",
    ]
    by_cat: dict[str, list[dict]] = {}
    for r in rows:
        by_cat.setdefault(r["category"], []).append(r)
    for cat, items in sorted(
        by_cat.items(), key=lambda x: _mean(x[1], "context_recall")
    ):
        lines.append(
            f"| {cat} | {len(items)} | {_mean(items, 'context_recall'):.4f} | "
            f"{_mean(items, 'context_precision'):.4f} | {_mean(items, 'source_recall'):.4f} |"
        )
    lines += ["", "## 三、Bad Case 清单", ""]
    bad = [
        r
        for r in sorted(rows, key=lambda r: (r["context_recall"], -r["mrr"]))
        if r["context_recall"] < 0.999
    ]
    if not bad:
        lines.append("全部评测用例的关键点均被完整召回。")
    for r in bad[:bad_limit]:
        lines += [
            f"- **[{r['id']}] {r['question']}**（召回 {r['context_recall']:.2%}）",
            f"  - 期望来源：《{r['ref_title']}》",
            f"  - 实际 Top3：{' / '.join(r['top_titles']) or '(无命中)'}",
        ]
        if r["missed_keys"]:
            lines.append("  - 未召回关键点：" + "；".join(r["missed_keys"][:6]))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main() -> int:
    ap = argparse.ArgumentParser(description="RAG 离线评估")
    ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument("--graph", action="store_true", help="一并统计知识图谱提纯层命中")
    ap.add_argument(
        "--answers", action="store_true", help="一并评估答案侧指标（需在线大模型）"
    )
    ap.add_argument("--report", action="store_true", help="输出 Markdown 报告")
    ap.add_argument("--json", dest="json_out", default="")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条（调试用）")
    ap.add_argument(
        "--fail-under",
        type=float,
        default=0.0,
        help="Context Recall 低于该值时以非零码退出（用于 CI 门禁）",
    )
    ap.add_argument("--alpha", type=float, default=None, help="覆盖混合检索 alpha")
    args = ap.parse_args()

    print("  ▸ 初始化知识库索引…")
    db.init_db()
    store.ensure_kb_index()
    stats = store.kb_stats()
    print(f"     知识库：{stats['documents']} 篇 / {stats['chunks']} 片段")

    cases = load_cases()
    if args.limit:
        cases = cases[: args.limit]
    print(f"     评测集：{len(cases)} 条（data/eval/qa.csv）")

    cfg = {"hybrid_alpha": args.alpha} if args.alpha is not None else None
    result = run_eval(
        cases,
        cfg=cfg,
        top_k=args.top_k,
        with_graph=args.graph,
        with_answers=args.answers,
        verbose=True,
    )
    print_report(result)

    if args.report:
        p = write_report(result)
        print(f"\n  报告已写入：{p}")
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(result["summary"], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"  指标 JSON 已写入：{args.json_out}")

    if args.fail_under and result["summary"]["context_recall"] < args.fail_under:
        print(
            f"\n  ✗ Context Recall {result['summary']['context_recall']:.4f} 低于门禁 {args.fail_under}"
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
