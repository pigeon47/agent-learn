r"""段 3 演示：checkpoint（断点续跑）+ interrupt（危险操作人工审批）。

两种能力手写 loop.py 都做不到：
  1. 跑到一半停下，从断点恢复（不是从头重跑）
  2. 危险工具（python_exec/write_file）执行前暂停，等人类批准

用法：
    # 演示 A：跑到 act 之前自动暂停，再从断点继续
    python graph_approval.py --demo-checkpoint "现在几点？顺便算 128*64"

    # 演示 B：遇到危险工具时暂停，用 yes/no 决定
    python graph_approval.py --demo-approval "用 python 算一下 2 的 10 次方"
"""
from __future__ import annotations

import argparse
import json
import operator
import sys
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

from agent_core.agent import config, llm, tools     # noqa: E402

MAX_STEPS = 6
DANGEROUS = {"python_exec", "write_file"}      # 这些工具执行前要人工批准



class AgentState(TypedDict):
    messages: Annotated[list, operator.add]
    steps: int
    tools_used: Annotated[list[str], operator.add]
    trace: Annotated[list[dict], operator.add]
    usage: dict



def build_graph(cfg: dict, max_steps: int = MAX_STEPS,
                checkpointer=None, interrupt_before=None,
                approval: bool = False):
    def think(state: AgentState) -> dict:
        message, usage = llm.chat(cfg, state["messages"], tools.TOOLS)
        usage = usage or {}
        step = state["steps"] + 1
        return {
            "messages": [message],
            "steps": step,
            "usage": {"prompt_tokens": state["usage"].get("prompt_tokens", 0)
                      + usage.get("prompt_tokens", 0),
                      "completion_tokens": state["usage"].get("completion_tokens", 0)
                      + usage.get("completion_tokens", 0)},
            "trace":[{"step": step, "type": "assistant",
                      "content": message.get("content") or "",
                      "tool_calls": [tc["function"]["name"]
                                     for tc in (message.get("tool_calls") or [])]}],
        }

    def act(state: AgentState) -> dict:
        last = state["messages"][-1]
        calls = last.get("tool_calls") or []

        # ★★ 人工审批：必须在执行任何工具之前，否则 resume 会重跑节点导致重复副作用 ★★
        denied: set[str] = set()
        if approval:
            risky = [tc for tc in calls if tc["function"]["name"] in DANGEROUS]
            if risky:
                decision = interrupt({
                    "ask": "是否允许执行一下工具",
                    "tools": [{"tool": tc["function"]["name"],
                               "args": tc["function"]["arguments"]} for tc in risky],
                })
                if str(decision).strip().lower() not in ("yes", "y", "批准", "同意", "true"):
                    denied = {tc["id"] for tc in risky}

        new_messages, used, trace = [], [], []
        for tc in calls:
            name = tc["function"]["name"]
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}

            if tc["id"] in denied:
                used.append(name)
                new_messages.append({"role": "tool", "tool_call_id": tc["id"],
                                     "content": f"用户拒绝执行 {name}"})
                trace.append({"step": state["steps"], "type": "tool_call",
                              "tool": name, "arguments": args, "ok": False,
                              "result": "用户拒绝"})
                continue

            ok, result_text = tools.call_tool(name, args)
            used.append(name)
            new_messages.append({"role": "tool", "tool_call_id": tc["id"],
                                 "content": result_text})
            trace.append({"step": state["steps"], "type": "tool_call",
                          "tool": name, "arguments": args, "ok": ok,
                          "result": result_text})
        return {"messages": new_messages, "tools_used": used, "trace": trace}

    def should_continue(state: AgentState) -> str:
        last = state["messages"][-1]
        if not last.get("tool_calls"):
            return "end"
        if state["steps"] >= max_steps:
            return "give_up"
        return "act"

    builder = StateGraph(AgentState)
    builder.add_node("think", think)
    builder.add_node("act", act)
    builder.add_edge(START, "think")
    builder.add_conditional_edges("think", should_continue,
                                  {"act": "act", "end": END, "give_up": END})
    builder.add_edge("act", "think")
    return builder.compile(checkpointer=checkpointer,
                           interrupt_before=interrupt_before)



def initial_state(question: str) -> dict:
    return {"messages": [{"role": "user", "content": question}],
            "steps": 0, "tools_used": [], "trace": [], "usage": {}}



def show(out: dict, label: str) -> None:
    answer = (out["messages"][-1].get("content") or "").strip()
    print(f"\n[{label}] 答案: {answer[:120]}")
    print(f"[{label}] 工具: {out['tools_used']} | 步数: {out['steps']} | token: {out['usage']}")



def demo_checkpoint(cfg: dict, question: str) -> None:
    """跑到 act 之前自动暂停，再从断点恢复。"""
    graph = build_graph(cfg, checkpointer=MemorySaver(), interrupt_before=["act"])
    cfg_run = {"configurable": {"thread_id": "demo_checkpoint"}, "recursion_limit": 50}

    print("=== 第一次 invoke（会在 act 之前停下）===")
    out = graph.invoke(initial_state(question), cfg_run)
    snap = graph.get_state(cfg_run)
    print(f" 暂停位置 next = {snap.next}")
    print(f" 已执行步数 steps = {snap.values.get('steps')}")
    print(f" 待执行工具 = {[tc['function']['name'] for tc in (snap.values['messages'][-1].get('tool_calls') or [])]}")

    print("\n=== 从断点继续 (传 None 表示 ⌈接着跑⌋ ===)")
    out = graph.invoke(None, cfg_run)
    show(out, "继续后")



def demo_approval(cfg: dict, question: str) -> None:
    """危险工具执行前暂停，人类给 yes / no。"""
    graph = build_graph(cfg, checkpointer=MemorySaver(), approval=True)
    cfg_run = {"configurable": {"thread_id": "demo-approval"}, "recursion_limit": 50}

    print("===第一次 invoke (遇到危险工具会暂停) ===")
    out = graph.invoke(initial_state(question), cfg_run)
    snap = graph.get_state(cfg_run)
    print(f" 暂停 next = {snap.next}")
    for task in snap.tasks:
        for itr in (task.interrupts or ()):
            print(f" 待批准请求: {itr.value}")

    answer = input("\n是否允许执行? (yes/no) ").strip() or "no"
    print(f"\n=== 用 Command(resume={answer!r}) 恢复 ===")
    out = graph.invoke(Command(resume=answer), cfg_run)
    show(out, "批准后")



if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("question", nargs="*", default=[])
    parser.add_argument("--demo-checkpoint", action="store_true")
    parser.add_argument("--demo-approval", action="store_true")
    args = parser.parse_args()

    config.load_env()
    cfg = config.settings()
    question = " ".join(args.question).strip() or "现在几点了？"

    if args.demo_approval:
        demo_approval(cfg, question)
    else:
        demo_checkpoint(cfg, question)