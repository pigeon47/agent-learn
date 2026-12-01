"""直接验收 delegate_tasks：并行派 2 个子任务给 A2A 下级 agent。"""
import sys
import time

sys.path.insert(0, r"E:\agent-learn\agent_core")

from agent import config, runtime_ctx          # noqa: E402
from agent.tools.a2a import delegate_tasks     # noqa: E402

# 直接调工具时没有运行上下文，手动补一个（真实运行时由 loop 设置）
config.load_env()
runtime_ctx.current_cfg.set(config.settings())

t0 = time.perf_counter()
out = delegate_tasks(["现在几点了", "128*64 等于多少"])
wall = time.perf_counter() - t0

print(f"  墙钟: {wall:.2f}s")
print(f"  agent: {out['agent']} | 子任务数: {out['count']}")
for r in out["results"]:
    print(f"    - [{r['state']}] {r['seconds']}s  {r['task'][:14]} -> {r['answer'][:44]}")

sum_sec = sum(r["seconds"] for r in out["results"])
checks = [
    ("两个都正常结束", all(r["state"] in {"completed", "answered"} for r in out["results"])),
    ("答案非空", all(r["answer"].strip() for r in out["results"])),
    ("并行快于串行", wall < sum_sec * 0.85),
    ("task_id 不同", len({r["task_id"] for r in out["results"]}) == out["count"]),
]
for name, ok in checks:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}")

# 边界
try:
    delegate_tasks([])
    print("  [FAIL] 空列表应报错")
except ValueError as exc:
    print(f"  [PASS] 空列表报错: {exc}")

sys.exit(0 if all(ok for _, ok in checks) else 1)
