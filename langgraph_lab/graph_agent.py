r"""用 LangGraph 重写 ReAct：复用 week03 的 llm / tools，只替换编排层。

用法：
    E:\agent-learn\env\python.exe E:\agent-learn\langgraph_lab\graph_agent.py "现在几点了？"

对应手写版 agent/loop.py：
    think           <- loop.py:50  llm.chat(...)
    act             <- loop.py:73  for tc in tool_calls: call_tool(...)
    should_continue <- loop.py:57  if not tool_calls: return / loop.py:99 走满步数
    act -> think    <- loop.py:46  for step in range(...) 的下一轮
"""
from __future__ import annotations

import json
import operator
import sys
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
from agent_core.agent import config, llm, tools    # noqa: E402

MAX_STEPS = 6



class AgentState(TypedDict):
    """messages/tools_used/trace 用 operator.add 追加，steps/usage 直接覆盖。"""
    messages: Annotated[list, operator.add]
    steps: int
    tools_used: Annotated[list[str], operator.add]
    trace: Annotated[list[dict], operator.add]
    usage: dict



def build_graph(cfg: dict, max_steps: int = MAX_STEPS):
    """把 cfg 通过闭包带进节点函数（节点签名固定是 state -> dict）。"""

    def think(state: AgentState) -> dict:
        """想：调一次模型，把消息和用量记进状态。"""
        message, usage = llm.chat(cfg, state["messages"], tools.TOOLS)
        usage = usage or {}
        total_prompt = state["usage"].get("prompt_tokens", 0) + usage.get("prompt_tokens", 0)
        total_completion = (state["usage"].get("completion_tokens", 0) + usage.get("completion_tokens", 0))
        step = state["steps"] + 1
        return {
            "messages": [message],
            "steps": step,
            "usage": {"prompt_tokens": total_prompt,
                      "completion_tokens": total_completion,},
            "trace": [{"step": step, "type": "assistant",
                       "content": message.get("content") or "",
                       "tool_calls": [tc["function"]["name"]
                                      for tc in (message.get("tool_calls") or [])]}],
        }

    def act(state: AgentState) -> dict:
        """做：执行上一步模型要的所有工具，结果作为 tool 消息回填。"""
        last = state["messages"][-1]
        new_messages, used, trace = [], [], []
        for tc in (last.get("tool_calls") or []):
            name = tc["function"]["name"]
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            ok, result_text = tools.call_tool(name, args)
            used.append(name)
            new_messages.append({"role": "tool",
                                 "tool_call_id": tc["id"],
                                 "content": result_text})
            trace.append({"step": state["steps"], "type": "tool_call",
                          "tool": name, "arguments": args,
                          "ok": ok, "result": result_text})
        return {"messages": new_messages, "tools_used": used, "trace": trace}

    def should_continue(state: AgentState) -> str:
        """条件边：先判有没有答案，再判有没有超步数。"""
        last = state["messages"][-1]
        if not last.get("tool_calls"):
            return "end"                        # loop.py:57
        if state["steps"] >= max_steps:
            return "give_up"                    # loop.py:99
        return "act"

    builder = StateGraph(AgentState)
    builder.add_node("think", think)
    builder.add_node("act", act)
    builder.add_edge(START, "think")
    builder.add_conditional_edges(
        "think", should_continue,
        {"act": "act", "end": END, "give_up": END},
    )
    builder.add_edge("act", "think")
    return builder.compile()



if __name__ == "__main__":
    config.load_env()
    cfg = config.settings()
    question = " ".join(sys.argv[1:]).strip() or "现在几点了？"

    graph = build_graph(cfg)
    out = graph.invoke(
        {"messages": [{"role": "user", "content": question}],
         "steps": 0, "tools_used": [], "trace": [], "usage": {}},
    )

    answer = (out["messages"][-1].get("content") or "").strip()
    print("\n答案：", answer)
    print("工具：", out["tools_used"])
    print("步数：", out["steps"])
    print("token：", out["usage"])
    print("\n轨迹：")
    for t in out["trace"]:
        if t["type"] == "tool_call":
            print(f" step{t['step']} tool_call {t['tool']} ok={t['ok']}")
        else:
            extra = f" 调用={t['tool_calls']}" if t.get("tool_calls") else ""
            print(f" step{t['step']} assistant{(t.get('content') or '')[:40]}{extra}")