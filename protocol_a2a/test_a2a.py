r"""补充模块 3 · A2A 验收（进程内，不打真实端口）。

    E:\agent-learn\env\python.exe test_a2a.py           # 假 agent，0 成本
    E:\agent-learn\env\python.exe test_a2a.py --live    # 真 agent，1-2 次调用

覆盖：
    A. Agent Card 发现（名称/版本/接口/技能）
    B. message/send 建任务 → artifact 产出 → completed
    C. tasks/get 能查到同一任务
    D. 不存在的任务 → JSON-RPC 错误
    E. tasks/cancel 语义
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient      # noqa: E402

import client as a2a_client                     # noqa: E402
import server                                   # noqa: E402

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  [PASS] {name}  {detail[:90]}")
    else:
        failed += 1
        print(f"  [FAIL] {name}  {detail[:160]}")


LIVE = "--live" in sys.argv

if not LIVE:
    # 假 agent：只验证 A2A 协议链路，不花 token
    def fake_run_agent(cfg, question, max_steps=6, messages=None, **kw):
        return {"answer": f"[假答案] {question}", "steps": 1, "tools_used": [],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "trace": [], "stopped": "answered", "run_id": "r-fake"}

    server.w3_loop.run_agent = fake_run_agent
    print("（假 agent 模式：0 次模型调用）")
else:
    print("（真实 agent 模式：会调用模型）")

c = TestClient(server.app)

# ---------------------------------------------------------------- A. 卡
print("\n=== A. Agent Card ===")
r = c.get(a2a_client.CARD_PATH)
card = r.json()
check("卡可获取 200", r.status_code == 200, str(r.status_code))
check("有 name/version", bool(card.get("name")) and bool(card.get("version")),
      f"{card.get('name')} v{card.get('version')}")
ifaces = card.get("supportedInterfaces") or []
check("声明了 JSONRPC 接口", any(i.get("protocolBinding", "").upper() == "JSONRPC" for i in ifaces),
      str(ifaces)[:80])
check("有技能列表", bool(card.get("skills")), str([s.get("id") for s in card.get("skills") or []]))
check("声明 streaming 能力", bool((card.get("capabilities") or {}).get("streaming")),
      str(card.get("capabilities")))

# ---------------------------------------------------------------- B. message/send
print("\n=== B. message/send ===")
ac = a2a_client.A2AClient.__new__(a2a_client.A2AClient)   # 复用方法，但用手上的 TestClient
ac.base_url, ac.client, ac._id, ac.card = "", None, 0, card


def rpc(method: str, params: dict) -> dict:
    body = {"jsonrpc": "2.0", "id": "1", "method": method, "params": params}
    return c.post("/a2a", json=body).json()


resp = rpc("message/send", {"message": {
    "messageId": "m-1", "role": "user",
    "parts": [{"kind": "text", "text": "128*64 等于多少"}],
}})
task = resp.get("result") or {}
check("返回 task 对象", task.get("kind") == "task", str(task)[:100])
check("状态 completed", (task.get("status") or {}).get("state") == "completed",
      str(task.get("status")))
arts = task.get("artifacts") or []
check("产出 artifact", bool(arts), str(arts)[:80])
answer = ""
if arts:
    answer = "".join(p.get("text", "") for p in arts[0].get("parts") or [])
check("artifact 有文本答案", bool(answer.strip()), answer[:60])
if LIVE:
    check("答案含 8192", "8192" in answer, answer[:60])

# ---------------------------------------------------------------- C. tasks/get
print("\n=== C. tasks/get ===")
got = rpc("tasks/get", {"id": task.get("id")})
same = (got.get("result") or {}).get("id") == task.get("id")
check("能查到同一任务", same, str((got.get("result") or {}).get("id")))

# ---------------------------------------------------------------- D. 错误处理
print("\n=== D. 错误处理 ===")
bad = rpc("tasks/get", {"id": "not-exist-task"})
check("不存在的任务返回 error", "error" in bad, str(bad)[:120])
unknown = rpc("no/such/method", {})
check("未知方法返回 error", "error" in unknown, str(unknown)[:100])

# ---------------------------------------------------------------- E. cancel
print("\n=== E. tasks/cancel ===")
resp2 = rpc("message/send", {"message": {
    "messageId": "m-2", "role": "user",
    "parts": [{"kind": "text", "text": "再算一次 7*6"}],
}})
tid = (resp2.get("result") or {}).get("id")
canceled = rpc("tasks/cancel", {"id": tid}) if tid else {}
ok_cancel = "result" in canceled or "error" in canceled
check("cancel 调用有明确响应", ok_cancel, str(canceled)[:120])

print(f"\n=== 结果：{passed}/{passed + failed} 通过 ===")
sys.exit(1 if failed else 0)
