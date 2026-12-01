r"""第 10 周 · 段 3：把 week09 的 trace 聚合成 HTTP 接口。

不 import week09 的 trace.py（那个模块名与标准库 `trace` 撞名，容易被 shadow），
直接读它写出的 runs/trace.jsonl；路径可用环境变量 TRACE_FILE 覆盖。

接口：
    GET /metrics              总览 + 耗时构成 + 工具排行
    GET /runs?limit=10        最近 N 次 run 摘要
    GET /runs/{run_id}        该次请求的 span 树（时间线）

挂载方式（app.py）：
    from metrics import router as metrics_router
    app.include_router(metrics_router)
"""
from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path

from fastapi import APIRouter, HTTPException

_ROOT = Path(__file__).resolve().parents[1]

TRACE_FILE= Path(os.environ.get(
    "TRACE_FILE", _ROOT / "observability" / "runs" / "trace.jsonl"))

router = APIRouter(tags=["metrics"])

# 单价：元 / 百万 token (与 week09 report.py 保持一致)
PRICE = {"prompt": 0.5, "completion": 2.0}



def _load(run_id: str | None = None) -> list[dict]:
    if not TRACE_FILE.exists():
        return []
    rows = [json.loads(line) for line in
            TRACE_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]
    if run_id:
        return [r for r in rows if r.get("run_id") == run_id]
    return rows



def _build_runs(rows: list[dict]) -> list[dict]:
    """按 run_id 聚合，一次请求一条（与 week09 report.build_runs 同口径）。"""
    by_run: dict[str, list[dict]] = {}
    for r in rows:
        by_run.setdefault(r["run_id"], []).append(r)


    runs = []
    for run_id, spans in by_run.items():
        run_span = next((s for s in spans if s["kind"] == "run"), {})
        llm = [s for s in spans if s["kind"] == "llm"]
        tool = [s for s in spans if s["kind"] == "tool"]
        steps = [s for s in spans if s["kind"] == "step"]

        prompt = sum((s.get("usage") or {}).get("prompt_tokens", 0) for s in llm)
        completion = sum((s.get("usage") or {}).get("completion_tokens", 0) for s in llm)

        runs.append({
            "run_id": run_id,
            "question": run_span.get("question") or "",
            "started": min(s["ts"] for s in spans),
            "steps": len(steps),
            "llm_ms": round(sum(s.get("elapsed_ms") or 0 for s in llm), 1),
            "tool_ms": round(sum(s.get("elapsed_ms") or 0 for s in tool), 1),
            "total_ms": round(sum(s.get("elapsed_ms") or 0 for s in steps), 1),
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "cost": round((prompt * PRICE["prompt"] + completion * PRICE["completion"]) / 1e6, 6),
            "tools": [s["name"] for s in tool],
            "errors": [s["name"] for s in spans if s.get("status") == "error"],
        })
    runs.sort(key=lambda r: r["started"])
    return runs



@router.get("/metrics")
def metrics() -> dict:
    rows = _load()
    if not rows:
        return {"requests": 0, "message": "还没有 trace 数据", "trace_file": str(TRACE_FILE)}

    runs = _build_runs(rows)
    n = len(runs)
    ok = [r for r in runs if not r["errors"]]
    total_ms = sum(r["total_ms"] for r in runs)
    llm_ms = sum(r["llm_ms"] for r in runs)
    tool_ms = sum(r["tool_ms"] for r in runs)
    prompt = sum(r["prompt_tokens"] for r in runs)
    completion = sum(r["completion_tokens"] for r in runs)
    overhead = total_ms - llm_ms - tool_ms



    def pct(x: float) -> float:
        return round(x / total_ms * 100, 1) if total_ms else 0.0



    return {
        "requests": n,
        "success": len(ok),
        "success_rate": round(len(ok) / n, 4),
        "latency_ms": {
            "total": round(total_ms, 1),
            "avg": round(total_ms / n, 1),
            "max": round(max(r["total_ms"] for r in runs), 1),
        },
        "tokens": {"prompt": prompt, "completion": completion},
        "cost_yuan": round(sum(r["cost"] for r in runs), 6),
        "breakdown_ms": {
            "llm": round(llm_ms, 1), "llm_pct": pct(llm_ms),
            "tool": round(tool_ms, 1), "tool_pct": pct(tool_ms),
            "overhead": round(overhead, 1), "overhead_pct": pct(overhead),
        },
        "tools": dict(Counter(t for r in runs for t in r["tools"]).most_common()),
        "slowest": [
            {"question": r["question"][:40], "total_ms": r["total_ms"]}
            for r in sorted(runs, key=lambda x: -x["total_ms"])[:5]
        ],
    }



@router.get("/runs")
def list_runs(limit: int = 10) -> dict:
    runs = _build_runs(_load())
    runs = runs[-limit:][::-1]          #最近的在前
    return {"count": len(runs), "runs":[
        {"run_id": r["run_id"], "question": r["question"][:40],
         "steps": r["steps"], "total_ms": r["total_ms"],
         "errors": r["errors"], "started": r["started"]}
         for r in runs
    ]}



@router.get("/runs/{run_id}")
def run_detail(run_id: str) -> dict:
    rows = _load(run_id)
    if not rows:
        raise HTTPException(status_code=404, detail=f"run_id 不存在: {run_id}")

    run_span = next((s for s in rows if s["kind"] == "run"), {})
    children: dict[str | None, list[dict]] = {}
    for s in rows:
        children.setdefault(s.get("parent_id"), []).append(s)



    def tree(parent: str | None) -> list[dict]:
        out = []
        for s in sorted(children.get(parent, []), key=lambda x: x["ts"]):
            item = {"kind": s["kind"], "name": s["name"],
                    "elapsed_ms": s.get("elapsed_ms"),
                    "status": s.get("status")}
            if s["kind"] == "tool":
                item.update(args=s.get("args"), ok=s.get("ok"),
                            result_chars=s.get("result_chars"))
            if s["kind"] == "llm":
                item["usage"] = s.get("usage")
            if s.get("status") == "error":
                item["error"] = s.get("error")
            kids = tree(s["span_id"])
            if kids:
                item["children"] = kids
            out.append(item)

        return out



    return {"run_id": run_id,
            "question": run_span.get("question"),
            "started": min(s["ts"] for s in rows),
            "spans": len(rows),
            "timeline": tree(None)}