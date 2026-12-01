"""工具包：汇总模块 → TOOLS / TOOL_IMPL / call_tool。"""
from __future__ import annotations

import json

from . import a2a, backup, basic, code, docs, files, media, memory, notes, web

_MODULES = (a2a, backup, basic, code, docs, files, media, memory, notes, web)


TOOLS = [spec for module in _MODULES for spec in module.SPECS]
TOOL_IMPL = {name: fn for module in _MODULES for name, fn in module.IMPL.items()}



def call_tool(name: str, arguments: dict) -> tuple[bool, str]:
    fn = TOOL_IMPL.get(name)
    if fn is None:
        return False,f"未知工具：{name}。可用工具：{",".join(TOOL_IMPL)}"
    try:
        result = fn(**arguments)
        return True,json.dumps(result, ensure_ascii=False)
    except Exception as exc:
        # 需要用户介入 / 用户取消：必须向上冒泡，不能被吞成一条工具错误
        from ..approvals import NeedUserInput
        from ..llm import Canceled
        if isinstance(exc, (NeedUserInput, Canceled)):
            raise
        return False,f"{type(exc).__name__}: {exc}"