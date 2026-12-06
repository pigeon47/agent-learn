# AI Agent 项目：手写 ReAct 内核 + FastAPI 服务

一个可以在本地跑起来的 AI Agent 系统。核心的 ReAct 循环是自己写（不依赖 LangChain 之类的编排框架），接了 21 个工具，外面套一层 FastAPI 服务和单页聊天界面。

模型默认走 DeepSeek（OpenAI 兼容接口），换供应商只改配置。

---

## 能做什么

对着网页发一句话，它会自己决定要不要调工具、调哪个、调几次：

| 场景 | 举例 | 涉及的机制 |
|---|---|---|
| 查信息 + 计算 | "现在几点了？顺便算 1234*5678" | 一轮内多次工具调用 + 结果配对 |
| 生成文件 | "做一份项目周报 docx，存到 scratch/" | 文档生成工具 + 下载链接 |
| 查本地资料 | "我的笔记里 gather 怎么处理异常" | 笔记检索（BM25） |
| 执行代码 | "用 python 算 2 的 100 次方" | 沙箱内执行 + 输出回填 |
| 并行子任务 | "并行派 2 个子任务：查时间、算 128*64" | 子 Agent 调度 |
| 需要确认时提问 | "读一下 E:/Windows/win.ini" | 人机确认 |
| 中途打断 | 长回答生成中按停止 | 协作式取消 |

界面上能看到的：回答逐字输出、Markdown 与 LaTeX 实时渲染、工作过程时间线（步骤 / 工具 / 子任务）、发送键变停止键、文件产物面板与回收站、工作区与权限设置。

---

## 技术栈

Python 3.12 · FastAPI · httpx · SSE · SQLite · fastembed（bge-small-zh-v1.5）· marked + KaTeX（本地文件，无 CDN 依赖）· pytest

---

## 目录结构

```
agent_core/          Agent 内核：ReAct 循环、21 个工具、人工确认、文件回滚、子 Agent
web_service/         FastAPI 服务与前端页面（19 个接口）
llm_client/          HTTP 客户端：重试、流式、token 计量
rag/                 检索：BM25 / 向量 / RRF 混合，含评测脚本
memory/              长期记忆（SQLite）
security/            输入筛查、输出脱敏、可靠性测试
observability/       四类 span 与 trace 落盘
prompt_lab/          提示词评测集（30 题 + 规则判定 + 模型打分）
langgraph_lab/       LangGraph 对照实现
multiagent_mcp/      多 Agent 与 MCP 对照
compare_langchain/   LangChain 对照实现
protocol_a2a/        A2A 协议实现（agent-card + JSON-RPC）
notes_asyncio/       asyncio 练习
DEMO.md              演示流程
```

`env/` 是虚拟环境（未入库），`scratch/` 存放 Agent 生成的文件。

---

## 一次请求走了哪些代码

```
浏览器 static/index.html
  → POST /chat/stream                 web_service/app.py
  → loop.run_agent(...)               agent_core/agent/loop.py
  → llm.chat_stream(...)              agent_core/agent/llm.py
  → tools.call_tool("get_time", {})   agent_core/agent/tools/
  → 工具结果按 tool_call_id 写回 messages，进入下一轮
  → guards.redact_output() 过一遍输出
  → SSE 逐字推回浏览器
```

其他模块的挂载方式：`rag`、`memory` 以工具形式被调用；`observability` 在循环里埋 span；`security` 位于进入循环之前和离开循环之后；`langgraph_lab`、`compare_langchain`、`multiagent_mcp`、`protocol_a2a` 是同一任务的其他实现方式。

---

## 模块说明

### agent_core — 内核

`loop.py` 是主循环：发消息给模型 → 模型返回 `tool_calls` 就逐个执行并按 `tool_call_id` 回填 → 没有 `tool_calls` 就收尾 → 步数到上限则停下并提示需要人工介入。

工具注册分两层：每个模块提供 `SPECS`（给模型的 JSON Schema）和 `IMPL`（可执行函数），`tools/__init__.py` 汇总成一张表。加工具不用改循环，改实现不用动提示词。

21 个工具分七类：时间/计算/天气/代码执行、文件读写、删除与恢复、文档生成（docx/xlsx/pdf）、记忆（remember/recall/search_notes）、联网（web_search/fetch_url）、人机交互（ask_user）与子 Agent（delegate_tasks）。

四个和"可控"有关的设计：

- **取消**：`cancel_check` 在每步开头和流式读取的每一行都会调用，中断时把已生成的内容带出来。
- **上下文裁剪**：`trim_history` 按阈值把旧轮次压成摘要，旧内容不足 800 字符时跳过（摘要本身有固定开销）。
- **人工确认**：越权访问、敏感文件、危险操作需要用户批准；澄清类问题若无人回答则中止本轮，不替用户选择。
- **文件回滚**：写前快照到 `scratch/.trash/`，`delete_file` 为软删除，`restore_file` 可还原。

子 Agent：`delegate_tasks` 默认在本进程内并行开子 Agent（独立消息历史与 `run_id`），设置 `A2A_BASE` 后改走 A2A 协议；最多 4 个并行，子 Agent 内禁止再派。

### web_service — 服务与前端

接口包括对话、附件、产物、确认、工作区与权限、会话管理。对话默认走 `POST /chat/stream`（SSE），请求体带 `session_id` 时会把问答写入 SQLite（`web_service/sessions.db`），重启后仍可恢复；不带 `session_id` 则自动新建一个会话并在 `done` 事件里回传 id。并发用信号量限制（默认 8），排队超过 15 秒返回 429；上游 429/5xx 映射为本服务的 429/503。

前端单文件，左侧「☰ 对话」打开会话侧栏（历史列表、切换、新建、删除），`marked` 与 KaTeX 都是仓库内的本地文件：流式渲染 120ms 节流、未闭合记号自动补齐、输入框为三层叠加（镜像层定高 / 渲染层显示 / 透明 textarea 接收输入）、逐行渲染保证与源码行数一致。

### rag — 检索

三种检索方式：BM25、向量（bge-small-zh-v1.5，512 维 ONNX）、RRF 融合。原句 17 题与改写 8 题两套评测：

| 检索器 | 原句 Recall@1 | 改写 Recall@1 | 平均延迟 |
|---|---|---|---|
| BM25 | 0.9412 | 0.75 | 0.11 ms |
| 向量 | 0.9412 | 0.875 | 1.87 ms |

默认 BM25，需要语义时用混合检索。

### memory / security / observability

- **memory**：SQLite 存长期记忆，按会话隔离，只记录用户明确要求记住的内容。
- **security**：输入筛查（注入、越权指令）→ 系统提示词约束 → 输出脱敏（密钥、env 行、提示词泄露），注入用例 7/7 拦截。
- **observability**：run / step / llm / tool 四类 span 写入 `runs/trace.jsonl`，`/metrics` 与 `/runs` 提供统计；实测 LLM 调用占总耗时 99.8%。

---

## 快速开始

### 环境变量

`.env` 放在 `llm_client/` 下：

```
DEEPSEEK_API_KEY=sk-xxxx
DEEPSEEK_BASE_URL=https://api.deepseek.com
```

其他可选变量：`DEEPSEEK_MODEL`（默认 `deepseek-flash`）、`DEEPSEEK_TIMEOUT`、`MAX_CONCURRENCY`（默认 8）、`QUEUE_TIMEOUT`（默认 15）、`AGENT_WORKSPACE`、`AGENT_SESSION`、`A2A_BASE`、`REASONING_EFFORT`（默认 off）。

### 启动服务

```powershell
cd E:\agent-learn
.\start.ps1 -Open
```

脚本会先释放 8000 端口上的旧进程，设好 `PYTHONUTF8`、`MAX_CONCURRENCY`（默认 8）、`QUEUE_TIMEOUT`（默认 15），然后前台启动 uvicorn 并打开浏览器。`Ctrl+C` 停止。

其他用法：

```powershell
.\start.ps1                 # 8000 端口，带 --reload
.\start.ps1 -Port 8090      # 换端口
.\start.ps1 -NoReload       # 关热重载
```

如果提示"无法加载文件，未经数字签名"，用一次 `powershell -ExecutionPolicy Bypass -File .\start.ps1`，或对本会话放开：`Set-ExecutionPolicy -Scope Process Bypass`。

手动启动等价写法：

```powershell
cd E:\agent-learn\web_service
$env:PYTHONUTF8="1"; $env:PYTHONIOENCODING="utf-8"
$env:MAX_CONCURRENCY="8"; $env:QUEUE_TIMEOUT="15"
E:\agent-learn\env\python.exe -m uvicorn app:app --port 8000 --reload
```

浏览器打开 `http://127.0.0.1:8000/`，接口文档在 `http://127.0.0.1:8000/docs`。

### 命令行

```powershell
cd E:\agent-learn\agent_core
E:\agent-learn\env\python.exe -m agent.cli "现在几点了？顺便算 1234*5678"
```

### 可选：A2A 服务

```powershell
cd E:\agent-learn\protocol_a2a
E:\agent-learn\env\python.exe -m uvicorn server:app --port 8100
```

---

## 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/chat` | 普通问答 |
| POST | `/chat/stream` | SSE 流式问答，附带 `progress` 过程事件 |
| POST | `/chat/cancel` | 取消指定 `request_id` |
| POST | `/upload` | 上传附件（上限 10 MB） |
| GET | `/files` | 列出 `scratch/` 产物 |
| GET | `/download` | 下载产物（仅允许 `scratch/` 与 `uploads/`） |
| POST | `/files/delete` | 软删除到回收站 |
| POST | `/files/restore` | 从回收站还原 |
| GET | `/trash` | 回收站列表 |
| GET | `/pending` | 当前待回答的确认项 |
| POST | `/answer` | 提交确认答案 |
| GET/POST | `/workspace` | 查看 / 切换工作区 |
| GET/POST | `/perm` | 查看 / 切换权限档（只读、工作区修改、完全权限） |
| POST | `/pick-folder` | 调系统原生选目录对话框 |
| GET | `/browse` | 目录浏览（网页选目录用） |
| GET/POST | `/sessions` | 会话列表 / 新建会话 |
| GET/PATCH/DELETE | `/sessions/{id}` | 读取消息、改名、删除 |
| GET | `/health` | 健康检查（含工具数量与默认推理强度） |
| GET | `/metrics`、`/runs`、`/runs/{run_id}` | 观测统计与 trace 查询 |

请求体 `ChatRequest` 主要字段：`question`（1–4000 字）、`history`、`attachments`、`max_steps`（默认 6，范围 1–15）、`max_attempts`（默认 3）、`max_history_turns`（默认 5）、`reasoning_effort`（off/low/medium/high）、`request_id`、`session_id`（留空则自动新建）。

---

## 权限与工作区

三档权限在运行时切换，状态保存在 `.agent_state.json`：

| 档位 | 写 `scratch/` | 写工作区外 | 读取 | 删除 |
|---|---|---|---|---|
| 仅查看 | 否 | 否 | 是 | 否 |
| 工作区修改（默认） | 是 | 需批准 | 是 | 是（进回收站） |
| 完全权限 | 是 | 是，不再询问 | 是 | 是 |

工作区根目录可用 `AGENT_WORKSPACE` 指定，也可在网页点「工作区」用系统对话框切换。

---

## 测试

| 脚本 | 覆盖 | 结果 |
|---|---|---|
| `web_service/test_ui.py` | 页面、上传、附件、终止 | 24/24 |
| `web_service/test_docs_ask.py` | 文档生成与反问 | 25/25 |
| `web_service/test_download.py` | 下载白名单、403/404 | 15/15 |
| `web_service/test_rollback.py` | 删除、覆盖回滚、回收站 | 23/23 |
| `web_service/test_no_selfanswer.py` | 用户不回答必须中止 | 6/6 |
| `web_service/test_permissions.py` | 三档权限、目录浏览 | 22/22 |
| `web_service/test_full_perm.py` | 完全权限的确认与保持 | 16/16 |
| `web_service/test_workspace_api.py` | 切换工作区与边界 | 17/17 |
| `web_service/test_progress.py` | SSE 过程事件 | 通过 |
| `web_service/test_delegate_e2e.py` | 子 Agent 端到端 | 通过 |
| `security/test_screen_offline.py` | 输入筛查 | 15/15 |
| `security/test_reliability.py` | 重试、限流、错误映射 | 8/8 |
| `protocol_a2a/test_a2a.py` | A2A 全流程 | 13/13 |
| `protocol_a2a/test_concurrent.py` | 协议层并发 | 5/5 |

多数是离线断言，不消耗 token。

---

## 使用提示

- 改 `web_service/static/*.html` 后浏览器 Ctrl+F5 即可；改 `web_service/*.py` 看日志有无 `Reloading`；改 `agent_core/*.py` 需要手动重启（`--reload` 不监控该目录）。
- 判断进程是否为新版本：`curl.exe -s http://127.0.0.1:8000/health`，其中 `tools` 应为 21。
- Agent 生成的文件都在 `scratch/`，下载链接形如 `/download?path=scratch/xxx`。

---

## 当前不支持

- 只接入了 DeepSeek 一家供应商
- 记忆检索基于关键词，未做向量化
- 子 Agent 上限 4 个且禁止递归，角色差异靠提示词而非不同模型
- 未做多用户鉴权、限流与审计日志，定位为本地/内网部署
