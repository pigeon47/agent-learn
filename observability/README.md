# 第 9 周 · 可观测性、工程化调试、成本看板

## 1. 我想搞清楚的事

一次请求到底慢在哪一层？花了多少钱？出错的时候怎么定位，而不是靠猜？

前面三周已经有三个能跑的 agent：手写 ReAct、LangGraph 图、MCP 版。问题是每一套各记一套数据——`loop.py` 记一个 `trace` 列表，`graph_team.py` 记 `history`，`mcp_agent.py` 只有 `used` 和 `usage`。字段不统一，就串不起「一次请求从头到尾」这条链路，这是本周动手的直接原因。

所以这周做三件事：统一 span 采集、接进 agent、用这份数据做看板与调试。

## 2. 目录结构

```
observability/
├── spanlog.py       段1  统一 span 采集（new_run / span / load）
├── test_trace.py    段1  自测（嵌套、异常、读回）
├── report.py        段3  成本看板：读 trace.jsonl → 生成 report.md
├── replay.py        段4  工程化调试：list / run / slowest / failed / rerun
├── runs/
│   ├── trace.jsonl       采集结果（追加写）
│   └── report.md         看板输出
└── README.md
```

被观测方是 `agent_core/agent/loop.py`，第 9 周对它做了最小侵入改造。

## 3. span 怎么设计

三级树就够了，再细就没人看了：

```
run       agent.run          question、max_steps
 └ step   iteration          step 序号；耗时 = llm + tool + 编排开销
    ├ llm   chat             usage（prompt/completion token）
    └ tool  get_weather      args、ok、result_chars
```

字段我挑了七个：`ts` 是 ISO 时间戳（毫秒），用于排序与时间线；`run_id` 一次请求一个 id，全链路靠它串；`span_id` / `parent_id` 形成树（`tool.parent_id == step.span_id`）；`kind` 是 `run` / `step` / `llm` / `tool`，聚合时按它分组；`elapsed_ms` 每级都记，才能定位慢在哪一层；`status` / `error` 记 `ok` / `error`，异常也落盘而且不吞异常；`usage` 挂在 llm 层，用来算成本。

采集用 contextmanager：

```python
@contextmanager
def span(kind, name, run_id, parent_id=None, **fields):
    rec = {"ts": _now(), "run_id": run_id, "span_id": _sid(), ...}
    t0 = time.perf_counter()
    try:
        yield holder
    except Exception as exc:
        rec["status"] = "error"
        rec["error"] = f"{type(exc).__name__}: {exc}"[:300]
        raise                                  # 不吞异常
    else:
        rec.setdefault("status", "ok")
    finally:
        rec["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        _write(rec)                            # 异常也落盘
```

> 有个副作用值得记住：span 是「结束时写」，不是「开始时写」（因为要算耗时），所以 jsonl 里的行序不等于开始时间序。看板必须按 `ts` 排序，或者按 `parent_id` 建树，别直接按读到的顺序渲染。

## 4. 接进 agent

原则是只加不改：返回值多一个 `run_id`，其余字段（answer / steps / tools_used / usage / trace / stopped）全不动，所以 `eval_runner.py`、`agent/__main__.py` 一行都没改。

```python
_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "observability"))
import trace as tracer          # 用别名避开函数内的局部变量 trace

run_id = tracer.new_run(question, max_steps=max_steps, ...)

for step in range(1, max_steps + 1):
    with tracer.span("step", "iteration", run_id, step=step) as sp:
        with tracer.span("llm", "chat", run_id, sp.span_id, step=step) as lp:
            message, usage = llm.chat(cfg, messages, tools.TOOLS)
            tool_calls = message.get("tool_calls")
            lp.add(usage=usage or {}, tool_calls=len(tool_calls or []))

        if not tool_calls:
            ...
            return {... , "run_id": run_id}

        messages.append(message)

        for tc in tool_calls:
            with tracer.span("tool", name, run_id, sp.span_id,
                             step=step, args=args) as ts:
                ok, result_text = tools.call_tool(name, args)
                ts.add(ok=ok, result_chars=len(result_text))

            messages.append({"role": "tool", "tool_call_id": tc["id"],
                             "content": result_text})
```

改造前后我拿同一个问题对了一遍：答案、步数、工具序列、token 完全一致。

## 5. 成本看板

`report.py` 读 `trace.jsonl` 生成 `report.md`。固定 3 条题目跑出来的结果是这样。

请求数 3，成功率 3/3 = 100.0%，总耗时 10.0 s，平均 3.32 s，最慢一次 5.19 s，总 token 是 prompt 11185 + completion 740，预估成本 ¥0.0071。

耗时构成这块最值得看：llm 调用 9948 ms，占 99.8%；工具调用 14 ms，占 0.1%；其它（编排开销）6 ms，占 0.1%。（口径说明：这里的百分比按分项之和 9968 ms 算，和上面 10.0 s 的总耗时差 32 ms，是 span 记录与请求计时起止点不同造成的；如果按 10000 ms 算，llm 占比是 99.5%。另外明细里三次 llm 相加是 9949，与 9948 差 1 ms，属取整。）

每次请求的明细：

| 问题 | 步数 | 耗时(s) | llm(ms) | tool(ms) | token(p+c) | 成本 | 工具 |
|---|---|---|---|---|---|---|---|
| 现在几点了 | 2 | 2.72 | 2723 | 0 | 2886+42 | ¥0.00153 | get_time |
| 128*64 等于多少 | 2 | 2.05 | 2053 | 0 | 2881+38 | ¥0.00152 | calculator |
| 我的笔记里 gather 怎么处理异常 | 2 | 5.19 | 5173 | 14 | 5418+660 | ¥0.00403 | search_notes |

结论很直接：**99.8% 的时间花在模型调用上，工具只占 0.1%**。所以优化方向是 prompt / token 与模型选择，而不是「换更快的工具」或者「给工具加缓存」——我之前确实想过给工具加缓存，看到这份数据就放弃了。

## 6. 工程化调试

`replay.py` 五个开关。`--list N` 列最近 N 次 run 的摘要（步数 / 耗时 / 错误数）；`--run <id>` 打印该 run 的完整时间线（树形缩进）；`--run <id> --slowest` 只挑该 run 最慢的 3 个环节；`--failed` 列所有失败 run 加出错环节与错误信息；`--rerun <id>` 同题重跑并对比差异（步数 / 工具序列 / token / 耗时）。五个都实测过。

`--run` 的输出长这样：

```
问题: 现在几点？顺便算 128*64

时间线:
 run   agent.run           0.0 ms
 step  iteration         989.2 ms step=1
  llm   chat              988.8 ms tokens=1426+50
  tool  get_time            0.0 ms args={} ok=True chars=21
  tool  calculator          0.1 ms args={'expression': '128*64'} ok=True chars=39
 step  iteration        1071.0 ms step=2
  llm   chat             1070.5 ms tokens=1523+25

合计: 2060 ms | llm 2059 ms | tool 0 ms | 步数 2
```

`--rerun` 的价值不是复现，而是看差异，毕竟模型有随机性：

```
指标                       原 run              重跑
----------------------------------------------
步数                           2               2
工具序列          ['get_time','calculator']  ['get_time','calculator']
prompt token              2949            2949
completion                  75              76
耗时(ms)                    2060            2358
```

工具序列和步数一致，说明这个问题的解法是稳定的；如果两次不同，那就是解法不稳定，这比自己猜可靠得多。

## 7. 四条发现

耗时几乎全在 llm（99.8%），依据就是看板的耗时构成。token 随上下文线性增长，第 2 步比第 1 步贵，明细里 prompt 从 1426 涨到 1523。检索题（search_notes）的成本是简单题（get_time）的 2.6 倍，¥0.00403 对 ¥0.00153。编排开销也就是 span 记录本身可以忽略，6 ms / 10000 ms。

## 8. 出现的错误和修正

全是实测踩过的。

`"ts": _now` 少了对括号，时间戳变成 `<function _now at 0x...>`，还被 `json.dumps(default=str)` 静默吞掉，写进去才发现。局部变量 `trace` 和 `import trace` 撞名，报 `UnboundLocalError`，改成 `import trace as tracer`。

最伤的一处：`step` 的 `with` 提前结束了，工具调用跑在它外面，结果 `step` 耗时只含 llm，看板里「其它」出现负数。整个循环体（含工具循环）都得在 `with` 内。

多行 `messages.append({...})` 缩进漏改，多工具时 API 直接报 `HTTP400: insufficient tool messages`，收尾的 `})` 要和 `append` 同级。

看板里三行都是 `for s in llm`（复制粘贴造成的），`tool_ms == llm_ms`，「其它」为负，得分别用 `llm` / `tool` / `steps`。键名 `error` 和 `errors` 混用报 `KeyError: 'errors'`，键名要和读取处严格一致，别用近似名。`for ... else` 被我当成 `if ... else` 用，有失败时也打印「无」，`else` 得和 `if` 同级，不是和 `for`。`:0f` 当成 `:.0f`，打印出 `0.100000`，精度要有点号。

还有两个非代码的。文件写到一半（截断），语法居然能通过但没有 `main()`，静默退出——所以改完要查行数 / `--tail` / `grep __main__`。Pylance 报「无法解析导入 agent」，severity 4，是编辑器噪音，它不执行 `sys.path.insert`，在 `.vscode/settings.json` 里加 `python.analysis.extraPaths` 就好。

## 9. 复现步骤

```powershell
cd E:\agent-learn\observability
$env:PYTHONUTF8="1"; $env:PYTHONIOENCODING="utf-8"

# ① span 自测（0 次模型调用）
E:\agent-learn\env\python.exe test_trace.py

# ② 清空旧 trace，跑 3 条真实请求（约 6 次调用）
Remove-Item runs\trace.jsonl
cd ..\agent_core
E:\agent-learn\env\python.exe -m agent "现在几点了"
E:\agent-learn\env\python.exe -m agent "128*64 等于多少"
E:\agent-learn\env\python.exe -m agent "我的笔记里 gather 怎么处理异常"

# ③ 生成看板
cd ..\observability
E:\agent-learn\env\python.exe report.py

# ④ 调试
E:\agent-learn\env\python.exe replay.py --list 5
E:\agent-learn\env\python.exe replay.py --failed
E:\agent-learn\env\python.exe replay.py --run <run_id> --slowest
E:\agent-learn\env\python.exe replay.py --rerun <run_id>
```

## 10. 与后续周的衔接

第 10 周服务化的时候，span 改成按请求 id 注入，FastAPI 中间件上报同一份 trace。第 11 周做成本优化，看板的「耗时构成」和 token 直接拿来当优化前后的对比指标。第 12 周毕业项目，`report.md` 就是成本分析章节的数据来源。

这周没让 agent 变聪明，只是让它变得可测量。之后所有优化都得靠这份数据判断有没有用，否则就是凭感觉调参。
