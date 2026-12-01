"""验收：用户不回答时，agent 必须停下（不能自己编答案）。

    E:\\agent-learn\\env\\python.exe test_no_selfanswer.py
成本：0（不调用模型）
"""
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, r"E:\agent-learn\agent_core")

from agent import approvals                     # noqa: E402
from agent import loop as w3loop                # noqa: E402
from agent import tools                         # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  [PASS] {name}  {detail[:90]}")
    else:
        failed += 1
        print(f"  [FAIL] {name}  {detail[:150]}")


print("=== A. approvals.ask 超时行为 ===")
t0 = time.time()
try:
    approvals.ask("clarify", "要 A 还是 B？", ["A", "B"], timeout=0.3, on_timeout="raise")
    check("A1 澄清超时必须抛错", False, "没抛错（这就是 bug）")
except approvals.NeedUserInput as exc:
    check("A1 澄清超时抛 NeedUserInput", True, f"用时 {time.time()-t0:.1f}s | {exc.question}")

t0 = time.time()
r = approvals.ask("sandbox", "要访问仓库外路径？", ["允许", "拒绝"], default="拒绝", timeout=0.3)
check("A2 越权超时仍按默认拒绝（安全）", r == "拒绝", f"{r} 用时 {time.time()-t0:.1f}s")

print("\n=== B. 工具层不能吞掉 NeedUserInput ===")
orig_timeout = approvals.DEFAULT_TIMEOUT
approvals.DEFAULT_TIMEOUT = 0.2
try:
    try:
        tools.call_tool("ask_user", {"question": "要简短版还是详细版？", "options": "简短版,详细版"})
        check("B1 ask_user 超时不被吞", False, "返回了工具结果（被吞了）")
    except approvals.NeedUserInput as exc:
        check("B1 ask_user 超时向上冒泡", True, exc.question)
finally:
    approvals.DEFAULT_TIMEOUT = orig_timeout

print("\n=== C. 运行中未回答 → 整轮中止（stopped=input_required）===")


def fake_call_tool(name, args):
    raise approvals.NeedUserInput("要简短版（1 页）还是详细版（5 页）？", "clarify")


orig_call = tools.call_tool
tools.call_tool = fake_call_tool
try:
    res = w3loop.run_agent({"model": "m", "api_key": "k", "base_url": "http://x",
                            "timeout": 5, "max_tools": 1}, "做个方案", max_steps=3)
except Exception as exc:                       # 真调模型会失败，这里只关心取消路径
    res = None
    print("    （未走到工具阶段，用直接调用验证：见 D 组）")
finally:
    tools.call_tool = orig_call

print("\n=== D. 直接验证 loop 的兜底返回结构 ===")
# 构造：把 tools.call_tool 换成抛 NeedUserInput，并伪造一轮 llm 返回 tool_calls
from agent import llm as w3llm                   # noqa: E402


def fake_chat(cfg, messages, tools_arg=None):
    return ({"role": "assistant", "content": "",
             "tool_calls": [{"id": "c1", "type": "function",
                             "function": {"name": "ask_user",
                                          "arguments": '{"question":"要几页？"}'}}]}, {})


def raise_need(name, args):
    raise approvals.NeedUserInput("要几页？", "clarify")


orig_chat, orig_call = w3llm.chat, tools.call_tool
w3llm.chat, tools.call_tool = fake_chat, raise_need
try:
    res = w3loop.run_agent({"model": "m", "api_key": "k", "base_url": "http://x",
                            "timeout": 5}, "做个方案", max_steps=3)
    check("D1 stopped=input_required", res.get("stopped") == "input_required", str(res.get("stopped")))
    check("D2 答案里回显了问题", "要几页" in res.get("answer", ""), res.get("answer", "")[:60])
    check("D3 没有编造答案", "已按你的要求" not in res.get("answer", ""), "")
finally:
    w3llm.chat, tools.call_tool = orig_chat, orig_call

print(f"\n=== 结果：{passed}/{passed + failed} 通过 ===")
sys.exit(1 if failed else 0)
