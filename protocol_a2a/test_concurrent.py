r"""A2A 并发测试：同时向同一个 A2A agent 发多个任务，验证「多任务并行」。

先启动 A2A 服务：
    cd E:\agent-learn\protocol_a2a
    E:\agent-learn\env\python.exe -m uvicorn server:app --port 8100

再跑本脚本：
    E:\agent-learn\env\python.exe test_concurrent.py
    E:\agent-learn\env\python.exe test_concurrent.py --n 4

判定：
    1. 每个任务都返回 completed + 非空 artifact
    2. task_id / contextId 各自独立（不是同一个任务被复用）
    3. 并发总耗时明显小于串行（说明真的并行，而不是排队）
"""
from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from client import A2AClient      # noqa: E402

QUESTIONS = [
    "现在几点了？",
    "128*64 等于多少",
    "我的笔记里 gather 怎么处理异常",
    "用 python 算 2 的 100 次方",
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8100")
    ap.add_argument("--n", type=int, default=3, help="并发几条（最多 4）")
    args = ap.parse_args()

    c = A2AClient(args.base)
    print(f"发现 agent: {c.card['name']} v{c.card['version']}  RPC={c.rpc_url}")
    print(f"技能: {[s['id'] for s in c.card.get('skills') or []]}\n")

    jobs = QUESTIONS[: max(1, min(args.n, len(QUESTIONS)))]

    # ---------- 串行基线 ----------
    print("=== ① 串行（第 1 条，作为基线）===")
    t0 = time.perf_counter()
    first = c.send(jobs[0])
    first = c.wait(first["id"]) if first["status"]["state"] not in {"completed", "failed"} else first
    serial_one = time.perf_counter() - t0
    print(f"  {jobs[0]} → {first['status']['state']}  {serial_one:.2f}s")

    # ---------- 并发 ----------
    print(f"\n=== ② 并发 {len(jobs)} 条 ===")
    results: list[dict] = []

    def run(q: str) -> dict:
        t = time.perf_counter()
        task = c.send(q)
        if (task.get("status") or {}).get("state") not in {"completed", "failed", "canceled"}:
            task = c.wait(task["id"], timeout=180)
        return {"q": q, "task": task, "sec": time.perf_counter() - t}

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        results = list(pool.map(run, jobs))
    parallel_total = time.perf_counter() - t0

    for r in results:
        task = r["task"]
        state = (task.get("status") or {}).get("state")
        texts = []
        for art in task.get("artifacts") or []:
            for p in art.get("parts") or []:
                if p.get("kind") == "text":
                    texts.append(p["text"])
        answer = "".join(texts)[:50].replace("\n", " ")
        print(f"  {r['q'][:18]:20s} state={state:10s} {r['sec']:.2f}s task={task['id'][:8]} | {answer}")

    # ---------- 判定 ----------
    print("\n=== ③ 判定 ===")
    ids = [r["task"]["id"] for r in results]
    ctxs = [r["task"].get("contextId") for r in results]
    states = [(r["task"].get("status") or {}).get("state") for r in results]
    answers_ok = all(any(p.get("kind") == "text" and (p.get("text") or "").strip()
                         for art in (r["task"].get("artifacts") or [])
                         for p in (art.get("parts") or [])) for r in results)

    checks = [
        ("每个任务都 completed", all(s == "completed" for s in states), str(states)),
        ("每个任务都有 artifact 文本", answers_ok, ""),
        ("task_id 各不相同", len(set(ids)) == len(ids), f"{len(set(ids))}/{len(ids)}"),
        ("contextId 各不相同", len(set(ctxs)) == len(ctxs), f"{len(set(ctxs))}/{len(ctxs)}"),
        ("并发快于串行",
         parallel_total < sum(r["sec"] for r in results) * 0.85,
         f"并发墙钟 {parallel_total:.2f}s vs 各任务耗时之和 {sum(r['sec'] for r in results):.2f}s"),
    ]
    ok_all = True
    for name, ok, detail in checks:
        ok_all &= ok
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}  {detail}")

    print(f"\n=== 结果：{'全部通过' if ok_all else '有失败项'} ===")
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
