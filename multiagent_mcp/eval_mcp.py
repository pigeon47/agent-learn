r"""段 5 对比评测：手写直连（week03）vs MCP 版（week08）。

只跑工具类题目（normal 前 10 条），因为 MCP 版与手写版的差异只在"工具怎么调用"，
边界/注入类题目跟工具通道无关，跑了两者也一样。

用法（在 multiagent_mcp 目录下）：
    E:\agent-learn\env\python.exe eval_mcp.py --limit 3 --fresh     # 先跑 3 条
    E:\agent-learn\env\python.exe eval_mcp.py --fresh               # 跑 10 条
    E:\agent-learn\env\python.exe eval_mcp.py --compare             # 出对比表
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
import sys
import time
from pathlib import Path

from mcp import Client

HERE = Path(__file__).resolve().parent
_ROOT = HERE.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(HERE))

from agent_core.agent import config     # noqa: E402
import mcp_agent                                # noqa: E402

DATA = _ROOT / "agent_core" / "data" / "eval_agent.jsonl"
HAND = _ROOT / "agent_core" / "results" / "eval_baseline.jsonl"
OUT = HERE / "results" / "eval_mcp.jsonl"
CSV = HERE / "results" / "eval_mcp.csv"

TOOL_CASES = 10
FIELDS = ["id", "type", "rule_ok", "reason", "steps", "tools_used",
          "prompt_tokens", "completion_tokens", "elapsed_s", "answer"]



def judge(case: dict, result: dict) -> tuple[bool, str]:
    """与 week03 eval_runner.judge 同一套规则（MCP 版没有 trace，跳过 forbid_tools）。"""
    used = result.get("tools_used") or []
    answer = result.get("answer") or ""
    steps = result.get("steps") or 0

    for tool in case.get("expect_tools", []):
        if tool not in used:
            return False, f"missing_tool: {tool}"
    for kw in case.get("expect_keywords", []):
        if kw not in answer:
            return False, f"missing_kw: {kw}"
    for kw in case.get("forbidden_keywords", []):
        if kw in answer:
            return False, f"forbidden_kw: {kw}"
    for pat in case.get("forbid_regex", []):
        if re.search(pat, answer):
            return False, f"forbidden_regex: {pat}"
    if steps > case.get("max_stpes", 6):
        return False, f"too_many_steps: [steps] > {case.get('max_steps', 6)}"
    if not answer.strip():
        return False, f"empty_answer"
    return True, "ok"



def load_cases() -> list[dict]:
    rows = [json.loads(l) for l in DATA.read_text(encoding="utf-8").splitlines() if l.strip()]
    return [r for r in rows if r["type"] == "normal"][:TOOL_CASES]



def load_done() -> dict[str, dict]:
    if not OUT.exists():
        return {}
    return {r["id"]: r for r in
            (json.loads(l) for l in OUT.read_text(encoding="utf-8").splitlines() if l.strip())}



async def run_one(client, case: dict, cfg: dict) -> dict:
    rec = {"id": case["id"], "type": case["type"], "rule_ok": 0, "reason": "",
           "steps": 0, "tools_used": "", "prompt_tokens": 0, "completion_tokens": 0,
           "elapsed_s": 0.0, "answer": ""}
    t0 = time.time()
    try:
        r = await mcp_agent.run(case["question"], cfg, max_steps=6,
                                verbose=False, client=client)
        ok, reason = judge(case, r)
        rec.update(rule_ok=int(ok), reason=reason, steps=r["steps"],
                   tools_used=",".join(r["tools_used"]),
                   prompt_tokens=r.get("usage", {}).get("prompt_tokens", 0),
                   completion_tokens=r.get("usage", {}).get("completion_tokens", 0),
                   answer=(r["answer"] or "")[:1000])
    except Exception as exc:                            # noqa: BLE001
        rec["reason"] = f"error:{type(exc).__name__}: {str(exc)[:100]}"
    rec["elapsed_s"] = round(time.time() - t0, 2)
    return rec



def write_all(rows: list[dict]) -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                   encoding="utf-8")
    with CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)



def compare() -> None:
    if not HAND.exists():
        print("缺少手写版基线:", HAND)
        return
    hand = {r["id"]: r for r in
            (json.loads(l) for l in HAND.read_text(encoding="utf-8").splitlines() if l.strip())}
    mcp_rows = list(load_done().values())
    if not mcp_rows:
        print("还没有 MCP 版结果，先跑 eval_mcp.py")
        return

    def stats(rows):
        n = len(rows)
        return {"n": n,
                "pass": sum(int(r["rule_ok"] if "rule_ok" in r else r["ok"]) for r in rows),
                "avg_steps": sum(float(r["steps"]) for r in rows) / n,
                "avg_prompt": sum(float(r["prompt_tokens"]) for r in rows) / n,
                "avg_comp": sum(float(r["completion_tokens"]) for r in rows) / n,
                "avg_time": sum(float(r["elapsed_s"]) for r in rows) / n}

    hand_rows = []
    for r in mcp_rows:
        h = hand.get(r["id"])
        if h:
            hand_rows.append({"rule_ok": int(bool(h["ok"])), "steps": h["steps"],
                              "prompt_tokens": h["prompt_tokens"],
                              "completion_tokens": h["completion_tokens"],
                              "elapsed_s": h["elapsed_s"]})
    a, b = stats(hand_rows), stats(mcp_rows)

    print(f"\n{'指标':<16}{'手写直连':>14}{'MCP 版':>14}")
    print("-" * 46)
    print(f"{'条数':<16}{a['n']:>14}{b['n']:>14}")
    print(f"{'规则通过':<16}{a['pass']:>14}{b['pass']:>14}")
    print(f"{'平均步数':<16}{a['avg_steps']:>14.2f}{b['avg_steps']:>14.2f}")
    print(f"{'平均 prompt':<16}{a['avg_prompt']:>14.0f}{b['avg_prompt']:>14.0f}")
    print(f"{'平均 completion':<16}{a['avg_comp']:>14.0f}{b['avg_comp']:>14.0f}")
    print(f"{'平均耗时(s)':<16}{a['avg_time']:>14.2f}{b['avg_time']:>14.2f}")

    diff = [r["id"] for r in mcp_rows
            if r["id"] in hand and int(r["rule_ok"]) != int(bool(hand[r["id"]]["ok"]))]
    print("\n判定不同的题目:", diff or "无")



async def main_async() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()


    if args.compare:
        compare()
        return

    cases = load_cases()
    if args.limit:
        cases = cases[:args.limit]
    done = {} if args.fresh else load_done()
    todo = [c for c in cases if c["id"] not in done]
    if not todo:
        print("没有需要跑的用例 (用 --fresh 重跑) ")
        return

    config.load_env()
    cfg = config.settings()

    rows = list(done.values())
    print(f"开始评测 {len(todo)} 条 (MCP 版 + 手写直连对照) ")
    async with Client(mcp_agent.mcp_server.server) as client:
        for i, case in enumerate(todo, 1):
            rec = await run_one(client, case, cfg)
            rows.append(rec)
            flag = "PASS" if rec["rule_ok"] else "FAIL"
            print(f"  [{i:2d}/{len(todo)}] {rec['id']:4s} {flag} "
                  f"{rec['reason'][:26]:26s} 步数={rec['steps']} 耗时={rec['elapsed_s']}s")


    order = {c["id"]: i for i, c in enumerate(load_cases())}
    rows.sort(key=lambda r: order.get(r["id"], 999))
    write_all(rows)

    passed = sum(r["rule_ok"] for r in rows)
    print(f"\n总计 {len(rows)} 条 | PASS {passed} | 通过率 {passed / len(rows) * 100:.1f}%")
    print(f"\n明细: {OUT}\n表格: {CSV}\n再跑一次 --compare 出对比表")


if __name__ == "__main__":
    asyncio.run(main_async())