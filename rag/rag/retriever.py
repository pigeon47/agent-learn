r"""补充模块 1 · 可切换的检索器：BM25 / 向量 / 混合（RRF）。

统一接口（answer.py 只依赖这三个方法）：
    retriever.search(query, top_k)   -> list[(score, chunk)]
    retriever.describe()             -> str   人读的名字
    retriever.analyze_query(query)   -> dict | None   仅 BM25 有（用于"查询词不在库"判断）

用法：
    from rag.retriever import build_retriever
    r = build_retriever("hybrid", load_corpus(512))
"""
from __future__ import annotations

from pathlib import Path

from .index import BM25
from .vector_index import VectorIndex

RESULTS = Path(__file__).resolve().parent.parent / "results"
DEFAULT_CHUNK_SIZE = 512


class BM25Retriever:
    kind = "bm25"

    def __init__(self, docs: list[dict], **_kw) -> None:
        self.docs = docs
        self.index = BM25(docs)

    def search(self, query: str, top_k: int = 3, **_ignored):
        return self.index.search(query, top_k=top_k, drop_stopwords=True)

    def analyze_query(self, query: str) -> dict:
        return self.index.analyze_query(query)

    def describe(self) -> str:
        return f"BM25（{self.index.N} 块）"


class VectorRetriever:
    kind = "vector"

    def __init__(self, docs: list[dict], chunk_size: int = DEFAULT_CHUNK_SIZE, **_kw) -> None:
        self.docs = docs
        self.index = VectorIndex(docs, cache_path=RESULTS / f"vec_{chunk_size}.npz")

    def search(self, query: str, top_k: int = 3, **_ignored):
        return self.index.search(query, top_k=top_k)

    def describe(self) -> str:
        return f"向量 bge-small-zh（{len(self.docs)} 块）"


class HybridRetriever:
    """RRF 融合：两路排名的 1/(k+rank) 相加，不需要调权重。"""
    kind = "hybrid"

    def __init__(self, docs: list[dict], chunk_size: int = DEFAULT_CHUNK_SIZE, k: int = 60,
                 **_kw) -> None:
        self.docs = docs
        self.bm25 = BM25Retriever(docs)
        self.vec = VectorRetriever(docs, chunk_size=chunk_size)
        self.k = k
        self._by_id = {id(c): c for c in docs}

    def search(self, query: str, top_k: int = 3, **_ignored):
        scores: dict[int, float] = {}
        for retr in (self.bm25, self.vec):
            for rank, (_s, chunk) in enumerate(retr.search(query, top_k=top_k * 2), 1):
                key = id(chunk)
                scores[key] = scores.get(key, 0.0) + 1.0 / (self.k + rank)
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])[:top_k]
        return [(score, self._by_id[key]) for key, score in ranked]

    def analyze_query(self, query: str) -> dict:
        return self.bm25.analyze_query(query)

    def describe(self) -> str:
        return f"混合 RRF（BM25 + 向量，{len(self.docs)} 块）"


_RETRIEVERS = {
    "bm25": BM25Retriever,
    "vector": VectorRetriever,
    "hybrid": HybridRetriever,
}


def build_retriever(kind: str, docs: list[dict], **kw):
    key = (kind or "bm25").strip().lower()
    if key not in _RETRIEVERS:
        raise ValueError(f"未知检索器 {kind!r}，可选：{', '.join(_RETRIEVERS)}")
    return _RETRIEVERS[key](docs, **kw)
