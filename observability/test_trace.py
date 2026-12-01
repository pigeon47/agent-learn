import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spanlog as trace

if trace.TRACE_FILE.exists():
    trace.TRACE_FILE.unlink()
    print("已清空旧的 runs/trace.jsonl")

run_id = trace.new_run("上海天气怎么样")
with trace.span("step", "think", run_id) as sp:
    time.sleep(0.02)
    sp.add(usage={"prompt_tokens": 100, "completion_tokens": 20})
    with trace.span("tool", "get_weather", run_id, sp.span_id, args={"city": "上海"}) as ts:
        time.sleep(0.01)
        ts.add(ok=True, result_chars=120)

rows = trace.load(run_id)
print("写入", len(rows), "条:", [(r["kind"], r["name"], r["elapsed_ms"], r["status"]) for r in rows])
step1 = [r for r in rows if r["name"] == "think"][0]
tool1 = [r for r in rows if r["kind"] == "tool"][0]
print("父子关系正确:", tool1["parent_id"] == step1["span_id"])
print("usage 记录:", step1.get("usage"))

try:
    with trace.span("tool", "python_exec", run_id):
        raise RuntimeError("模拟工具失败")
except RuntimeError as exc:
    print("异常已抛出:", exc)
err = [r for r in trace.load(run_id) if r["name"] == "python_exec"][0]
print("错误已记录:", err["status"], "|", err["error"])
