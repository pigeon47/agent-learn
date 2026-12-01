"""端到端：通过网页同一接口触发 delegate_tasks，验证子 agent 真派发。"""
import json
import sys

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8094"

QUESTION = ("请调用 delegate_tasks 并行派 2 个子任务：1) 现在几点了 2) 128*64 等于多少，"
            "然后列出每个子任务的结果和 elapsed 秒数。")

print("health:", httpx.get(BASE + "/health", timeout=10).text)
print("问题:", QUESTION[:46], "...")

deltas = 0
procs = []
done = None

with httpx.Client(timeout=300) as c:
    with c.stream("POST", BASE + "/chat/stream",
                  json={"question": QUESTION, "max_steps": 6, "request_id": "dg-e2e"}) as r:
        for line in r.iter_lines():
            if not line.strip().startswith("data: "):
                continue
            m = json.loads(line[6:])
            t = m.get("type")
            if t == "progress":
                procs.append(m)
                if m.get("kind") in ("tool", "delegate"):
                    print("  [progress]", m.get("kind"), m.get("name") or m.get("count"),
                          m.get("mode", ""))
            elif t == "delta":
                deltas += 1
            elif t == "done":
                done = m

print("\n=== 结果 ===")
print("  progress 事件:", len(procs), "| delta:", deltas)
print("  有 delegate 事件:", any(p.get("kind") == "delegate" for p in procs))
print("  工具:", (done or {}).get("tools_used"))
ans = (done or {}).get("answer", "")
print("  答案前 300 字:")
print("   ", ans[:300].replace("\n", "\n    "))
print("  含报错'没有运行上下文':", "没有运行上下文" in ans)

ok = (any(p.get("kind") == "delegate" for p in procs)
      and "没有运行上下文" not in ans
      and ("answered" in ans or "completed" in ans)
      and ("耗时" in ans or "elapsed" in ans))
print(f"\n  [{'PASS' if ok else 'FAIL'}] 子 agent 派发成功")
sys.exit(0 if ok else 1)
