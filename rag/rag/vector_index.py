r"""补充模块 1 · 向量检索（本地 bge-small-zh-v1.5，ONNX，不需要 PyTorch）。

设计要点：
    1. 模型本地跑（fastembed + onnxruntime），不依赖任何 embedding API
    2. 向量缓存成 .npz，改了语料才重建（首次约 10s，之后毫秒级加载）
    3. 查询用 query_embed（BGE 中文模型对查询有专用前缀，别用 embed）
    4. 归一化后点积 = 余弦相似度

用法：
    from rag.vector_index import VectorIndex
    idx = VectorIndex(load_corpus(512), cache_path=RESULTS / "vec_512.npz")
    hits = idx.search("gather 怎么处理异常", top_k=3)   # [(score, chunk), ...]
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

DEFAULT_MODEL = "BAAI/bge-small-zh-v1.5"


def _normalize(mat: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return mat / norms


class VectorIndex:
    """极简向量索引：全量向量存内存，查询时暴力点积（几百块完全够用）。"""

    def __init__(self, docs: list[dict], text_key: str = "text",
                 cache_path: Path | str | None = None,
                 model_name: str = DEFAULT_MODEL,
                 batch_size: int = 32) -> None:
        self.docs = docs
        self.text_key = text_key
        self.model_name = model_name
        self.cache_path = Path(cache_path) if cache_path else None
        self.batch_size = batch_size
        self._model = None                      # 懒加载，避免导入即下载
        self.build_seconds = 0.0
        self.vectors = self._load_or_build()

    # ------------------------------------------------------------ 模型
    @property
    def model(self):
        if self._model is None:
            from fastembed import TextEmbedding
            self._model = TextEmbedding(self.model_name)
        return self._model

    # ------------------------------------------------------------ 建索引
    def _load_or_build(self) -> np.ndarray:
        if self.cache_path and self.cache_path.exists():
            data = np.load(self.cache_path)
            vecs = data["vectors"]
            if vecs.shape[0] == len(self.docs):
                return vecs
            print(f"  [向量缓存失效] {self.cache_path.name} 块数 {vecs.shape[0]} != {len(self.docs)}，重建")

        t0 = time.perf_counter()
        texts = [d[self.text_key] for d in self.docs]
        batches = list(self.model.embed(texts, batch_size=self.batch_size))
        vecs = _normalize(np.vstack(batches).astype(np.float32))
        self.build_seconds = time.perf_counter() - t0

        if self.cache_path:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(self.cache_path, vectors=vecs)
        return vecs

    # ------------------------------------------------------------ 查询
    def search(self, query: str, top_k: int = 5, **_ignored) -> list[tuple[float, dict]]:
        q = np.asarray(list(self.model.query_embed([query]))[0], dtype=np.float32)
        q = q / (np.linalg.norm(q) or 1.0)
        scores = self.vectors @ q                       # 归一化后点积 = 余弦
        order = np.argsort(-scores)[:top_k]
        return [(float(scores[i]), self.docs[i]) for i in order]
