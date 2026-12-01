r"""第 8 周 · 段 4b：通过 MCP 协议使用工具跑 ReAct（对照 week03 的直连版）。

差别只有两处：
    1. 工具清单来自 server：client.list_tools() -> 转成 OpenAI tools 格式
    2. 工具调用走协议：client.call_tool(name, args) -> content[0].text

用法（在 multiagent_mcp 目录下）：
    E:\agent-learn\env\python.exe mcp_agent.py "现在几点了？"
    E:\agent-learn\env\python.exe mcp_agent.py --list      # 只列工具
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from mcp import Client

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_core.agent import config, llm            # noqa: E402
import mcp_server                                           # noqa: E402 取它里面的 server 对象

MAX_STEPS = 6



def to_openai_tools(mcp_tools) -> list[dict]:
    """把 MCP 的 Tool 列表转成 llm.chat 需要的 tools 格式。"""
    specs = []
    for t in mcp_tools:
        specs.append({
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description or "",
                "parameters": t.input_schema or {"type": "object", "properties": {}},
            },
        })
    return specs



def chat_retry(cfg: dict, messages: list[dict], tools: list[dict] | None = None,
               retries: int = 4):
    """遇到 5xx / 超时重试；4xx 立即失败（重试也没用）。"""
    last = None
    for attempt in range(1, retries + 1):
        try:
            return llm.chat(cfg, messages, tools)
        except RuntimeError as exc:
            last = exc
            text = str(exc)
            if text.startswith("HTTP4"):        # 400/401/422 直接抛出
                raise
            print(f"    [重试 {attempt}/{retries}] {text[:60]}")
            time.sleep(2 * attempt)             # 2s → 4s → 6s → 8s
        except Exception as exc:                # noqa: BLE001  超时等
            last = exc
            print(f"    [重试 {attempt}/{retries}] {type(exc).__name__}")
            time.sleep(2 * attempt)
    raise last



async def _run(client, question: str, cfg: dict, max_steps: int, verbose: bool) -> dict:
    tools = await client.list_tools()
    specs = to_openai_tools(tools.tools)

    messages = [{"role": "user", "content": question}]
    used: list[str] = []
    usage_total = {"prompt_tokens": 0, "completion_tokens": 0}

    for step in range(1, max_steps + 1):
        message, usage = chat_retry(cfg, messages, specs)
        usage_total["prompt_tokens"] += usage.get("prompt_tokens", 0)
        usage_total["completion_tokens"] += usage.get("completion_tokens", 0)

        tool_calls = message.get("tool_calls")
        if not tool_calls:
            return {"answer": (message.get("content") or "").strip(),
                    "steps": step, "tools_used": used, "usage": usage_total}

        messages.append(message)
        for tc in tool_calls:
            name = tc["function"]["name"]
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            res = await client.call_tool(name, args)
            text = res.content[0].text if res.content else ""
            used.append(name)
            if verbose:
                print(f"  [step{step}] MCP 调用 {name}({args}) -> {text[:80]}")
            messages.append({"role": "tool", "tool_call_id": tc["id"], "content": text})

    return {"answer": "达到最大步数仍未完成", "steps": max_steps,
            "tools_used": used, "usage": usage_total}



async def run(question: str, cfg: dict, max_steps: int = MAX_STEPS,
              verbose: bool = True, client=None) -> dict:
    """外部传 client 则复用（批量评测），否则自己开一个。"""
    if client is not None:
        return await _run(client, question, cfg, max_steps, verbose)
    async with Client(mcp_server.server) as own:
        return await _run(own, question, cfg, max_steps, verbose)



async def main_async() -> None:
    config.load_env()
    cfg = config.settings()

    if "--list" in sys.argv:
        async with Client(mcp_server.server) as client:
            tools = await client.list_tools()
            print(f"MCP server 暴露了 {len(tools.tools)} 个工具: ")
            for t in tools.tools:
                props = list((t.input_schema or {}).get("properties", {}))
                print(f" {t.name:14s} {props}")
        return

    question = " ".join(a for a in sys.argv[1:] if a != "--list").strip() or "现在几点了？"
    print(f"[问题] {question}")
    result = await run(question, cfg)
    print(f"\n[答案] {result['answer']}")
    print(f"[工具] {result['tools_used']} | 步数 {result['steps']}")



if __name__ == "__main__":
    asyncio.run(main_async())