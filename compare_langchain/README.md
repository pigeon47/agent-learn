# 补充模块 2 · 拿 LangChain 重做一遍（不替换手写基线）

## 我为什么要做这一遍

手写 ReAct 循环（第 3 周那个）好处是每一步都在我手里，能打断点、能加日志、能自己决定什么时候重试。LangChain 的好处是代码量能少一半以上。两个说法都对，问题是我不知道该在什么时候选哪个，所以干脆把同一批题用框架再跑一遍，看差在哪。

只有一个前提：不替换现有的 `llm.py`、13 个工具、三层防线。这一遍纯粹是照镜子，做一份能跑的最小实现。

## 目录

```
compare_langchain/
├── tools.py          3 个手写 LangChain 工具（演示用，内部复用 week03 call_tool）
├── build_tools.py    ★ 把 week03 的 13 个工具自动转成 LangChain StructuredTool
├── agent_lc.py       create_agent + ChatOpenAI（DeepSeek，默认挂 13 个工具）
├── bench_compare.py  手写 vs LC 公平对比 → results/compare.csv
└── results/compare.csv
```

## 三个绕不开的实现细节

### 版本变了，别照抄教程

LangChain 1.5 已经把 `AgentExecutor` 删了，而网上大量教程还在教它。我第一天就是照着老教程写的，import 直接报错。1.x 的入口是 `create_agent`，底座是 LangGraph：

```python
from langchain.agents import create_agent           # 1.x 的入口（LangGraph 底座）
from langchain_openai import ChatOpenAI             # OpenAI 协议，DeepSeek 兼容

llm = ChatOpenAI(model=cfg["model"], api_key=cfg["api_key"],
                 base_url=cfg["base_url"], temperature=0.0, max_retries=2)
agent = create_agent(llm, TOOLS, system_prompt=SYSTEM_PROMPT)
out = agent.invoke({"messages": [{"role": "user", "content": q}]})
```

顺便记一句：DeepSeek 走 OpenAI 协议时，`base_url` 末尾不要再加 `/v1`，直接用配置里的根地址。

### 13 个工具怎么自动搬过去

手写版的工具是 OpenAI 风格的 JSON Schema，LangChain 要的是 pydantic 模型。手工写 13 个太蠢，用 `create_model` 动态生成：

```python
def _build_args_model(name: str, params: dict):
    fields = {}
    for pname, spec in (params.get("properties") or {}).items():
        typ = _TYPE_MAP.get(spec.get("type"), Any)
        if pname in required:
            fields[pname] = (typ, Field(..., description=desc))
        else:
            fields[pname] = (typ, Field(default=spec.get("default"), description=desc))
    return create_model(f"{name}_Args", **fields)          # 无参工具也要建空模型

StructuredTool.from_function(func=_run, name=name, description=desc,
                             args_schema=args_model)
```

无参工具也要建一个空的 `args_schema`，不建的话框架那边参数会显示成 `kwargs`，调起来对不上。

### 结果怎么归一化

两边返回的结构完全不一样，得先摊平成同一套字段才能比。取答案不能直接拿 `messages[-1]`，那条很可能就是「我要调工具」的 AIMessage，得倒着找第一条没有 `tool_calls` 的：

```python
# 取答案：倒序找第一条"没有 tool_calls"的 AIMessage
for m in reversed(messages):
    if m.__class__.__name__ == "AIMessage" and not getattr(m, "tool_calls", None):
        answer = str(m.content).strip(); break
```

token 也不在你以为的地方，`usage` 里没有，在 `response_metadata["token_usage"]` 里，而且得多轮逐条累加：

```python
# token 不在 usage，在 response_metadata["token_usage"]，且要逐条累加
tu = (m.response_metadata or {}).get("token_usage") or {}
```

## 公平对比：两边都挂 13 个工具

命令是 `python bench_compare.py --n 3`。

| 指标 | 手写 loop | LangChain | 差异 |
|---|---|---|---|
| 工具序列一致 | 3/3 | 3/3 | 行为等价 |
| 平均 prompt token | 3427 | 3035 | LC 少 11%（因为系统提示词更短，非框架优势） |
| 平均耗时 | 1.88 s | 1.96 s | 持平 |
| 实现代码行数 | 291 行（loop 138 + llm 153） | 102 行（agent_lc 61 + tools 40） | LC 少 65% |

逐条的 prompt token：

```
[time]  手写 3395 → LC 3073
[calc]  手写 3417 → LC 3023
[both]  手写 3460 → LC 3069
```

第一次跑的时候我给的是一份不公平的数据：LC 版只挂了 3 个工具，prompt token 913 对上手写的 3426，差 3.7 倍，看着像框架省了大钱。把工具补齐到 13 个之后差距缩到 11%。这件事记住一条就够：对比实验必须控制变量，不然结论是假的。

## 框架替我做了什么，又拿走了什么

循环编排那块是真省事。`tool_calls` 分发、消息拼装、一轮轮往下推，框架全包了，我只写了 102 行。

可观测性是第一个丢掉的东西。手写版有 week09 的四级 span（run / step / llm / tool），框架版一条都进不去。实测证据很干净：LC 版跑 3 条题、7 次模型调用，`observability/runs/trace.jsonl` 没有任何新增记录。框架不会主动往我的体系里写。

重试也是。手写版是自己实现的 1s→2s→4s 指数退避；框架只有 `max_retries` 一个开关，退避曲线和判据都不由我定。

安全三层防线（输入过滤 + system prompt + 输出改写）在框架版里只剩 `system_prompt` 一层，另外两层没地方挂。流式 SSE 也一样，想控制每条事件得改用 `astream_events`，比手写绕得多。

还有两个隐性成本。调试上，手写版每步能断点、能加日志，框架版出错时栈深在框架内部，得一路翻进去看。升级风险上，1.5 直接移除 `AgentExecutor` 就是个现成的例子，教程大面积过时，攒下来的知识说废就废。

## 出现的错误和修正

坑 1：版本跨度。教程用 `AgentExecutor`，1.5 里已经没有，改用 `create_agent`。

坑 2：DeepSeek 走 OpenAI 协议时 `base_url` 末尾别加 `/v1`。

坑 3：取最终答案。`messages[-1]` 可能是「要调工具」的那条，得倒序找没有 `tool_calls` 的 `AIMessage`。

坑 4：token 统计。`usage` 里没有，在 `response_metadata["token_usage"]` 里。

坑 5：无参工具。参数显示成 `kwargs`，得建空的 `args_schema`。

坑 6：对比不公平。工具数不同直接造出 3.7 倍差距，两边都挂 13 个工具才有意义。

## 结论

原型验证阶段，或者要快速接一堆现成组件（vectorstore / loader / memory），用 LangChain，省下来的时间是真的。反过来，如果项目需要细粒度可观测、需要自己的安全防线、需要自定义重试和流式控制，那就手写——本项目现在就是这条路。团队协作、要标准化抽象、生态集成多的场景可以上 LangChain，但 trace 和安全得挂在框架外层，别指望框架替你做。学习 Agent 原理更要用写的，不自己写一遍，你不知道框架在替你做什么。

说到底，LangChain 省的是编排样板代码，代价是那一层你看不见的东西。这个项目的选择是手写主链路，框架按需局部用。

## 复现

```powershell
cd E:\agent-learn\compare_langchain
$env:PYTHONUTF8="1"; $env:PYTHONIOENCODING="utf-8"

# 工具转换自检（0 成本）
E:\agent-learn\env\python.exe build_tools.py

# 单题试跑
E:\agent-learn\env\python.exe agent_lc.py "现在几点了？顺便算 128*64"

# 公平对比（3 条题，约 10 次调用）
E:\agent-learn\env\python.exe bench_compare.py --n 3
```
