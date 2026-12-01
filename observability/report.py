r"""成本看板：读 runs/trace.jsonl → 生成 markdown 报告。

用法（在 observability 目录下）：
    E:\agent-learn\env\python.exe report.py
    E:\agent-learn\env\python.exe report.py --top 10

输出：
    终端打印摘要
    runs/report.md（可直接贴进 README）
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRACE = HERE / "runs" / "trace.jsonl"
OUT = HERE / "runs" / "report.md"

# 单价：元 / 百万 token。按官方价目表改这一行
PRICE = {"prompt": 0.5, "completion": 2.0}



def load() -> list[dict]:
    if not TRACE.exists():
        return []
    return [json.loads(line) for line in
            TRACE.read_text(encoding="utf-8").splitlines() if line.strip()]



def build_runs(rows: list[dict]) -> list[dict]:
    """按 run_id 聚合，一次请求一条。"""
    by_run: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_run[r["run_id"]].append(r)

    runs = []
    for run_id, spans in by_run.items():
        run_span = next((s for s in spans if s["kind"] == "run"), {})
        llm = [s for s in spans if s["kind"] == "llm"]
        tool = [s for s in spans if s["kind"] == "tool"]
        steps = [s for s in spans if s["kind"] == "step"]

        prompt = sum((s.get("usage") or {}).get("prompt_tokens", 0) for s in llm)
        completion = sum((s.get("usage") or {}).get("completion_tokens", 0) for s in llm)
        cost = (prompt * PRICE["prompt"] + completion * PRICE["completion"]) / 1_000_000

        runs.append({
            "run_id": run_id,
            "question": (run_span.get("question") or "")[:40],
            "started": min(s["ts"] for s in spans),
            "steps": len(steps),
            "llm_ms": round(sum(s.get("elapsed_ms") or 0 for s in llm), 1),
            "tool_ms": round(sum(s.get("elapsed_ms") or 0 for s in tool), 1),
            "total_ms": round(sum(s.get("elapsed_ms") or 0 for s in steps), 1),
            "prompt": prompt,
            "completion": completion,
            "cost": round(cost, 6),
            "tools": [s["name"] for s in tool],
            "errors": [s["name"] for s in spans if s.get("status") == "error"],
        })
    runs.sort(key=lambda r: r["started"])
    return runs



def render(runs: list[dict], top: int = 5) -> str:
    n = len(runs)
    if not n:
        return " (还没有 trace 数据，先跑一次 agent) \n"

    ok = [r for r in runs if not r["errors"]]
    total_ms = sum(r["total_ms"] for r in runs)
    llm_ms = sum(r["llm_ms"] for r in runs)
    tool_ms = sum(r["tool_ms"] for r in runs)
    prompt = sum(r["prompt"] for r in runs)
    completion = sum(r["completion"] for r in runs)
    cost = sum(r["cost"] for r in runs)

    lines = ["# Agent 运行看板", "",
             f"- 统计时间：{runs[0]['started'][:19]} ~ {runs[-1]['started'][:19]}",
             "", "## 一、总览", "",
             "| 指标 | 数值 |", "|---|---|",
             f"| 请求数 | {n} |",
             f"| 成功率 | {len(ok)}/{n} = {len(ok) / n * 100:.1f}% |",
             f"| 总耗时 | {total_ms / 1000:.1f} s |",
             f"| 平均耗时 | {total_ms / n / 1000:.2f} s |",
             f"| 最慢一次 | {max(r['total_ms'] for r in runs) / 1000:.2f} s |",
             f"| 总 token | prompt {prompt} + completion {completion} |",
             f"| 预估成本 | ¥{cost:.4f} |",
             "", "## 二、耗时构成", "",
             "| 层 | ms | 占比 |", "|---|---|---|",
             f"| llm 调用 | {llm_ms:.0f} | {llm_ms / total_ms * 100:.1f}% |",
             f"| 工具调用 | {tool_ms:.0f} | {tool_ms / total_ms * 100:.1f}% |",
             f"| 其它（编排开销） | {total_ms - llm_ms - tool_ms:.0f} | "
             f"{(total_ms - llm_ms - tool_ms) / total_ms * 100:.1f}% |",
             "", "## 三、每次请求明细", "",
             "| 问题 | 步数 | 耗时(s) | llm(ms) | tool(ms) | token(p+c) | 成本 | 工具 |",
             "|---|---|---|---|---|---|---|---|"]


    for r in runs[-20:]:
        tools = ",".join(r["tools"]) or "-"
        lines.append(
            f"| {r['question']} | {r['steps']} | {r['total_ms'] / 1000:.2f} | "
            f"{r['llm_ms']:.0f} | {r['tool_ms']:.0f} | "
            f"{r['prompt']}+{r['completion']} | ¥{r['cost']:.5f} | {tools} |")


        lines += ["", f"## 四、最慢的 {top} 次", "", "| 问题 | 耗时(s) | 步数 |",
                  "|---|---|---|"]
        for r in sorted(runs, key=lambda x: -x["total_ms"])[:top]:
            lines.append(f"| {r['question']} | {r['total_ms'] / 1000:.2f} | {r['steps']} |")

        counter = Counter(t for r in runs for t in r["tools"])
        lines += ["", "## 五、工具调用排行", "", "| 工具 | 次数 |", "|---|---|"]
        for name, cnt in counter.most_common():
            lines.append(f"| {name} | {cnt} |")

        errors = [(r["question"], r["errors"]) for r in runs if r["errors"]]
        lines += ["", "## 六、失败记录", ""]
        if errors:
            lines += ["| 问题 | 出错环节 |", "|---|---|"]
            for q, e in errors:
                lines.append(f"| {q} | {','.join(e)} |")
        else:
            lines.append("无")

        return "\n".join(lines) + "\n"



def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--top", type=int, default=5)
    args = parser.parse_args()

    rows = load()
    runs = build_runs(rows)
    md = render(runs, top=args.top)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(md, encoding="utf-8")
    print(md)
    print(f"[已写入] {OUT}")


if __name__ == "__main__":
    main()
