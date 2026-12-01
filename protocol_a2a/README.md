# 补充模块 3 · A2A（Agent2Agent）协议实现

## 这是什么

A2A 是"一个 agent 调用另一个 agent"的标准协议，Google 提出，现在由 Linux 基金会托管。前 11 周做的都是"人 → agent"，A2A 补的是"agent → agent"这一环：

```
你的调度 agent ──A2A(JSON-RPC)──▶ 我的 agent 服务
                                   ├─ 发现：取 Agent Card
                                   ├─ 调用：message/send
                                   └─ 跟踪：tasks/get、tasks/cancel
```

用起来的前提很少：不用共享代码，也不用知道对方用什么框架，只要能说 HTTP + JSON-RPC 就行。这也是它跟"把函数 import 过来直接调"最本质的差别。

## 目录

```
protocol_a2a/
├── server.py     Agent Card + AgentExecutor（包装 week03 的 run_agent）+ FastAPI 装配
├── client.py     A2AClient：fetch_card / send / get_task / wait / cancel / ask
└── test_a2a.py   13 项验收（默认假 agent，0 成本；--live 走真实模型）
```

依赖是 `a2a-sdk 1.3.0`，官方 SDK，protobuf 底座。这条信息很关键，后面一半的坑都是它带来的。

## 实现要点

### Agent Card（发现机制）

发布在固定路径 `/.well-known/agent-card.json`，相当于名片：

```json
{
  "name": "week03-react-agent",
  "version": "1.0.0",
  "description": "基于 ReAct 循环的通用工具 Agent…",
  "supportedInterfaces": [
    {"url": "http://127.0.0.1:8100/a2a",
     "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}
  ],
  "capabilities": {"streaming": true, "pushNotifications": false},
  "defaultInputModes": ["text/plain"],
  "defaultOutputModes": ["text/plain"],
  "skills": [{"id": "tool-use", "name": "多工具任务执行", "tags": ["tools","react","chinese"]}]
}
```

a2a-sdk 1.3 的字段叫 `supportedInterfaces`，不是早期的 `url` / `preferredTransport`。我照着旧文档写的那一版，构造时直接 `ValueError`。

### AgentExecutor（把 week03 的 agent 接进来）

协议对事件顺序要求很严：先 `Task`，再状态和产物事件。

```python
class Week03AgentExecutor(AgentExecutor):
    async def execute(self, context, event_queue):
        task_id = context.task_id or str(uuid4())
        ctx_id = context.context_id or str(uuid4())

        # ① 必须先 enqueue Task（否则报 "Agent should enqueue Task before TaskStatusUpdateEvent"）
        await event_queue.enqueue_event(new_task(task_id, ctx_id, TaskState.TASK_STATE_WORKING))

        # ② 跑真正的 agent（同步代码丢线程池，别阻塞事件循环）
        result = await asyncio.to_thread(w3_loop.run_agent, self.cfg, question, 6)

        # ③ 产物（artifact）：A2A 里业务结果放这里，不放 status
        await event_queue.enqueue_event(new_text_artifact_update_event(
            task_id=task_id, context_id=ctx_id, text=result["answer"],
            artifact_id=str(uuid4()), name="answer"))

        # ④ 终态
        await event_queue.enqueue_event(TaskStatusUpdateEvent(
            task_id=task_id, context_id=ctx_id,
            status=TaskStatus(state=TaskState.TASK_STATE_COMPLETED)))
```

第 ② 步的 `asyncio.to_thread` 是第 10 周踩过坑之后的条件反射：这个 executor 跑在事件循环里，同步 agent 直接调就把整个服务卡住了。

### 装配 FastAPI

```python
handler = DefaultRequestHandler(agent_executor=Week03AgentExecutor(cfg),
                                task_store=InMemoryTaskStore(), agent_card=card)
add_a2a_routes_to_fastapi(
    app,
    agent_card_routes=create_agent_card_routes(card, card_url="/.well-known/agent-card.json"),
    jsonrpc_routes=create_jsonrpc_routes(handler, rpc_url="/a2a", enable_v0_3_compat=True),
)
```

### 客户端

我没用 SDK 自带的客户端，手写一个纯 HTTP 的 `A2AClient`，就为了把协议看清：

```python
c = A2AClient("http://127.0.0.1:8100")
c.card["name"]              # 先发现
task = c.send("现在几点了")   # message/send → Task
task = c.wait(task["id"])    # 轮询到终态
text = task["artifacts"][0]["parts"][0]["text"]
```

这段代码还有个副作用：它顺手证明了互操作性——不用 Python 也能对接，只要会说 HTTP 和 JSON-RPC。

## 实测

### 验收（假 agent，0 成本）

```
=== A. Agent Card ===        5/5 PASS（名称/版本/JSONRPC 接口/技能/streaming 能力）
=== B. message/send ===      4/4 PASS（返回 task、completed、有 artifact、有文本）
=== C. tasks/get ===         1/1 PASS（查到同一任务）
=== D. 错误处理 ===           2/2 PASS（-32001 任务不存在、-32601 方法不存在）
=== E. tasks/cancel ===      1/1 PASS（已完成任务返回 -32002）
=== 结果：13/13 通过 ===
```

13 项全过，全程不烧 token。

### 真实跨进程调用

```
$ python client.py "现在几点了？顺便算 128*64"
发现 agent: week03-react-agent v1.0.0
  RPC 地址: http://127.0.0.1:8100/a2a
  技能: ['tool-use']

任务: 39a76d4d-... | 状态: completed | 2.26s
答案: 现在是 2026 年 11 月 15 日 11:56:52。
      128 × 64 = 8192
```

### 状态机与错误码

任务状态走 `working` → `completed` / `failed` / `canceled`。错误码一共用到四个：任务不存在是 `-32001 Task not found`，方法不存在是 `-32601 Method not found`，已完成的任务不可取消回 `-32002 Task cannot be canceled`，版本不匹配是 `-32009 VERSION_NOT_SUPPORTED`。

## 出现的错误和修正

a2a-sdk 1.3 是 protobuf 底座，这事一开始完全没料到。`AgentCard.model_fields` 不存在，`TextPart` 也导不进来。查了半天才明白要换路子：字段信息从 `DESCRIPTOR.fields` 看，构造用 `new_text_part()` 这类 helper。

方法名是 gRPC 风格的，`message/send` 直接回 `-32601`。两个办法，开 `enable_v0_3_compat=True`，或者改用 `SendMessage`。

AgentCard 里没有 `url` / `protocol_version` 这两个字段，硬写构造就 `ValueError`，得用 `supported_interfaces=[AgentInterface(...)]`。而版本号还必须跟 handler 一致，对不上就报 `A2A version '0.3' is not supported… Expected '1.0'`，卡里写 `protocol_version="1.0"` 才行。

事件顺序那个坑报错信息倒是很直白：`Agent should enqueue Task before TaskStatusUpdateEvent`，executor 里先 `new_task(...)` 就好。还有个小的：role 大小写，v0.3 兼容层要用小写 `"user"`，写成大写会提示 `Input should be 'agent' or 'user'`。

## 这个补充证明了什么

协议是真落地了，不只是"能跑"——Card → JSON-RPC → Task → Artifact 每一步都按规范形状走。互操作性也验证了，客户端是纯 HTTP 手写的，任何语言、任何框架都能接。可观测这块能衔接上，A2A 只是传输层，服务内部还是第 9 周的 trace、第 11 周的限流和防线，一层都不用重写。边界也清楚了：业务结果放 `artifact`，状态放 `status`，这是 A2A 与普通 REST 最容易搞混的地方——我一开始也想把答案塞 status 里。

## 复现

```powershell
cd E:\agent-learn\protocol_a2a
$env:PYTHONUTF8="1"; $env:PYTHONIOENCODING="utf-8"

# ① 起服务（终端 1）
E:\agent-learn\env\python.exe -m uvicorn server:app --port 8100

# ② 客户端调用（终端 2）
E:\agent-learn\env\python.exe client.py "现在几点了？顺便算 128*64"

# ③ 看名片
curl.exe -s http://127.0.0.1:8100/.well-known/agent-card.json

# ④ 验收
E:\agent-learn\env\python.exe test_a2a.py          # 假 agent（0 成本）
E:\agent-learn\env\python.exe test_a2a.py --live   # 真 agent
```

## 下一步可以做什么

流式还没做，得实现 `message/stream`，SSE 一路推 `TaskStatusUpdateEvent`，边跑边给。多 agent 协作也想试试，两个 A2A 服务互相调用，一个查资料一个算数，做一次真实的 agent 间编排。持久化方面 `InMemoryTaskStore` 该换 SQLite，现在服务一重启任务就查不到了。最后是鉴权，卡里声明 `securitySchemes`，客户端带 Bearer token。
