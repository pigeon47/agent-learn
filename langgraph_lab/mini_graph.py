"""最小 StateGraph：理解 State / Node / Conditional Edge。

对应手写 ReAct：
    State       -> 你的 messages + trace
    Node        -> "调模型一次" 或 "执行一次工具"
    Edge        -> for step in range(max_steps)
    Conditional -> if not tool_calls: return
"""
from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph


class State(TypedDict):
    n: int
    log: list[str]


def think(state: State) -> dict:
    """节点一：相当于"模型思考"一次。"""
    n = state["n"]
    return {"n": n + 1, "log": state["log"] + [f"think -> n={n + 1}"]}


def act(state: State) -> dict:
    """节点二：相当于"执行工具"。"""
    return {"log": state["log"] + [f"act -> n={state['n']}"]}


def should_continue(state: State) -> str:
    """条件边：决定下一步去 act 还是结束。"""
    return "act" if state["n"] < 3 else "end"


builder = StateGraph(State)
builder.add_node("think", think)
builder.add_node("act", act)
builder.add_edge(START, "think")
builder.add_conditional_edges("think", should_continue, {"act": "act", "end": END})
builder.add_edge("act", "think")

graph = builder.compile()


if __name__ == "__main__":
    out = graph.invoke({"n": 0, "log": []})
    print("最终 n =", out["n"])
    for line in out["log"]:
        print("  ", line)
