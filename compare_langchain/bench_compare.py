r"""补充模块 2 · 手写 loop vs LangChain 对比基准。

用法：
    cd E:\agent-learn\compare_langchain
    E:\agent-learn\env\python.exe bench_compare.py            # 3 条题，约 8-10 次调用
    E:\agent-learn\env\python.exe bench_compare.py --n 5

对比维度：
    答案是否正确、工具序列、步数、token、耗时、实现代码行数
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "agent_core"))
sys.path.insert(0, str(_ROOT / "compare_langchain"))

from agent import config as w3_config      # noqa: E402
from agent import loop as w3_loop          # noqa: E402

import agent_lc                            # noqa: E402

QUESTIONS = [
    ("现在几点了？", "time"),
    ("128*64 等于多少", "calc"),
    ("现在几点？顺便算 128*64", "both"),
    ("我的笔记里 gather 怎么处理异常", "notes"),
    ("用 python 算 2 的 100 次方", "python"),
]


def count_lines(p: Path) -> int:
    return sum(1 for line in p.read_text(encoding="utf-8").splitlines()
               if line.strip() and not line.strip().startswith("#"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3, help="跑前 N 条")
    args = ap.parse_args()

    w3_config.load_env()
    cfg = w3_config.settings()
    rows = []

    for q, tag in QUESTIONS[:args.n]:
        print(f"\n=== [{tag}] {q}")

        t0 = time.perf_counter()
        r_hand = w3_loop.run_agent(cfg, q, max_steps=6)
        hand_s = time.perf_counter() - t0

        t0 = time.perf_counter()
        r_lc = agent_lc.run(cfg, q)
        lc_s = time.perf_counter() - t0

        print(f"  手写    : 步数={r_hand['steps']} 工具={r_hand['tools_used']} "
              f"token={r_hand['usage']['prompt_tokens']}+{r_hand['usage']['completion_tokens']} "
              f"{hand_s:.2f}s | {r_hand['answer'][:50]}")
        print(f"  LC      : 步数={r_lc['steps']} 工具={r_lc['tools_used']} "
              f"token={r_lc['usage']['prompt_tokens']}+{r_lc['usage']['completion_tokens']} "
              f"{lc_s:.2f}s | {r_lc['answer'][:50]}")

        rows.append({
            "tag": tag,
            "question": q,
            "hand_tools": ",".join(r_hand["tools_used"]),
            "lc_tools": ",".join(r_lc["tools_used"]),
            "hand_steps": r_hand["steps"],
            "lc_steps": r_lc["steps"],
            "hand_prompt": r_hand["usage"]["prompt_tokens"],
            "lc_prompt": r_lc["usage"]["prompt_tokens"],
            "hand_completion": r_hand["usage"]["completion_tokens"],
            "lc_completion": r_lc["usage"]["completion_tokens"],
            "hand_s": round(hand_s, 2),
            "lc_s": round(lc_s, 2),
            "hand_answer": r_hand["answer"][:120],
            "lc_answer": r_lc["answer"][:120],
        })

    # ------------------------------------------------------------ 汇总
    out = Path(__file__).resolve().parent / "results"
    out.mkdir(exist_ok=True)
    csv_path = out / "compare.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    n = len(rows)
    same_tools = sum(1 for r in rows if r["hand_tools"] == r["lc_tools"])
    print(f"\n=== 汇总（{n} 条）===")
    print(f"  工具序列一致      : {same_tools}/{n}")
    print(f"  平均 prompt token : 手写 {sum(r['hand_prompt'] for r in rows)/n:.0f} | "
          f"LC {sum(r['lc_prompt'] for r in rows)/n:.0f}")
    print(f"  平均耗时          : 手写 {sum(r['hand_s'] for r in rows)/n:.2f}s | "
          f"LC {sum(r['lc_s'] for r in rows)/n:.2f}s")

    hand_loc = count_lines(_ROOT / "agent_core/agent/loop.py") + \
        count_lines(_ROOT / "agent_core/agent/llm.py")
    lc_loc = count_lines(Path(__file__).parent / "agent_lc.py") + \
        count_lines(Path(__file__).parent / "tools.py")
    print(f"  实现代码行数      : 手写 loop+llm {hand_loc} 行 | LangChain 版 {lc_loc} 行")
    print(f"  明细: {csv_path}")


if __name__ == "__main__":
    main()
