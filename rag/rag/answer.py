r"""第4周 · RAG 问答：检索top-k → 拼接上下文 → 带引用回答; 资料不足则拒答。

用法：
    cd E:\agent-learn\rag
    E:\agent-learn\env\python.exe -m rag.answer "asyncio 的 gather 怎么用"
    E:\agent-learn\env\python.exe -m rag.answer          # 交互模式
"""
from __future__ import annotations

import sys
from pathlib import Path

# 让 E:\agent-learn 进入 sys.path，才能复用 week03 的包
_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_ROOT))

from agent_core.agent import config as llm_config   # noqa: E402
from agent_core.agent import llm                    # noqa: E402

from .chunking import load_corpus                           # noqa: E402
from .retriever import build_retriever                      # noqa: E402

REFUSAL = "资料中没有相关内容"

SYSTEM_PROMPT = """你是严谨的文档问答助手，只能依据用户提供的资料回答。

规则：
1. 只能使用资料里的信息，不得引入外部知识，也不要凭印象补充。
2. 每个要点的末尾必须标注来源，格式：[文件名 > 标题路径]。
3. 如果资料不足以回答问题，只输出这一句：资料中没有相关内容。
4. 不要编造资料里没有的数字、名称、链接或结论。
5. 用中文回答，简洁，不超过 200 字。
6. 多份资料表达同一件事时，只保留最准确的一处，不要重复陈述。

输出格式：
- 每个要点单独一行，以「- 」开头，一个要点只讲一件事。
- 直接用要点陈述，不要写"另外""此外""同时""需要注意的是"这类过渡词。
- 要点按重要性排序，最重要的放第一条。
"""



# ------------------------------------------------------------------ 检索与拼装
def retrieve(index, question: str, top_k: int = 3) -> list[tuple[float, dict]]:
    """检索 top-k 相关块。index 可以是 BM25 / 向量 / 混合任一种。"""
    return index.search(question, top_k=top_k)



def build_context(hits: list[tuple[float, dict]]) -> str:
    """把检索结果拼成带编号的资料块，交给模型。"""
    blocks = []
    for i,(_score, c) in enumerate(hits, 1):
        blocks.append(f"[{i}] ({c['doc']} > {c['heading']}) \n{c['text']}")
    return "\n\n".join(blocks)



# ------------------------------------------------------------------ 问答主流程
def answer(cfg: dict, index, question: str, top_k: int = 3) -> dict:
    """返回 {answer, refused, hits, usage, reason}。"""
    hits = retrieve(index, question, top_k)
    if not hits:
        return {"answer": REFUSAL, "refused": True, "hits": [],
                "usage": {}, "reason": "检索无命中"}

    analyze = getattr(index, "analyze_query", None)
    if analyze is not None:
        info = analyze(question)
        if not info["known"]:
            return {"answer": REFUSAL, "refused": True, "hits": hits,
                    "usage": {}, "reason": f"查询词全部不在知识库：{info['missing']}"}

    context = build_context(hits)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"资料：\n{context}\n\n问题：{question}"},
    ]
    message, usage = llm.chat(cfg, messages)
    text = (message.get("content") or "").strip()
    refused = REFUSAL in text or len(text) < 4 
    return {"answer": text, "refused": refused, "hits": hits,
            "usage": usage, "reason":"模型判断资料不足" if refused else ""}

def show(cfg: dict, index, question: str, top_k: int = 3) -> dict:
    """跑一次并打印成人能读的样子。"""
    r = answer(cfg, index, question, top_k)
    print(f"\n问题：{question}")
    print(f"回答：{r['answer']}")
    if r["refused"]:
        print(f" (拒答原因：{r['reason']})")
        return r
    print("\n资料来源：")
    for i, (score, c) in enumerate(r["hits"], 1):
        print(f" [{i}] {score:6.2f} {c['doc']} > {c['heading']}")
    u = r["usage"]
    print(f"\ntoken: {u.get('prompt_tokens', 0)} + {u.get('completion_tokens', 0)}")
    return r



# ------------------------------------------------------------------ CLI
def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="RAG 问答（可切换检索器）")
    ap.add_argument("question", nargs="*", help="问题；留空则进交互模式")
    ap.add_argument("--retriever", default="bm25", choices=["bm25", "vector", "hybrid"])
    ap.add_argument("--top-k", type=int, default=3)
    args = ap.parse_args()

    llm_config.load_env()
    cfg = llm_config.settings()
    docs = load_corpus(size=512)
    index = build_retriever(args.retriever, docs, chunk_size=512)
    print(f"知识库就绪：{index.describe()}  |  top_k={args.top_k}")

    question = " ".join(args.question).strip()
    if question:
        show(cfg, index, question, args.top_k)
        return

    print("交互模式, 输入 exit 退出。")
    while True:
        try:
            q = input("\n你> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if q.lower() in {"exit", "quit", "q"}:
            break
        if not q:
            continue
        show(cfg, index, q, args.top_k)


if __name__ == "__main__":
    main()
