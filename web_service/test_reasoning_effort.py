"""验收推理强度：payload 翻译、reasoning 解析、接口校验（全部离线，不调模型）。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, r"E:\agent-learn")
sys.path.insert(0, r"E:\agent-learn\agent_core")
sys.path.insert(0, r"E:\agent-learn\web_service")

from agent_core.agent import llm                      # noqa: E402
from fastapi.testclient import TestClient             # noqa: E402
import app as appmod                                  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  [PASS] {name}  {str(detail)[:78]}")
    else:
        failed += 1
        print(f"  [FAIL] {name}  {str(detail)[:140]}")


print("=== A. 强度 → 请求参数 ===")
cases = {
    "off": {"thinking": {"type": "disabled"}},
    "low": {"thinking": {"type": "enabled"}, "reasoning_effort": "low"},
    "medium": {"thinking": {"type": "enabled"}, "reasoning_effort": "medium"},
    "high": {"thinking": {"type": "enabled"}, "reasoning_effort": "high"},
}
for mode, expect in cases.items():
    got = llm._reasoning_payload({"reasoning_effort": mode})
    check(f"{mode} → {expect}", got == expect, got)

check("非法值回落 off", llm._reasoning_payload({"reasoning_effort": "ultra"}) == {"thinking": {"type": "disabled"}})
check("缺省回落 off", llm._reasoning_payload({}) == {"thinking": {"type": "disabled"}})

# ================================================================ B. 假 httpx
captured = {}


class FakeResp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.text = json.dumps(payload)

    def json(self):
        return self._payload

    def read(self):
        return self.text.encode()


class FakeClient:
    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def post(self, url, headers=None, json=None):
        captured["payload"] = json
        return FakeResp({
            "choices": [{"message": {
                "role": "assistant", "content": "答案",
                "reasoning_content": "我先算一下……",
            }}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20,
                      "completion_tokens_details": {"reasoning_tokens": 7}},
        })


print("\n=== C. 非流式：带 reasoning_content ===")
orig_client = llm.httpx.Client
llm.httpx.Client = FakeClient
try:
    seen = []
    msg, usage = llm.chat({"model": "m", "base_url": "http://x", "api_key": "k",
                           "timeout": 5, "reasoning_effort": "high"},
                          [{"role": "user", "content": "1+1"}],
                          on_reasoning=seen.append)
    check("请求里 thinking=enabled", captured["payload"]["thinking"] == {"type": "enabled"}, captured["payload"]["thinking"])
    check("请求里带 reasoning_effort=high", captured["payload"].get("reasoning_effort") == "high")
    check("message.reasoning 解析出来", msg.get("reasoning") == "我先算一下……", msg.get("reasoning"))
    check("正文没被思考污染", msg.get("content") == "答案", msg.get("content"))
    check("on_reasoning 收到思考", seen and seen[0] == "我先算一下……")
    check("usage 提取 reasoning_tokens", usage.get("reasoning_tokens") == 7, usage)
finally:
    llm.httpx.Client = orig_client

print("\n=== D. off 时请求不带思考 ===")
llm.httpx.Client = FakeClient
try:
    llm.chat({"model": "m", "base_url": "http://x", "api_key": "k", "timeout": 5,
              "reasoning_effort": "off"}, [{"role": "user", "content": "hi"}])
    check("thinking=disabled", captured["payload"]["thinking"] == {"type": "disabled"}, captured["payload"]["thinking"])
    check("不带 reasoning_effort", "reasoning_effort" not in captured["payload"])
finally:
    llm.httpx.Client = orig_client

print("\n=== E. 接口校验 ===")
with TestClient(appmod.app) as c:
    r = c.get("/health")
    check("/health 暴露推理强度", "reasoning_effort" in r.json(), r.json().get("reasoning_effort"))
    rejected, detail = False, ""
    try:
        appmod.ChatRequest(question="hi", history=[], attachments=[], reasoning_effort="ultra")
    except Exception as exc:                      # noqa: BLE001
        rejected, detail = True, str(exc).splitlines()[1] if len(str(exc).splitlines()) > 1 else str(exc)[:60]
    check("非法强度被拒（422 路径）", rejected, detail)
    req = appmod.ChatRequest(question="hi", history=[], attachments=[], reasoning_effort="HIGH")
    check("大小写归一 high", req.reasoning_effort == "high", req.reasoning_effort)

print("\n=== F. 前端 ===")
html = Path(r"E:\agent-learn\web_service\static\index.html").read_text(encoding="utf-8")
for k in ('id="effort"', "agent_effort", 'reasoning_effort: effortSel', 'ev.kind === "reasoning"'):
    check(f"含 {k}", k in html)

print(f"\n=== 结果：{passed}/{passed + failed} 通过 ===")
sys.exit(1 if failed else 0)
