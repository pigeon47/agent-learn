r"""统一 span 采集：run / step / tool 三级，追加写 runs/trace.jsonl。

设计要点：
    1. run_id   一次请求一个 id，全链路靠它串起来
    2. parent_id 形成树：run -> step -> tool
    3. elapsed_ms 每级都记，才能定位"慢在哪一层"
    4. 异常不吞：记 status=error 后原样 raise

用法：
    from spanlog import new_run, span, load
    run_id = new_run("上海天气怎么样")
    with span("step", "think", run_id) as sp:
        message, usage = llm.chat(...)
        sp.add(usage=usage)
        with span("tool", "get_weather", run_id, sp.span_id, args={"city": "上海"}) as ts:
            ok, text = tools.call_tool("get_weather", {"city": "上海"})
            ts.add(ok=ok, result_chars=len(text))
"""
from __future__ import annotations

import json
import time 
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

RUNS = Path(__file__).resolve().parent / "runs"
TRACE_FILE = RUNS / "trace.jsonl"



def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")



def _sid() -> str:
    return f"s-{uuid.uuid4().hex[:8]}"



def _write(rec: dict) -> None:
    RUNS.mkdir(parents=True, exist_ok=True)
    with TRACE_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")



class Span:
    """给节点内部补充字段用：sp.add(usage=..., ok=...)。"""

    def __init__(self, rec: dict) -> None:
        self.rec = rec



    def add(self, **fields) -> None:
        self.rec.update(fields)



    @property
    def span_id(self) -> str:
        return self.rec["span_id"]



def new_run(question: str, **fields) -> str:
    """开一次 run，写一条 kind=run 的 span，返回 run_id。"""
    run_id = f"r-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
    rec = {"ts": _now(), "run_id": run_id, "span_id": _sid(), "parent_id": None,
           "kind": "run", "name": "agent.run", "question": question,
           "status": "ok", "elapsed_ms": 0.0}
    rec.update(fields)
    _write(rec)
    return run_id



@contextmanager
def span(kind: str, name: str, run_id: str, parent_id: str | None = None, **fields):
    """上下文管理器：自动记耗时和状态，退出时写一行 jsonl。"""
    rec = {"ts": _now(), "run_id": run_id, "span_id": _sid(),
           "parent_id": parent_id, "kind": kind, "name": name}
    rec.update(fields)
    holder = Span(rec)
    t0 = time.perf_counter()
    try:
        yield holder
    except Exception as exc:                                    # noqa: BLE001
        rec["status"] = "error"
        rec["error"] = f"{type(exc).__name__}: {exc}"[:300]
        raise
    else:
        rec.setdefault("status", "ok")
    finally:
        rec["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        _write(rec)



def load(run_id: str | None = None) -> list[dict]:
    """读回 span（给看板/重放用）。"""
    if not TRACE_FILE.exists():
        return []
    rows = [json.loads(line) for line in
            TRACE_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if run_id is None or r.get("run_id") == run_id]
