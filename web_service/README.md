# 第 10 周 · 服务化：FastAPI + 前端 + Docker

## 从脚本到服务

前 9 周的产物只有我自己能跑：`python -m agent "问题"`，一次一个请求，前台阻塞，结果打在终端里。这周干的事就是把它挪到 HTTP 上——`POST /chat` 之后任何程序、任何页面都能调，不用管我这边怎么实现的。

并发是我最没底的一块。那个 agent 循环是同步的，我原以为挂到 uvicorn 上就自然并发了，实测被打脸：串行 3 次 5.64 s，并发 3 次 2.27 s，比值 0.40，差不多是一次调用的耗时，这才叫真并发。比值要接近 1.0，说明同步调用压根没离开事件循环。

看板也顺带挪了位置。以前 `python report.py` 出一份 markdown，只能人眼看，现在 `GET /metrics` 直接给 JSON，接监控省事。前端从"只能看终端"变成页面上一字一字往外冒。

## 目录结构

```
web_service/
├── app.py                服务入口：/health、/chat、/chat/stream、/、/static
├── metrics.py            看板接口：/metrics、/runs、/runs/{run_id}
├── static/index.html     前端页面（输入框 + 流式显示）
├── check_concurrency.py  并发验证脚本（串行 vs 并发耗时对比）
├── requirements.txt
├── Dockerfile
├── .dockerignore
└── README.md
```

## 接口清单

| 方法 | 路径 | 说明 | 实测 |
|---|---|---|---|
| GET | `/health` | 健康检查（模型名 + 工具数） | `{"ok":true,"model":"deepseek-flash","tools":13}` |
| POST | `/chat` | 同步问答 | 200，返回 answer / steps / tools_used / run_id / usage |
| POST | `/chat/stream` | SSE 流式（meta → delta… → done） | 200，逐字推送 |
| GET | `/metrics` | 总览 + 耗时构成 + 工具排行 | 200 |
| GET | `/runs?limit=N` | 最近 N 次请求摘要 | 200 |
| GET | `/runs/{run_id}` | 单次请求的 span 树 | 200；不存在时 404 |
| GET | `/` | 前端页面 | 200，text/html |
| GET | `/static/*` | 静态资源 | 200 |

空问题（`{"question":""}`）返回 422，pydantic 的 `min_length=1` 生效了。

## 起服务

```powershell
cd E:\agent-learn\web_service
$env:PYTHONUTF8="1"; $env:PYTHONIOENCODING="utf-8"
E:\agent-learn\env\python.exe -m uvicorn app:app --port 8000 --reload
```

然后三个地址：页面 <http://127.0.0.1:8000/>，接口文档 <http://127.0.0.1:8000/docs>，看板 <http://127.0.0.1:8000/metrics>。

## 四个当时想不明白的点

### 同步 agent 得丢进线程池

```python
# ❌ 会阻塞事件循环，一个请求卡住所有请求
result = loop.run_agent(cfg, req.question)

# ✅ 丢到线程池，事件循环继续接新请求
result = await asyncio.to_thread(loop.run_agent, cfg, req.question, req.max_steps)
```

`check_concurrency.py` 的对比结果：

| 方式 | 总耗时 |
|---|---|
| 串行 3 次 | 5.64 s |
| 并发 3 次 | 2.27 s |
| 比值 | 0.40（≈ 单次耗时，说明真并发） |

比值接近 1.0 就是 `to_thread` 没生效，最常见的写法错误是把 agent 调用直接写在 `async def` 里。

### 流式：子线程回事件循环要走 `call_soon_threadsafe`

```python
ev_loop = asyncio.get_running_loop()

def on_delta(text):                      # 这个函数在子线程里被调用
    ev_loop.call_soon_threadsafe(queue.put_nowait, ("delta", text))
```

变量名得避开模块名。我一开始写的是 `loop_ = get_running_loop()`，后面手滑写成 `loop.call_soon_threadsafe(...)`，而 `loop` 是导入的 `agent.loop` 模块，于是 `AttributeError`；更难受的是异常发生在子线程里，外面只看到"流中断、无报错"。

### 流式必须显式发终止标记

```python
finally:
    ev_loop.call_soon_threadsafe(queue.put_nowait, ("end", None))
```

少了这条，`while True: await queue.get()` 永远等不到结束，客户端连接就那么挂着。

### 看板直接读 trace.jsonl，不 import week09 的模块

`observability/trace.py` 跟标准库 `trace` 重名，`import trace` 有可能拿到标准库那个，报 `module 'trace' has no attribute 'load'`。所以 `metrics.py` 干脆直接读文件，路径留了环境变量口子：

```python
TRACE_FILE = Path(os.environ.get(
    "TRACE_FILE", _ROOT / "observability" / "runs" / "trace.jsonl"))
```

后来 week09 的模块改名成 `spanlog.py`，从根上把撞名问题解决了。

## 前端

`static/index.html` 是零依赖单页，输入框 + 按钮 + 显示区，JS 约 20 行：`fetch("/chat/stream", { method: "POST", ... })`，然后 `reader.read()` 循环读 SSE，`msg.type === "delta"` 就追加到显示区（流式效果就是这来的），`msg.type === "done"` 时在底部补上 `步数 / 工具 / run_id / token`。

前端报错去浏览器 F12 的 Console 看，跟服务端日志是两回事，别混着找。

## Docker

```powershell
# 构建（构建上下文是仓库根！）
cd E:\agent-learn
docker build -f web_service\Dockerfile -t agent-service:week10 .

# 运行（密钥用环境变量传，不要打进镜像）
docker run -p 8000:8000 `
  -e DEEPSEEK_API_KEY=sk-xxx `
  -e DEEPSEEK_BASE_URL=https://api.deepseek.com `
  -e DEEPSEEK_MODEL=deepseek-flash `
  agent-service:week10
```

本机没装 Docker，上面这几条命令没有实测过。镜像里只装 4 个依赖（fastapi / uvicorn / httpx / python-dotenv），`.dockerignore` 已经排掉 `env/`、`scratch/`、`__pycache__`、`runs/*.jsonl`。

## 出现的错误和修正

路由名我先拼成了 `/chat/strean`，`/chat/stream` 直接 404；详情接口写 `/run/{id}` 单数而列表是 `/runs` 复数，详情也一直 404。这类问题事后看着很蠢，但当时就是盯着代码读了十分钟没发现。

在 `async def` 里直接调同步 agent，并发被串行化（比值 ≈ 1.0）。`loop.call_soon_threadsafe` 那次最阴，变量名撞模块名，异常埋在子线程里，表现是流中断且无报错，改成 `ev_loop` 才干净。忘了往队列放终止标记，流就永远不关闭。这三条其实是同一种病：线程和协程的边界没画清楚。

看板那边，`"completion"` 和 `"completion_tokens"` 两个字段名没对齐，completion 永远显示 0；`detail="...: {run_id}"` 少个 `f`，404 消息里看不到具体 id；`item["error"] == ...` 把赋值写成了比较，错误信息根本没进结果。全是拼写级别的错，但都要跑到那一步才暴露。

改了代码没重启 uvicorn，接口还是 404，旧进程在那儿顶着，开发期加 `--reload` 就躲过去了。PowerShell 里 `curl | ConvertFrom-Json` 碰到中文会乱码，报"传入的对象无效"，改成先存文件用 Python 解析，或者干脆浏览器打开。还有一条反直觉的：FastAPI 0.162 的 `include_router` 是惰性的，`app.routes` 里只看得到 `_IncludedRouter` 占位，得靠 `/docs` 或者实际发一个请求才能确认路由真装上了。

## 复现步骤

```powershell
cd E:\agent-learn\web_service
$env:PYTHONUTF8="1"; $env:PYTHONIOENCODING="utf-8"

# ① 起服务
E:\agent-learn\env\python.exe -m uvicorn app:app --port 8000 --reload
```

另开终端：

```powershell
# ② 健康 + 页面 + 看板
curl.exe -s -o NUL -w "health=%{http_code}`n"   http://127.0.0.1:8000/health
curl.exe -s -o NUL -w "root=%{http_code}`n"     http://127.0.0.1:8000/
curl.exe -s -o NUL -w "metrics=%{http_code}`n"  http://127.0.0.1:8000/metrics

# ③ 同步问答
'{"question":"现在几点了"}' | Set-Content -Encoding utf8 body.json
curl.exe -s -X POST http://127.0.0.1:8000/chat -H "Content-Type: application/json" --data-binary "@body.json"

# ④ 流式
'{"question":"128*64 等于多少"}' | Set-Content -Encoding utf8 q.json
curl.exe -N -X POST http://127.0.0.1:8000/chat/stream -H "Content-Type: application/json" --data-binary "@q.json"

# ⑤ 并发（串行 vs 并发）
E:\agent-learn\env\python.exe check_concurrency.py 8000
```

再用浏览器打开 <http://127.0.0.1:8000/>，输入「现在几点了」，答案应该逐字出现，底部是 `步数 2 | 工具 get_time | run_id r-… | token …`。

## 后面几周用到它的地方

第 11 周的安全 / 可靠性 / 成本基本都长在这套服务上：`/chat` 前面加输入过滤、限流、重试、降级，效果好不好靠 `/metrics` 判断。第 12 周毕业项目的演示载体就是服务 + 页面 + 看板。补充模块 3 的 A2A 也建立在这层 HTTP 服务上，两个 agent 服务之间的 Agent Card 和任务接口，跑的还是这套东西。

这周没让 agent 变聪明，只是让它能被别人调用。但这一步是从"练习项目"走到"能跑的系统"的分界线。

---

## 现在比这里写的多了不少

这篇是第 10 周写的，当时只有 8 个路由、13 个工具。现在服务是 19 个接口：多了附件上传与下载、文件删除与回收站、人工确认的轮询与作答、工作区切换、三档权限、系统原生选目录，还有 SSE 的过程事件（步骤 / 工具 / 子任务）和 /health、/metrics、/runs。

前端也不是当初那版了：Markdown 和 KaTeX 都是本地文件、流式渲染带未闭合容错、输入框是三层叠加的所见即所得、发送键会变成停止键。要看最新的接口清单，直接看 web_service/app.py 顶部注释或者 http://127.0.0.1:8000/docs。
