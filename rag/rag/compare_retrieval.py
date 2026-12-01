r"""补充模块 1 · 检索方式对比：BM25 / 向量 / 混合（RRF）。

用法：
    cd E:\agent-learn\rag
    E:\agent-learn\env\python.exe -m rag.compare_retrieval

纯检索评测，不调用 LLM，零成本。
对比指标：Recall@1 / Recall@3 / Recall@5、MRR、平均查询耗时。
"""
from __future__ import annotations

import csv
import time
from pathlib import Path

from .chunking import load_corpus
from .evaluate import load_questions, rank_of_expected
from .index import BM25
from .vector_index import VectorIndex

PROJECT = Path(__file__).resolve().parent.parent
RESULTS = PROJECT / "results"
CHUNK_SIZE = 512
TOPK = 5


# ---------------------------------------------------------------- 三种检索器
class BM25Retriever:
    name = "BM25"

    def __init__(self, docs: list[dict]) -> None:
        self.index = BM25(docs)
        self.docs = docs

    def search(self, query: str, top_k: int = TOPK):
        return self.index.search(query, top_k=top_k, drop_stopwords=True)


class VectorRetriever:
    name = "向量(bge-small-zh)"

    def __init__(self, docs: list[dict]) -> None:
        self.index = VectorIndex(docs, cache_path=RESULTS / f"vec_{CHUNK_SIZE}.npz")
        self.docs = docs

    def search(self, query: str, top_k: int = TOPK):
        return self.index.search(query, top_k=top_k)


class HybridRetriever:
    """RRF（Reciprocal Rank Fusion）：两路排名的倒数相加，无需调权重。"""
    name = "混合(RRF)"

    def __init__(self, docs: list[dict], k: int = 60) -> None:
        self.bm25 = BM25Retriever(docs)
        self.vec = VectorRetriever(docs)
        self.k = k
        self.docs = docs

    def search(self, query: str, top_k: int = TOPK):
        scores: dict[int, float] = {}
        for retr in (self.bm25, self.vec):
            for rank, (_s, chunk) in enumerate(retr.search(query, top_k=top_k * 2), 1):
                key = id(chunk)
                scores[key] = scores.get(key, 0.0) + 1.0 / (self.k + rank)
        chunk_by_id = {id(c): c for c in self.docs}
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])[:top_k]
        return [(score, chunk_by_id[key]) for key, score in ranked]


# ---------------------------------------------------------------- 评测
def evaluate(retriever, questions: list[dict]) -> dict:
    ranks: list[int] = []
    times: list[float] = []
    detail = []

    for q in questions:
        if q["expect_doc"] == "NONE":
            continue
        t0 = time.perf_counter()
        hits = retriever.search(q["question"], top_k=TOPK)
        times.append((time.perf_counter() - t0) * 1000)

        rank = rank_of_expected(hits, q["expect_doc"])
        ranks.append(rank)
        detail.append({"id": q["id"], "question": q["question"],
                       "expect": q["expect_doc"], "rank": rank,
                       "top1_doc": hits[0][1]["doc"] if hits else ""})

    n = len(ranks)
    hit = lambda k: sum(1 for r in ranks if 0 < r <= k) / n      # noqa: E731
    mrr = sum(1.0 / r for r in ranks if r > 0) / n
    return {
        "name": retriever.name,
        "n": n,
        "recall@1": round(hit(1), 4),
        "recall@3": round(hit(3), 4),
        "recall@5": round(hit(5), 4),
        "mrr": round(mrr, 4),
        "avg_ms": round(sum(times) / len(times), 2),
        "detail": detail,
    }


def main() -> None:
    import argparse
    import json

    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", default="", help="问题文件，默认 data/eval_questions.jsonl")
    ap.add_argument("--tag", default="", help="输出文件名后缀，如 paraphrase")
    args = ap.parse_args()

    docs = load_corpus(size=CHUNK_SIZE)
    if args.questions:
        qp = Path(args.questions)
        if not qp.is_absolute():
            qp = PROJECT / args.questions
        questions = [json.loads(line) for line in
                     qp.read_text(encoding="utf-8").splitlines() if line.strip()]
    else:
        questions = load_questions()
    print(f"语料 {len(docs)} 块（size={CHUNK_SIZE}）| 评测问题 {len(questions)} 条"
          f"（其中 {sum(1 for q in questions if q['expect_doc'] != 'NONE')} 条有期望文档）\n")

    results = []
    for cls in (BM25Retriever, VectorRetriever, HybridRetriever):
        t0 = time.perf_counter()
        retriever = cls(docs)
        build = time.perf_counter() - t0
        res = evaluate(retriever, questions)
        res["build_s"] = round(build, 2)
        results.append(res)
        print(f"  {res['name']:18s} R@1={res['recall@1']:.2f} R@3={res['recall@3']:.2f} "
              f"R@5={res['recall@5']:.2f} MRR={res['mrr']:.3f} "
              f"查询 {res['avg_ms']:.1f}ms 建索引 {res['build_s']}s")

    # ------------------------------------------------------------ 汇总表
    suffix = f"_{args.tag}" if args.tag else ""
    out = RESULTS / f"retrieval_compare{suffix}.csv"
    out.parent.mkdir(exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["retriever", "n", "recall@1", "recall@3", "recall@5", "mrr", "avg_ms", "build_s"])
        for r in results:
            w.writerow([r["name"], r["n"], r["recall@1"], r["recall@3"], r["recall@5"],
                        r["mrr"], r["avg_ms"], r["build_s"]])
    print(f"\n汇总: {out}")

    # ------------------------------------------------------------ 逐题差异
    print("\n=== 逐题对比（只列有分歧的题）===")
    by_id = {r["name"]: {d["id"]: d["rank"] for d in r["detail"]} for r in results}
    for q in questions:
        if q["expect_doc"] == "NONE":
            continue
        ranks = {name: by_id[name].get(q["id"], 0) for name in by_id}
        if len(set(ranks.values())) > 1:
            print(f"  {q['id']:4s} {q['question'][:24]:26s} " +
                  "  ".join(f"{k}={v}" for k, v in ranks.items()))


if __name__ == "__main__":
    main()
