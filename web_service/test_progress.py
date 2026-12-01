"""端到端：/chat/stream 是否推送 progress 事件（工作过程）。"""
import json
import sys

import httpx

PORT = sys.argv[1] if len(sys.argv) > 1 else "8093"
BASE = f"http://127.0.0.1:{PORT}"

print(f"=== 连 {BASE} ===")
print("health:", httpx.get(BASE + "/health", timeout=10).text)

kinds = []
deltas = 0
done = None

with httpx.Client(timeout=180) as c:
    with c.stream("POST", BASE + "/chat/stream",
                  json={"question": "现在几点了？顺便算一下 12*12", "max_steps": 5,
                        "request_id": "prog-test-1"}) as r:
        print("status:", r.status_code, r.headers.get("content-type"))
        for line in r.iter_lines():
            if not line.strip().startswith("data: "):
                continue
            msg = json.loads(line[6:])
            t = msg.get("type")
            if t == "progress":
                kinds.append(msg.get("kind"))
                print(f"  [progress] {msg.get('kind'):12s} {json.dumps({k: v for k, v in msg.items() if k not in ('type','kind','preview')}, ensure_ascii=False)[:110]}")
            elif t == "delta":
                deltas += 1
            elif t == "done":
                done = msg

print("\n=== 判定 ===")
print(f"  progress 事件数: {len(kinds)}  类型: {sorted(set(kinds))}")
print(f"  delta 事件数:    {deltas}")
ok = (
    "step" in kinds
    and "tool" in kinds
    and "tool_result" in kinds
    and deltas > 0
    and done is not None
)
print(f"  [{'PASS' if ok else 'FAIL'}] 有 step/tool/tool_result 且回答正常流式")
if done:
    print(f"  done: steps={done.get('steps')} tools={done.get('tools_used')} stopped={done.get('stopped')}")
sys.exit(0 if ok else 1)
