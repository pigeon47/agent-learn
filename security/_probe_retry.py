"""步骤 5 验证：用假 httpx 检查重试行为（0 成本）。"""
import sys

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(_ROOT))

import httpx                                    # noqa: E402
from agent_core.agent import llm        # noqa: E402

CFG = {"model": "m", "base_url": "http://fake", "api_key": "k",
       "timeout": 5, "max_attempts": 3}

delays = []
llm._backoff = lambda attempt, base =1.0, cap=8.0: delays.append(round(min(cap, base * 2 ** (attempt - 1)), 2))



class FakeResp:
    def __init__(self, code):
        self.status_code = code
        self.text = "err"
        self._p = {"choices": [{"message": {"role": "assistant", "content": "ok"}}],
                   "usage": {"prompt_tokens": 5, "completion_tokens": 2}}

    def json(self):
        return self._p



def run_case(codes, exc_first=0):
    seq, calls = list(codes), {"n": 0}

    class FakeClient:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def post(self, url, headers=None, json=None):
            calls["n"] += 1
            if calls["n"] <= exc_first:
                raise httpx.ConnectError("boom")
            return FakeResp(seq.pop(0))

    old, llm.httpx.Client = llm.httpx.Client, FakeClient
    delays.clear()
    try:
        llm.chat(CFG, [{"role": "user", "content": "hi"}])
        r = f"成功 (调用 {calls['n']} 次, 退避{delays})"
    except RuntimeError as exc:
        r = f"抛错 (调用 {calls['n']} 次, 退避{delays}) : {str(exc)[:50]}"
    finally:
        llm.httpx.Client = old
    return r

print("500→500→200 :", run_case([500, 500, 200]), "| 期望：成功、3 次、[1.0, 2.0]")
print("400         :", run_case([400]), "| 期望：抛错、1 次、[]")
print("429×3       :", run_case([429, 429, 429]), "| 期望：抛错、3 次")
print("超时×2→200  :", run_case([200], exc_first=2), "| 期望：成功、3 次")