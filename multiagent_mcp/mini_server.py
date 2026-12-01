r"""最小 MCP 服务端：暴露 add / echo 两个工具，stdio 传输。

启动方式（一般由 client 自动拉起，不需要手动跑）：
    E:\agent-learn\env\python.exe mini_server.py
"""
from mcp.server.mcpserver import MCPServer

server = MCPServer("mini-server")



@server.tool()
def add(a: int, b: int) -> int:
    """两数相加。"""
    return a + b

@server.tool()
def echo(text: str) -> str:
    """原样返回输入文本。"""
    return text

if __name__ == "__main__":
    server.run("stdio")