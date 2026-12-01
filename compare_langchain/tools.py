r"""补充模块 2 · LangChain 版工具（行为与 week03 完全一致，便于公平对比）。

做法：内部直接调用 week03 的 tools.call_tool，保证"工具做的事"一字不差，
差异只来自"框架 vs 手写循环"。
"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "agent_core"))

from langchain_core.tools import tool                       # noqa: E402

from agent import tools as w3_tools                         # noqa: E402


def _call(name: str, args: dict | None = None) -> str:
    ok, text = w3_tools.call_tool(name, args or {})
    return text


@tool
def get_time() -> str:
    """获取当前本地时间。"""
    return _call("get_time")


@tool
def calculator(expression: str) -> str:
    """计算四则运算表达式，例如 "128*64"。"""
    return _call("calculator", {"expression": expression})


@tool
def search_notes(keyword: str) -> str:
    """在本地笔记里检索关键词，返回匹配片段。"""
    return _call("search_notes", {"keyword": keyword})


TOOLS = [get_time, calculator, search_notes]
