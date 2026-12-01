r"""第 8 周 · 段 4a：把 week03 的 13 个工具暴露成 MCP server。

设计：
- 工具实现完全复用 agent_core/agent/tools（不重写逻辑）
- 每个 MCP 工具 = 一层薄包装，把 (ok, text) 转成字符串
- schema 由函数签名 + 类型标注自动生成（MCP 2.x 的行为）

启动（一般由 client 拉起，不需要手动跑）：
    E:\agent-learn\env\python.exe mcp_server.py
"""
from __future__ import annotations

import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

from agent_core.agent import tools as agent_tools       # noqa: E402

server = MCPServer(
    "agent_tools",
    description="通用 agent 的 13 个工具: 时间/计算/天气/代码/文件/图片/记忆/笔记/联网",
)



def _call(name: str, **kwargs) -> str:
    """统一入口：失败也返回字符串（让模型能自己纠错），不抛异常。"""
    try:
        ok, text = agent_tools.call_tool(name, kwargs)
    except Exception as exc:                                # noqa: BLE001
        return f"ERROR: {type(exc).__name__}: {exc}"
    return text if ok else f"ERROR: {text}"



@server.tool(description="返回当前本地日期和时间。用户问现在几点、今天几号时调用。")
def get_time() -> str:
    return _call("get_time")



@server.tool(description="计算数学表达式，支持 + - * / // % ** 和括号。简单精确计算用它，复杂逻辑用 python_exec。")
def calculator(expression: str) -> str:
    return _call("calculator", expression=expression)



@server.tool(description="查询城市实时天气（温度、体感、湿度、风力）。用户问天气、气温、要不要带伞时调用。")
def get_weather(city: str) -> str:
    return _call("get_weather", city=city)



@server.tool(description="执行一段 Python 代码并返回输出。需要精确计算、统计、数据处理、验证想法时调用，不要心算。")
def python_exec(code: str, timeout: int = 15) -> str:
    return _call("python_exec", code=code, timeout=timeout)



@server.tool(description="读取仓库内的文本文件内容。查看本地代码、笔记、说明书时调用。")
def read_file(path: str, max_chars: int = 3000) -> str:
    return _call("read_file", path=path, max_chars=max_chars)



@server.tool(description="列出仓库内某个目录的文件与子目录。不确定文件在哪时先调用它。")
def list_dir(path: str = ".") -> str:
    return _call("list_dir", path=path)



@server.tool(description="把内容写入文件（只能写 scratch/ 目录）。用户要求保存结果、生成报告时调用。")
def write_file(path: str, content: str) -> str:
    return _call("write_file", path=path, content=content)



@server.tool(description="读取图片的基本信息（宽、高、格式、字节数）。")
def image_info(path: str) -> str:
    return _call("image_info", path=path)


@server.tool(description="记住一条关于用户的长期事实（姓名、偏好、目标、环境）。key 用小写英文。")
def remember(key: str, value: str) -> str:
    return _call("remember", key=key, value=value)


@server.tool(description="回忆之前记住的关于用户的事实。用户问“我是谁”“我的偏好”时调用。")
def recall(query: str = "") -> str:
    return _call("recall", query=query)


@server.tool(description="在本地笔记里搜索相关段落（BM25）。问题涉及 asyncio、AI Agent 路线等本地资料时优先用它。")
def search_notes(query: str, top_k: int = 3) -> str:
    return _call("search_notes", query=query, top_k=top_k)


@server.tool(description="联网搜索，返回标题、真实链接、摘要。需要最新信息时先用它，不要凭记忆回答。")
def web_search(query: str, max_results: int = 5, engine: str = "sogou",
               resolve_links: bool = True) -> str:
    return _call("web_search", query=query, max_results=max_results,
                 engine=engine, resolve_links=resolve_links)


@server.tool(description="抓取网页正文纯文本。搜索摘要不够、需要原文细节时调用。")
def fetch_url(url: str, max_chars: int = 3000) -> str:
    return _call("fetch_url", url=url, max_chars=max_chars)


if __name__ == "__main__":
    server.run("stdio")