r"""补充模块 2 · LangChain 版 agent（最小闭环，用于与手写 loop 对比）。

用法：
    cd E:\agent-learn\compare_langchain
    E:\agent-learn\env\python.exe agent_lc.py "现在几点？顺便算 128*64"

设计原则（与手写版对照）：
    - 不做流式、不做 trace、不做重试：只测"框架替你做掉的编排"最少有多少代码
    - 工具内部复用 week03 的实现，保证工具行为一致
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "agent_core"))

from langchain.agents import create_agent                   # noqa: E402
from langchain_openai import ChatOpenAI                     # noqa: E402

from agent import config as w3_config                       # noqa: E402

from build_tools import TOOLS_ALL                           # noqa: E402

TOOLS = TOOLS_ALL          # 默认挂全 13 个工具，保证与手写版同工具集

SYSTEM_PROMPT = (
    "你是通用 AI Agent，通过调用工具完成任务。"
    "时间、计算结果一律以工具真实返回为准；"
    "工具失败或无相关工具时如实说明，不要编造。"
)


def build(cfg: dict) -> ChatOpenAI:
    return ChatOpenAI(
        model=cfg["model"],
        api_key=cfg["api_key"],
        base_url=cfg["base_url"],
        temperature=0.0,
        timeout=cfg["timeout"],
        max_retries=2,
    )


def run(cfg: dict, question: str) -> dict:
    """跑一次问答，返回与 week03 loop.run_agent 相近的结构，便于对比。"""
    t0 = time.perf_counter()
    agent = create_agent(build(cfg), TOOLS, system_prompt=SYSTEM_PROMPT)
    out = agent.invoke({"messages": [{"role": "user", "content": question}]})
    elapsed = time.perf_counter() - t0

    messages = out["messages"]
    answer = ""
    for m in reversed(messages):
        content = getattr(m, "content", "")
        if isinstance(content, list):                       # 有些模型返回分段
            content = "".join(str(c.get("text", c)) if isinstance(c, dict) else str(c)
                              for c in content)
        if m.__class__.__name__ != "AIMessage":
            continue
        if getattr(m, "tool_calls", None):
            continue                                        # 跳过"要调工具"的那条
        answer = str(content).strip()
        break

    tools_used, usage = [], {"prompt_tokens": 0, "completion_tokens": 0}
    for m in messages:
        for tc in getattr(m, "tool_calls", None) or []:
            tools_used.append(tc.get("name", ""))
        tu = (getattr(m, "response_metadata", None) or {}).get("token_usage") or {}
        usage["prompt_tokens"] += tu.get("prompt_tokens", 0)
        usage["completion_tokens"] += tu.get("completion_tokens", 0)

    steps = sum(1 for m in messages if getattr(m, "tool_calls", None))
    return {"answer": answer, "steps": steps, "tools_used": tools_used,
            "usage": usage, "elapsed_s": round(elapsed, 2),
            "message_count": len(messages)}


def main() -> None:
    w3_config.load_env()
    cfg = w3_config.settings()
    question = " ".join(sys.argv[1:]).strip() or "现在几点了？顺便算 128*64"
    r = run(cfg, question)
    print(f"\n问题: {question}")
    print(f"回答: {r['answer'][:300]}")
    print(f"步数={r['steps']} 工具={r['tools_used']} "
          f"token={r['usage']['prompt_tokens']}+{r['usage']['completion_tokens']} "
          f"耗时={r['elapsed_s']}s 消息数={r['message_count']}")


if __name__ == "__main__":
    main()
