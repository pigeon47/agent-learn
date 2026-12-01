r"""补充模块 2 · 把 week03 的 13 个工具 schema 自动转成 LangChain 工具。

这样对比就公平了：两边挂同样的 13 个工具、同样的参数说明。
转换方式：用 pydantic.create_model 动态建 args_schema，再包成 StructuredTool。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "agent_core"))

from langchain_core.tools import StructuredTool       # noqa: E402
from pydantic import Field, create_model              # noqa: E402

from agent import tools as w3_tools                   # noqa: E402

_TYPE_MAP = {"string": str, "number": float, "integer": int,
             "boolean": bool, "array": list, "object": dict}


def _build_args_model(name: str, params: dict):
    props = params.get("properties") or {}
    required = set(params.get("required") or [])
    fields: dict[str, tuple] = {}
    for pname, spec in props.items():
        typ = _TYPE_MAP.get(spec.get("type", "string"), Any)
        desc = spec.get("description") or ""
        if pname in required:
            fields[pname] = (typ, Field(..., description=desc))
        else:
            fields[pname] = (typ, Field(default=spec.get("default"), description=desc))
    return create_model(f"{name}_Args", **fields)


def make_tool(spec: dict) -> StructuredTool:
    fn = spec["function"]
    name, desc = fn["name"], fn.get("description") or ""
    args_model = _build_args_model(name, fn.get("parameters") or {})

    def _run(**kwargs):
        ok, text = w3_tools.call_tool(name, kwargs)
        return text

    return StructuredTool.from_function(
        func=_run,
        name=name,
        description=desc,
        args_schema=args_model,
    )


TOOLS_ALL: list[StructuredTool] = [make_tool(s) for s in w3_tools.TOOLS]


if __name__ == "__main__":
    print(f"转换完成：{len(TOOLS_ALL)} 个工具")
    for t in TOOLS_ALL:
        schema = t.args_schema.model_json_schema() if t.args_schema else {}
        props = list((schema.get("properties") or {}).keys())
        print(f"  {t.name:18s} 参数={props} | {t.description[:40]}")
