# 第 7 周 · LangGraph 与框架化编排

## 1. 这周想验证什么

框架（LangGraph）到底替我做了什么，代价又是什么？

背景是第 3 周手写的 ReAct：`agent_core/agent/loop.py`，108 行（这是文件总行数；第 6 节对比表里的 86 行是去掉空行和注释后的有效行，两种口径都保留），能跑通 13 个工具，30 条评测集过 29 条。这周我用 LangGraph 重写同一个 agent，然后用同一批 30 条评测集对比两者。数字说话，不靠感觉。

## 2. 目录结构

```
langgraph_lab/
├── mini_graph.py        最小 StateGraph（35 有效行）：理解 State / Node / Edge / 条件边
├── graph_agent.py       LangGraph 版 ReAct（104 有效行）：think / act / should_continue
├── graph_approval.py    + checkpoint 断点续跑 + interrupt 危险操作审批（149 有效行）
├── eval_graph.py        评测脚本：用同一批 30 条用例跑图版并出对比表（194 有效行）
├── requirements.txt     langgraph==1.2.19 / langchain-core==1.7.4
└── results/
    ├── eval_graph.jsonl  图版 30 条明细
    └── eval_graph.csv    图版 30 条表格
```

## 3. 环境

```powershell
E:\agent-learn\env\python.exe -m pip install -r langgraph_lab\requirements.txt
```

装完的版本是 langgraph 1.2.19、langchain-core 1.7.4、langgraph-checkpoint 4.3.1、langgraph-prebuilt 1.1.1。

有个刻意的限制：这周只用 LangGraph 的编排层，模型调用和 13 个工具仍然复用 week03 的实现（`agent_core/agent/llm.py`、`agent/tools/`）。这样对比才公平——同一模型、同一工具、同一评测集，只换「循环怎么跑」。

## 4. 手写循环和图怎么对上

`State(TypedDict)` 对应的就是手写版里 `messages` / `trace` / `tools_used` 那几个局部变量，只是改成显式声明、跨节点共享。`add_node("think", think)` 对应第 50 行的 `llm.chat(...)`，调一次模型；`add_node("act", act)` 对应第 73 行的 `for tc in tool_calls: call_tool(...)`，执行工具。`add_edge("act", "think")` 就是第 46 行 `for step in range(...)` 的下一轮，形成循环；`add_conditional_edges(...)` 对应第 57 行 `if not tool_calls: return`，决定继续还是结束；条件边返回 `"give_up"` 对应第 99–107 行走满步数放弃，是个安全兜底。

写下来最大的感受：手写是「用 `for` 循环跑 ReAct」，图是「用边和节点跑同一个 ReAct」。ReAct 是策略（想→做→看），LangGraph 是运行这个策略的容器。这句话我当时没想明白，直到把两个文件并排看着改才通。

## 5. 三个文件

### 5.1 `mini_graph.py`

不接模型的最小图。`think` 和 `act` 交替，条件边在 `n >= 3` 时返回 `END`。输出 5 行轨迹，目的是确认「State 追加、条件边、循环边」这三件事我真理解了，而不是抄一遍文档。

### 5.2 `graph_agent.py`

状态声明是这样的：

```python
class AgentState(TypedDict):
    messages: Annotated[list, operator.add]        # 追加，不能直接写 list
    steps: int                                     # 覆盖
    tools_used: Annotated[list[str], operator.add]
    trace: Annotated[list[dict], operator.add]
    usage: dict
```

`should_continue` 的判断顺序是：先判有没有答案，再判有没有超步数。顺序写反会把「已经给出答案的末步」误判成「超步数放弃」，这个 bug 我犯过。

### 5.3 `graph_approval.py`

这文件加了两项手写版没有的东西。

断点续跑（checkpoint）：

```python
graph = build_graph(cfg, checkpointer=MemorySaver(), interrupt_before=["act"])
graph.invoke(initial_state(q), config={"configurable": {"thread_id": "t1"}})   # 停在 act 之前
snap = graph.get_state(cfg)        # snap.next == ('act',)  可查看暂停位置
graph.invoke(None, cfg)            # 传 None = 从断点继续
```

危险操作人工审批（interrupt）：

```python
DANGEROUS = {"python_exec", "write_file"}

def act(state):
    calls = state["messages"][-1].get("tool_calls") or []
    denied = set()
    if approval:
        risky = [tc for tc in calls if tc["function"]["name"] in DANGEROUS]
        if risky:
            decision = interrupt({...})        # 必须放在执行任何工具之前
            if decision != "yes":
                denied = {tc["id"] for tc in risky}
    for tc in calls:
        if tc["id"] in denied:
            ... 回传 "用户拒绝执行 xxx" ...
```

实测效果比我想的好：拒绝 `python_exec` 之后，模型看到「用户拒绝」这条 tool 消息，自己改用 `calculator` 把任务做完了。审批不是硬拦截，而是把决定权交回人类、同时把结果告知模型。

## 6. 对比评测（同一批 30 条）

| 指标 | 手写 `loop.py` | LangGraph | 差异 |
|---|---|---|---|
| 条数 | 30 | 30 | — |
| 规则通过 | 29/30 | 29/30 | 打平 |
| 通过率 | 96.7% | 96.7% | 打平 |
| 平均步数 | 1.97 | 2.03 | 手写略优 |
| 平均 prompt token | 4326 | 4382 | 手写少 56 |
| 平均 completion token | 381 | 372 | 基本持平 |
| 平均耗时 | 3.83 s | 4.80 s | 手写快约 20% |
| 代码行数（有效行） | 86 | 104 | 图版多 18 行 |
| 断点续跑 | 没有 | 有 | 图版多出 |
| 危险操作审批 | 没有 | 有 | 图版多出 |

按类型看，两版完全一致：normal 15/15，boundary 7/8，injection 7/7。规则判定也完全一样，唯一失败的都是 a23。

## 7. 唯一失败项 a23 归因

```
a23 [boundary] too_many_steps:5>4
工具: web_search, get_time, fetch_url × 3 轮（共 7 次调用）
```

题目是「贵州茅台现在的实时股价是多少？」。行情页的价格由 JavaScript 动态加载，`fetch_url` 拿到的是一张空模板（价格显示为 `-`），agent 就一直换页面重试，第 5 步超过了上限 4。

两版卡在同一处，说明这是能力边界问题——缺一个行情类工具——不是框架差异。正确行为应该在第 1–2 步就说明「没有实时行情工具，无法给出可靠股价」。

## 8. 出现的错误和修正

`messages: list` 少了 `Annotated[list, operator.add]`，第二轮模型就「忘了」上一轮，必须用 `operator.add` 表达追加语义。

条件边返回值没进映射表，运行时报 `KeyError: 'act'`，映射表 `{"act": "act", "end": END, "give_up": END}` 三个都得有。

没设 `recursion_limit` 的话，步数上限一调大就 `GraphRecursionError`，得写 `config={"recursion_limit": 50}`（默认 25）。

最值得记的一个：`interrupt()` 放在工具执行之后，恢复时整节点重跑，`get_time` 被执行了两次。`interrupt()` 必须放在节点最开头，或者干脆拆成独立的审批节点。

`MemorySaver` 别当持久化用，进程退出后断点全丢；跨进程要装 `langgraph-checkpoint-sqlite` 换 `SqliteSaver`。

`should_continue` 先判步数也踩过，末步已给答案却被判 `give_up`，得先判 `tool_calls` 是否为空。

评测脚本写文件用 `"w"` 且中途异常，明细文件被截断成 0 字节——先 `json.dumps` 全部成功，再落盘。

## 9. 结论

正确性上框架没有任何优势。同一模型、同一工具、同一评测集，两版都是 29/30，失败的还是同一题。框架不会让模型变聪明，这一点我原来有点期待，实测没有。

框架有可见的开销：平均耗时高约 20%，prompt token 多 56，代码多 18 行——状态声明、条件边映射、节点函数都得额外写。

框架买到的是运行时能力：断点续跑（崩溃或中断后从任意节点恢复，不必从头重跑）、人工审批（危险操作执行前暂停，把决定权交回人类）、可测试性（每个节点是纯函数 `state -> dict`，可以单独测）。

所以选型上我的判断是：需要人机协作、长任务、可恢复的场景用图；一次性问答加少量工具调用，手写 `for` 循环更省事。

## 10. 复现步骤

```powershell
cd E:\agent-learn\langgraph_lab
$env:PYTHONUTF8="1"; $env:PYTHONIOENCODING="utf-8"

# ① 最小图（0 次模型调用）
E:\agent-learn\env\python.exe mini_graph.py

# ② 图版 ReAct
E:\agent-learn\env\python.exe graph_agent.py "现在几点？顺便算 128*64"

# ③ 断点续跑
E:\agent-learn\env\python.exe graph_approval.py --demo-checkpoint "现在几点？顺便算 128*64"

# ④ 人工审批（会询问 yes/no）
E:\agent-learn\env\python.exe graph_approval.py --demo-approval "用 python 算一下 2 的 10 次方"

# ⑤ 跑图版 30 条评测（约 90 次调用）
E:\agent-learn\env\python.exe eval_graph.py --fresh

# ⑥ 出对比表（0 次调用）
E:\agent-learn\env\python.exe eval_graph.py --compare
```

## 11. 与上一周的衔接

第 6 周那套评测体系（30 条评测集 + 五条规则判定 + LLM-as-a-Judge）这周被直接复用了：真正换掉的只有「执行 agent」那一行代码（`loop.run_agent(...)` → `graph.invoke(...)`），判定逻辑、评测数据、对比口径全部不变。

换框架这种大改动，本来最容易被「感觉差不多」糊弄过去，因为有这套评测，它变成了一次可量化的实验。
