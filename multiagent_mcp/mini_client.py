"""最小 MCP 客户端：拉起 server 子进程，列出工具并调用。"""
import asyncio
import sys
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters

SERVER = Path(__file__).resolve().parent / "mini_server.py"



async def main() -> None:
    params = StdioServerParameters(command=sys.executable, args=[str(SERVER)])


    async with Client(params) as client:
        print("server_info:", client.server_info)

        tools = await client.list_tools()
        print("工具列表:", [t.name for t in tools.tools])
        print("add 的参数 schema:", tools.tools[0].input_schema)

        res = await client.call_tool("add", {"a": 7, "b": 8})
        print("add(7, 8) =", res.content[0].text)

        res = await client.call_tool("echo", {"text": "你好 MCP"})
        print("echo ->", res.content[0].text)



if __name__ == "__main__":
    asyncio.run(main())