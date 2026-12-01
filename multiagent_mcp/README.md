# 第 8 周 · 多智能体与 MCP 工具协议

## 我想搞清楚的两件事

这周只想回答两个问题。多个 agent 分工，真的比单个 agent 更好吗？MCP 到底解决了什么——工具为什么非得"跨进程"暴露出去？

第一问用段 2–3 的三角色流水线来试，第二问用段 4 把 13 个工具 MCP 化，段 5 拿同一批评测数据收口。

## 目录结构

```
multiagent_mcp/
├── mini_server.py      段1  最小 MCP 服务端（add / echo）
├── mini_client.py      段1  最小 MCP 客户端（stdio，列工具 + 调用）
├── roles.py            段2  三角色：research / write / review + pipeline()
├── graph_team.py       段3  LangGraph 编排三角色（含返工边）
├── mcp_server.py       段4  13 个工具 MCP 化
├── mcp_agent.py        段4  通过 MCP 调工具跑 ReAct（含重试、usage 统计）
├── eval_mcp.py         段5  对比评测：手写直连 vs MCP 版
├── requirements.txt    mcp==2.3.0 / langgraph==1.2.19 / langchain-core==1.7.4
└── results/
    ├── eval_mcp_jsonl  10 条明细
    └── eval_mcp_csv    10 条表格
```

`results/` 里那两个文件名少了一个点，本来该是 `eval_mcp.jsonl` / `eval_mcp.csv`。原因是 `OUT` / `CSV` 常量写成了 `"eval_mcp_jsonl"`。功能没受影响，纯命名笔误。

## 环境

```powershell
E:\agent-learn\env\python.exe -m pip install -r multiagent_mcp\requirements.txt
```

版本是 mcp 2.3.0、langgraph 1.2.19、langchain-core 1.7.4。

mcp 2.x 跟 1.x 的 API 不兼容，`FastMCP` 改名成了 `MCPServer`。照 1.x 的写法导包，报的就是 `ModuleNotFoundError`：

```python
# 1.x（会报 ModuleNotFoundError）
from mcp.server.fastmcp import FastMCP

# 2.x（本周使用）
from mcp.server.mcpserver import MCPServer
```

## 段 1：MCP 协议最小验证

服务端 `mini_server.py`：

```python
from mcp.server.mcpserver import MCPServer

server = MCPServer("mini-server")

@server.tool()
def add(a: int, b: int) -> int:
    """两数相加。"""
    return a + b

if __name__ == "__main__":
    server.run("stdio")
```

客户端 `mini_client.py`：

```python
from mcp import Client
from mcp.client.stdio import StdioServerParameters

params = StdioServerParameters(command=sys.executable, args=[str(SERVER)])
async with Client(params) as client:
    tools = await client.list_tools()
    res = await client.call_tool("add", {"a": 7, "b": 8})
    print(res.content[0].text)          # 15
```

跑出来的样子：

```
server_info: name='mini-server' ...
工具列表: ['add', 'echo']
add 的参数 schema: {'type': 'object', 'properties': {'a': {...}, 'b': {...}}, 'required': ['a', 'b']}
add(7, 8) = 15
```

这里有个认识值得记一下：`input_schema` 是函数签名加类型标注自动生成的，等价于 week03 手写的 `SPECS["parameters"]`。也就是说以前那份手写 schema，协议层能替我生成。

## 段 2：三角色流水线

研究员 `research()` 只干一件事，调工具查资料产出事实清单，约束是每条一行、带来源，找不到就写"未找到"。撰稿人 `write()` 依据资料写稿，只能用资料里的内容，不许补数字。审校 `review()` 只挑错，输出 JSON，字段是 `verdict` / `score` / `issues`。

实测题目是「asyncio.gather 的 return_exceptions 怎么用」：

```
[研究员] 事实清单（700 字，6 条，每条带来源，如"笔记《asyncio函数速查手册》一、3"）
[撰稿人] 第 1 稿（359 字）
[审校] verdict=pass score=4
       issues=['未说明顺序对应关系在异常项上是否成立',
               '示例中 sem 未定义，读者需自行推断为 Semaphore',
               '未提及 CancelledError 也会作为结果返回']
各轮得分: [4] | verdict: ['pass']
```

审校的价值就在这：它给了 `pass`，同时挑出 3 个真实缺陷。像"示例里 sem 未定义"这种，写稿的人自己很难发现——我写的时候脑子里默认读者知道那是 Semaphore。

## 段 3：LangGraph 编排

```
START → [research] → [write] → [review] ─┬─ pass   → END
                        ↑                 │
                        └─────────────────┴─ revise（未到轮次上限）
```

State 长这样：

```python
class TeamState(TypedDict):
    topic: str
    notes: str
    draft: str
    issues: list[str]
    rounds: int
    final: str
    history: Annotated[list[dict], operator.add]
    trace: Annotated[list[dict], operator.add]
```

返工判断放在条件边里：

```python
def route(state: TeamState) -> str:
    if state.get("final"):            return "end"      # 审校通过
    if state["rounds"] >= max_steps:  return "end"      # 轮次用完
    return "write"                                      # 打回重写
```

实测题目换成「用一句话说明量子计算的原理」，因为它第一轮基本过不了：

```
[研究员] 事实清单（531 字）
[审校] 共 2 轮 / 走了 2 次审查
  round 1: verdict=revise score=3 issues=3 条
  round 2: verdict=pass   score=5 issues=0 条
轨迹: ['researcher', 'writer', 'reviewer', 'writer', 'reviewer']
```

这里有个判据我一直留着用：两轮的 `score` / `issues` 必须不一样。完全一样就说明审校意见没回灌，状态键写错的时候这事是静默发生的，图照样跑完。

## 段 4：13 个工具 MCP 化

做法是不重写任何工具逻辑，只加一层薄包装：

```python
from agent_core.agent import tools as agent_tools

def _call(name: str, **kwargs) -> str:
    ok, text = agent_tools.call_tool(name, kwargs)
    return text if ok else f"ERROR: {text}"

@server.tool(description="返回当前本地日期和时间。用户问现在几点时调用。")
def get_time() -> str:
    return _call("get_time")

@server.tool(description="计算数学表达式…")
def calculator(expression: str) -> str:
    return _call("calculator", expression=expression)
# …共 13 个
```

13 个工具都来自 week03 那 7 个文件：

| week03 文件 | 工具 | 数量 |
|---|---|---|
| `basic.py` | `get_time` `calculator` `get_weather` | 3 |
| `code.py` | `python_exec` | 1 |
| `files.py` | `read_file` `list_dir` `write_file` | 3 |
| `media.py` | `image_info` | 1 |
| `memory.py` | `remember` `recall` | 2 |
| `notes.py` | `search_notes` | 1 |
| `web.py` | `web_search` `fetch_url` | 2 |
| 合计 | | 13 |

客户端 `mcp_agent.py` 跟 week03 相比只差两处：

```python
tools = await client.list_tools()                # 1. 工具清单来自 server
specs = to_openai_tools(tools.tools)             #    MCP schema -> OpenAI tools

res = await client.call_tool(name, args)         # 2. 调用走协议
text = res.content[0].text
```

跑起来的样子：

```
MCP server 暴露了 13 个工具:
  get_time []   calculator ['expression']   get_weather ['city']  …

[问题] 上海现在多少度？顺便算 128*64
  [step1] MCP 调用 get_weather({'city': '上海'}) -> {"temp_c": 18.1, ...}
  [step1] MCP 调用 calculator({'expression': '128*64'}) -> {"value": 8192}
[答案] 上海现在 18.1°C…带把伞比较稳妥。128 × 64 = 8192
[工具] ['get_weather', 'calculator'] | 步数 2
```

连接复用是被评测逼出来的：把 `run()` 拆成 `_run(client, ...)` 加 `run(..., client=None)`，批量评测时开一次 `Client` 跑完 10 条，省掉 10 次握手。

## 段 5：对比评测

同一批 10 条 normal 用例，手写直连和 MCP 版各跑一遍：

| 指标 | 手写直连（week03） | MCP 版（week08） | 差异 |
|---|---|---|---|
| 条数 | 10 | 10 | — |
| 规则通过 | 10/10 | 10/10 | 打平 |
| 平均步数 | 2.10 | 2.10 | 打平 |
| 平均 prompt token | 3747 | 3788 | +41（schema 自动生成略长） |
| 平均 completion token | 188 | 188 | 打平 |
| 平均耗时 | 2.97 s | 3.70 s | +25%（协议往返 + 序列化） |

MCP 版逐条耗时：

```
a01 6.39s（首次握手 + 天气接口慢）  a02 1.87  a03 1.64  a04 1.99  a05 9.57
a06 6.03s                           a07 3.87  a08 1.83  a09 1.61  a10 2.16
```

判定结果不同的题目：无。

## 结论

多 agent 对质量是有帮助的。审校角色能挑出写作者自己发现不了的问题，比如那个没定义的 `sem`。但对正确率没有可测的提升，10/10 已经是上限，没啥空间。代价是调用次数大约 3 倍。

MCP 改变的是工具怎么暴露、怎么调用：解耦（换框架不用改工具）、权限隔离（server 可以跑低权限账号）、复用（一套工具给多个 agent 用）。它没改变的是模型能力——通过数、步数、token 几乎不动，耗时代价 +25%。

所以 MCP 是连接方式的升级，不是能力的升级。它的价值在工程侧，不在效果侧。

## 出现的错误和修正

mcp 2.x 的导包是第一个坑，`from mcp.server.fastmcp import FastMCP` 直接 `ModuleNotFoundError`，得换 `from mcp.server.mcpserver import MCPServer`。相关的还有 `tools.tools[0].inputSchema` 报 `AttributeError`，Python 属性是 `input_schema`，驼峰只出现在 JSON 里。

几个纯手滑的：`except json.JSONDecodeError():` 加了括号，正常路径不报错，走到异常路径才崩 `TypeError`，去掉括号就对了；`messages.append("message")` 把字符串塞进了消息列表，应该是 `messages.append(message)`；`return` 缩进跑到 `for` 里面，只跑 1 步就返回"未完成"，得让它跟 `for` 同级；`sys.path.isnert(...)` 拼错，报 `AttributeError: 'list' object has no attribute 'isnert'`。

`"note"` / `"nodes"` 这种键名错最麻烦，状态静默丢失，LangGraph 不报错，跑出来的结果就是"审校意见怎么没生效"。我的办法是键名跟 `TypedDict` 声明一字不差地对。

DeepSeek 偶发 `HTTP500` 会中断整批评测，所以加了重试：5xx 退避重试，4xx 立即失败。`FIELDS` 里把 `completion_tokens` 写成 `complection_tokens`，前面 10 条全白跑，写 CSV 时才抛 `ValueError`——后来一律先跑 `--limit 1` 验证。docstring 里直接写 `E:\agent-learn` 会出 `SyntaxWarning: invalid escape sequence '\e'`，docstring 前加 `r`。

## 复现步骤

```powershell
cd E:\agent-learn\multiagent_mcp
$env:PYTHONUTF8="1"; $env:PYTHONIOENCODING="utf-8"

# 段1 MCP 最小验证
E:\agent-learn\env\python.exe mini_client.py

# 段2 三角色流水线
E:\agent-learn\env\python.exe roles.py "asyncio.gather 的 return_exceptions 怎么用"

# 段3 图编排（返工路径用"会失败"的题目触发）
E:\agent-learn\env\python.exe graph_team.py "用一句话说明量子计算的原理"

# 段4 MCP 版 agent
E:\agent-learn\env\python.exe mcp_agent.py --list
E:\agent-learn\env\python.exe mcp_agent.py "上海现在多少度？顺便算 128*64"

# 段5 对比评测
E:\agent-learn\env\python.exe eval_mcp.py --fresh
E:\agent-learn\env\python.exe eval_mcp.py --compare
```
