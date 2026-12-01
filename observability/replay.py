r"""工程化调试：用 trace 定位问题，并支持"同题重跑 + 差异对比"。

用法（在 observability 目录下）：
    python replay.py --list 10                    # 最近 10 次 run 摘要
    python replay.py --run <run_id>               # 某次 run 的完整时间线
    python replay.py --run <id> --slowest         # 该 run 最慢的环节
    python replay.py --failed                     # 所有失败 run + 出错环节
    python replay.py --rerun <id>                 # 同题重跑并对比差异（会调模型）
"""
from __future__ import annotations
import argparse
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
_ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "agent_core"))

import spanlog as tracer      # noqa: E402



def build_runs(rows: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    by_run: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_run[r["run_id"]].append(r)
    for rid, spans in by_run.items():
        run_span = next((s for s in spans if s["kind"] == "run"), {})
        out[rid] = {"question": run_span.get("question") or "",
                    "spans": spans,
                    "started": min(s["ts"] for s in spans)}
    return out



def cmd_list(runs: dict[str, dict], n: int) -> None:
    ordered = sorted(runs.items(), key=lambda kv: kv[1]["started"], reverse=True)[:n]
    print(f"最近 {len(ordered)} 次 run: \n")
    print(f" {'run_id':28s} {'开始时间':20s} {'步数':>4s} {'耗时(s)':>8s} {'错误':>4s} 问题")
    for rid, info in ordered:
        steps = [s for s in info["spans"] if s["kind"] == "step"]
        total = sum(s.get("elapsed_ms") or 0 for s in steps) / 1000
        errs = [s for s in info["spans"] if s.get("status") == "error"]
        print(f" {rid:28s} {info['started'][:19]:20s} {len(steps):>4d}"
              f"{total:>8.2f} {len(errs):>4d} {info['question'][:40]}")



def _tree(spans: list[dict], parent: str | None = None, depth: int = 0) -> None:
    """按 parent_id 递归打印时间线。"""
    for s in sorted([x for x in spans if x.get("parent_id") == parent],
                    key=lambda x: x["ts"]):
        pad = " " * depth
        ms = s.get("elapsed_ms")
        extra = ""
        if s["kind"] == "tool":
            extra = f" args={s.get('args')} ok={s.get('ok')} chars={s.get('result_chars')}"
        elif s["kind"] == "llm":
            u = s.get("usage") or {}
            if u:
                extra = f" tokens={u.get('prompt_tokens')}+{u.get('completion_tokens')}"
        elif s["kind"] == "step":
            extra = f" step={s.get('step')}"
        if s.get("status") == "error":
            extra += f" ERROR={s.get('error')}"
        print(f" {pad}{s['kind']:5s} {s['name']:14s} {str(ms):>8} ms{extra}")
        _tree(spans, s["span_id"], depth + 1)



def cmd_run(runs: dict[str, dict], run_id: str, slowest: bool) -> None:
    info = runs.get(run_id)
    if not info:
        print(f"找不到 run_id: {run_id} (用 --list 查最近的 id) ")
        return
    print(f"问题: {info['question']}\n开始: {info['started'][:19]}\n")
    print("时间线:")
    _tree(info["spans"], None)

    steps = [s for s in info["spans"] if s["kind"] == "step"]
    llm = [s for s in info["spans"] if s["kind"] == "llm"]
    tool = [s for s in info["spans"] if s["kind"] == "tool"]
    total = sum(s.get("elapsed_ms") or 0 for s in steps)
    print(f"\n合计: {total:.0f} ms | llm {sum(s.get('elapsed_ms') or 0 for s in llm):.0f} ms"
          f" | tool {sum(s.get('elapsed_ms') or 0 for s in tool):.0f} ms"
          f" | 步数 {len(steps)}")

    if slowest:
        top = sorted(info["spans"], key=lambda s: -(s.get("elapsed_ms") or 0))[:3]
        print("\n最慢的 3 个环节:")
        for s in top:
            print(f" {s['kind']:5s} {s['name']:14s} {s.get('elapsed_ms')} ms")



def cmd_failed(runs: dict[str, dict]) -> None:
    bad = {rid: info for rid, info in runs.items()
           if any(s.get("status") == "error" for s in info["spans"])}
    if not bad:
        print("没有失败的 run")
        return 
    print(f"共 {len(bad)} 次 run 有错误: \n")
    for rid, info in sorted(bad.items(), key=lambda kv: kv[1]["started"]):
        print(f"=== {rid} | {info['question'][:40]}")
        for s in info["spans"]:
            if s.get("status") == "error":
                print(f"    {s['kind']}/{s['name']}: {s.get('error')}")
        print()



def cmd_rerun(runs: dict[str, dict], run_id: str) -> None:
    info = runs.get(run_id)
    if not info:
        print(f"找不到 run_id: {run_id}")
        return 

    from agent_core.agent import config, loop      # 延迟导入：只有重跑才需要

    config.load_env()
    cfg = config.settings()
    question = info["question"]
    print(f"重跑: {question}\n")

    old = info["spans"]
    old_steps = [s for s in old if s["kind"] == "step"]
    old_tools = [s["name"] for s in old if s["kind"] == "tool"]
    old_llm = [s for s in old if s["kind"] == "llm"]
    old_tokens = (sum((s.get("usage") or {}).get("prompt_tokens", 0) for s in old_llm),
                  sum((s.get("usage") or {}).get("completion_tokens", 0) for s in old_llm))
    old_ms = sum(s.get("elapsed_ms") or 0 for s in old_steps)

    result = loop.run_agent(cfg, question, max_steps=6)
    new = tracer.load(result["run_id"])
    new_steps = [s for s in new if s["kind"] == "step"]
    new_tools = [s["name"] for s in new if s["kind"] == "tool"]
    new_llm = [s for s in new if s["kind"] == "llm"]
    new_tokens = (sum((s.get("usage") or {}).get("prompt_tokens", 0) for s in new_llm),
                  sum((s.get("usage") or {}).get("completion_tokens", 0) for s in new_llm))
    new_ms = sum(s.get("elapsed_ms") or 0 for s in new_steps)

    print(f"{'指标':<14}{'原 run':>16}{'重跑':>16}")
    print("-" * 46)
    print(f"{'步数':<14}{len(old_steps):>16}{len(new_steps):>16}")
    print(f"{'工具序列':<14}{str(old_tools):>16}{str(new_tools):>16}")
    print(f"{'prompt token':<14}{old_tokens[0]:>16}{new_tokens[0]:>16}")
    print(f"{'completion':<14}{old_tokens[1]:>16}{new_tokens[1]:>16}")
    print(f"{'耗时(ms)':<14}{old_ms:>16.0f}{new_ms:>16.0f}")
    print(f"\n本次答案: {result['answer'][:100]}")



def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", type=int, default=0, metavar="N")
    parser.add_argument("--run", default="")
    parser.add_argument("--slowest", action="store_true")
    parser.add_argument("--failed", action="store_true")
    parser.add_argument("--rerun", default="")
    args = parser.parse_args()

    rows = tracer.load()
    if not rows:
        print("还没有 trace 数据，先跑一次 agent")
        return 
    runs = build_runs(rows)

    if args.list:
        cmd_list(runs, args.list)
    elif args.run:
        cmd_run(runs, args.run, args.slowest)
    elif args.failed:
        cmd_failed(runs)
    elif args.rerun:
        cmd_rerun(runs, args.rerun)
    else:
        cmd_list(runs, 5)



if __name__ == "__main__":
    main()