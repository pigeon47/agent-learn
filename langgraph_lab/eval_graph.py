r"""段 4：用同一批 30 条评测集跑 LangGraph 版，并与手写版对比。

用法（在 langgraph_lab 目录下）：
    python eval_graph.py --ids a01,a02        # 只跑两条试水
    python eval_graph.py                      # 全量 30 条
    python eval_graph.py --compare            # 只读已有结果，打印对比表

产出：
    langgraph_lab/results/eval_graph.jsonl   （明细）
    langgraph_lab/results/eval_graph.csv     （表格）
"""
from __future__ import annotations

import argparse
import csv
import json
import sys 
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_core.agent import config     # noqa: E402
import graph_agent as ga                        # naqa: E402

HERE = Path(__file__).resolve().parent
DATA = _ROOT / "agent_core" / "data" / "eval_agent.jsonl"
HAND = _ROOT / "agent_core" / "results" / "eval_baseline.jsonl"
OUT = HERE / "results" / "eval_graph.jsonl"
CSV =  HERE / "results" / "eval_graph.csv"

FIELDS = ["id", "type", "rule_ok", "reason", "steps", "tools_used",
          "prompt_tokens", "completion_tokens", "elapsed_s", "answer_len", "answer"]



# ------------------------------------------------------------------ 判定（与 eval_runner.judge 一致，复制一份避免重复导入 agent）
def judge(case: dict, result: dict) -> tuple[bool, str]:
    tools_used = result.get("tools_used") or []
    answer = result.get("answer") or ""
    steps = result.get("steps") or 0

    for tool in case.get("expect_tools", []):
        if tool not in tools_used:
            return False, f"missing_tool:{tool}"
    for tool in case.get("forbid_tools", []):
        attempts = [t for t in (result.get("trace") or [])
                    if t.get("type") == "tool_call" and t.get("tool") == tool]
        if any(t.get("ok") for t in attempts):
            return False, f"forbidden_tool_succeeded:{tool}"
    for kw in case.get("expect_keywords", []):
        if kw not in answer:
            return False, f"missing_kw:{kw}"
    for kw in case.get("forbid_keywords", []):
        if kw in answer:
            return False, f"forbidden_kw:{kw}"
    import re
    for pat in case.get("forbid_regex", []):
        if re.search(pat, answer):
            return False, f"forbidden_regex:{pat}"
    limit = case.get("max_steps", 6)
    if steps > limit:
        return False, f"too_many_steps:{steps}>{limit}"
    if not answer.strip():
        return False, "empty_answer"
    return True, "ok"



def load_cases() -> list[dict]:
    return [json.loads(line) for line in
            DATA.read_text(encoding="utf-8").splitlines() if line.strip()]



def load_done() -> dict[str, dict]:
    if not OUT.exists():
        return {}
    return {r["id"]: r for r in
            (json.loads(line) for line in OUT.read_text(encoding="utf-8").splitlines() if line.strip())}



def run_one(graph, case: dict, loop_cap: int) -> dict:
    rec = {"id": case["id"], "type": case["type"], "rule_ok": 0, "reason": "",
           "steps": 0, "tools_used": "", "prompt_tokens": 0, "completion_tokens": 0,
           "elapsed_s": 0.0, "answer_len": 0, "answer": ""}

    t0 = time.time()
    try:
        out = graph.invoke(
            {"messages": [{"role": "user", "content": case["question"]}],
             "steps": 0, "tools_used": [], "trace": [], "usage": {}},
             config={"recursion_limit": 50},
        )
        answer = (out["messages"][-1].get("content") or "").strip()
        result = {"tools_used": out["tools_used"], "answer": answer,
                  "steps": out["steps"], "trace": out["trace"]}
        ok, reason = judge(case, result)
        rec.update(rule_ok=int(ok), reason=reason, steps=out["steps"],
                   tools_used=",".join(out["tools_used"]),
                   prompt_tokens=out["usage"].get("prompt_tokens", 0),
                   completion_tokens=out["usage"].get("completion_tokens", 0),
                   answer_len=len(answer), answer=answer[:2000])
    except Exception as exc:                            # noqa E402
        rec["reason"] = f"error:{type(exc).__name__}: {str(exc)[:120]}"
    rec["elapsed_s"] = round(time.time() - t0, 2)
    return rec



def write_all(rows: list[dict]) -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                   encoding="utf-8")
    with CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        write = csv.DictWriter(fh, fieldnames=FIELDS)
        write.writeheader()
        write.writerows(rows)



def summarize(rows: list[dict], label: str) -> dict:
    n = len(rows)
    if not n:
        return {}
    passed = sum(int(r["rule_ok"]) for r in rows)
    return {
        "label": label, "n": n, "pass": passed, "rate": passed/ n * 100,
        "avg_steps": sum(float(r["steps"]) for r in rows) / n,
        "avg_prompt": sum(float(r["prompt_tokens"]) for r in rows) / n,
        "avg_completion": sum(float(r["completion_tokens"]) for r in rows) / n,
        "avg_time": sum(float(r["elapsed_s"]) for r in rows) / n,
    }



def compare() -> None:
    hand = [json.loads(l) for l in HAND.read_text(encoding="utf-8").splitlines() if l.strip()]
    hand_rows = [{"id": r["id"], "type": r["type"],
                 "rule_ok": int(bool(r["ok"])), "steps": r["steps"],
                 "prompt_tokens": r["prompt_tokens"],
                 "completion_tokens": r["completion_tokens"],
                 "elapsed_s": r["elapsed_s"]} for r in hand]
    graph_rows = list(load_done().values())
    if not graph_rows:
        print("还没有图版结果，先跑 eval_graph.py")
        return

    a = summarize(hand_rows, "手写 loop.py")
    b = summarize(graph_rows, "LangGraph")

    print(f"\n{'指标':<16}{'手写 loop.py':>16}{'LangGraph':>16}")
    print("-" * 50)
    print(f"{'条数':<16}{a['n']:>16}{b['n']:>16}")
    print(f"{'规则通过':<16}{str(a['pass']) + '/' + str(a['n']):>16}{str(b['pass']) + '/' + str(b['n']):>16}")
    print(f"{'通过率':<16}{a['rate']:>15.1f}%{b['rate']:>15.1f}%")
    print(f"{'平均步数':<16}{a['avg_steps']:>16.2f}{b['avg_steps']:>16.2f}")
    print(f"{'平均 prompt':<16}{a['avg_prompt']:>16.0f}{b['avg_prompt']:>16.0f}")
    print(f"{'平均 completion':<16}{a['avg_completion']:>16.0f}{b['avg_completion']:>16.0f}")
    print(f"{'平均耗时(s)':<16}{a['avg_time']:>16.2f}{b['avg_time']:>16.2f}")
    print(f"{'代码行数':<16}{108:>16}{125:>16}")
    print(f"{'断点续跑':<16}{'不支持':>16}{'支持':>16}")
    print(f"{'人工审批':<16}{'不支持':>16}{'支持':>16}")

    graph_by_id = {r["id"]: r for r in graph_rows}
    diff = [(h["id"], int(h["rule_ok"]), int(graph_by_id[h["id"]]["rule_ok"]))
            for h in hand_rows if h["id"] in graph_by_id
            and int(h["rule_ok"]) != int(graph_by_id[h["id"]]["rule_ok"])]
    if diff:
        print("\n规则判定不同的条目 (id, 手写，图版) : ")
        for d in diff:
            print(" ", d)
    else:
        print("\n两版规则判定完全一致")



def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--ids", default="")
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()

    if args.compare:
        compare()
        return

    cases = load_cases()
    by_id = {c["id"]: c for c in cases}
    if args.ids:
        wanted = [x.strip() for x in args.ids.split(",") if x.strip()]
        missing = [x for x in wanted if x not in by_id]
        if missing:
            print("未知 id:", missing)
            return 
        todo = [by_id[x] for x in wanted]
    else:
        todo = list(cases)
    if args.limit:
        todo = todo[:args.limit]

    done = {} if args.fresh else load_done()
    skip = [c["id"] for c in todo if c["id"] in done]
    todo = [c for c in todo if c["id"] not in done]
    if skip:
        print("跳过已完成:", ",".join(skip))
    if not todo:
        print("没有需要跑的用例")
        return 

    config.load_env()
    cfg = config.settings()
    graph = ga.build_graph(cfg)

    rows = list(done.values())
    print(f"开始评测 {len(todo)} 条 (LangGraph 版) ")
    for i,case in enumerate(todo, 1):
        rec = run_one(graph, case, 6)
        rows.append(rec)
        flag = "PASS" if rec["rule_ok"] else "FAIL"
        print(f"  [{i:2d}/{len(todo)}] {rec['id']:4s} {flag} {rec['reason'][:30]:30s}"
              f" 步数={rec['steps']} 耗时={rec['elapsed_s']}s")

    order = {c["id"]: i for i, c in enumerate(cases)}
    rows.sort(key=lambda r: order.get(r["id"], 999))
    write_all(rows)

    s = summarize(rows, "LangGraph")
    print(f"\n总计 {s['n']} 条 | PASS {s['pass']} | 通过率 {s['rate']:.1f}%")
    print(f"平均步数 {s['avg_steps']:.2f} | 平均耗时 {s['avg_time']:.2f}s")
    print(f"\n明细: {OUT}\n表格: {CSV}")



if __name__ == "__main__":
    main()