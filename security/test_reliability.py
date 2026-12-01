r"""第 11 周段 2 验收（离线，0 模型调用）。

    E:\agent-learn\env\python.exe test_reliability.py

覆盖：
    A. llm 重试/退避：5xx 重试、4xx 不重试、重试耗尽、网络异常重试
    B. 服务层限流：并发超限返回 429（用假 agent，不花 token）
"""
import asyncio
import sys
import threading
import time

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "web_service"))

import httpx                                    # noqa: E402

from agent_core.agent import llm        # noqa: E402

passed = failed = 0



def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f" [PASS] {name} {detail[:80]}")
    else:
        failed += 1
        print(f" [FAIL] {name} {detail[:150]}")



# ================================================================ A. 重试
CFG = {"model": "m", "base_url": "http//fake", "api_key": "k",
       "timeout": 5, "max_attempts": 3}

delays: list[float] = []
_orig_backoff = llm._backoff
llm._backoff = lambda attempt, base=1.0, cap=8.0: delays.append(
    round(min(cap, base * (2 ** (attempt - 1))), 2))



class FakeResp:
    def __init__(self, code):
        self.status_code = code
        self.text = "err"
        self._p = {"choices": [{"message": {"role": "assistant", "content": "ok"}}],
                   "usage": {"prompt_tokens": 5, "completion_tokens": 2}}



    def json(self):
        return self._p



def run_case(codes, exc_first=0):
    seq, calls = list(codes), {"n":0}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, headers=None, json=None):
            calls["n"] += 1
            if calls["n"] <= exc_first:
                raise httpx.ConnectError("boom")
            return FakeResp(seq.pop(0))



    old = llm.httpx.Client
    llm.httpx.Client = FakeClient
    delays.clear()
    try:
        llm.chat(CFG, [{"role": "user", "content": "hi"}])
        return "ok", calls["n"], list(delays)
    except RuntimeError:
        return "raised", calls["n"], list(delays)
    finally:
        llm.httpx.Client = old



print("=== A. llm 重试与退避 ===")

status, n, d = run_case([500, 500, 200])
check("A1 5xx 重试后成功", status == "ok" and n == 3 and d == [1.0, 2.0], f"{status} {n}次 {d}")

status, n, d = run_case([400])
check("A2 4xx 不重试", status == "raised" and n == 1 and d == [], f"{status} {n}次 {d}")

status, n, d = run_case([429, 429, 429])
check("A3 重试耗尽后报错", status == "raised" and n == 3, f"{status} {n}次 {d}")

status, n, d = run_case([200], exc_first=2)
check("A4 网络异常重试成功", status == "ok" and n == 3, f"{status} {n}次 {d}")

status, n, d = run_case([422])
check("A5 422 不重试", status == "raised" and n == 1, f"{status} {n}次 {d}")

llm._backoff = _orig_backoff



# ================================================================ B. 限流
print("\n=== B. 服务层限流（假 agent，不花 token）===")


from web_service import app as appmod            # noqa: E402
from fastapi.testclient import TestClient                      # noqa: E402



def fake_run_agent(cfg, question, max_steps=6, messages=None, **kw):
    time.sleep(1.0)                                    # 模拟一次模型调用
    return {"answer": "假答案", "steps": 1, "tools_used": [],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "trace": [], "stopped": "answered", "run_id": "r-fake"}



appmod.loop.run_agent = fake_run_agent                # 打补丁：跳过真实模型
appmod.CHAT_SEM = asyncio.Semaphore(1)                # 只允许 1 个并发
appmod.QUEUE_TIMEOUT = 0.2                            # 排队 0.2s 就拒



with TestClient(appmod.app) as client:
    codes: list[int] = []
    barrier = threading.Barrier(3)


    def one():
        barrier.wait()
        r = client.post("/chat", json={"question": "现在几点了", "max_steps": 3})
        codes.append(r.status_code)

    ts = [threading.Thread(target=one) for _ in range(3)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()

    codes.sort()
    check("B1 3 并发 / 限流 1 → 1 个 200", codes.count(200) == 1, str(codes))
    check("B2 其余 2 个被拒为 429", codes.count(429) == 2, str(codes))

    h = client.get("/health").json()
    check("B3 /health 暴露 max_concurrency", "max_concurrency" in h, str(h))

print(f"\n=== 结果: {passed}/{passed + failed} 通过 ===")
sys.exit(1 if failed else 0)