# 第 5 周 · 记忆与状态管理（长期事实记忆 + 短期上下文压缩）

这周给助手加了两层记忆。

长期记忆用 sqlite3 存「用户偏好与事实」，跨进程、跨会话都能持久化，下次启动还生效。短期记忆就是会话历史，超过阈值的时候用 LLM 把早期对话压成摘要，控制 prompt 别无限长。整个过程零第三方依赖，标准库 `sqlite3`，模型调用复用第 3 周那层。

实测下来：总准确率从无记忆的 40.0% 到有记忆的 100.0%（10 题），只算 8 条真正需要记忆的题则是 25.0% → 100.0%，代价是平均 prompt tokens 从 24 涨到 128。短期压缩那边，6 轮对话的 prompt token 合计从 10,731 降到 5,261，少 51.0%，第 6 轮单轮从 3,083 掉到 462，降幅 85%。

## 1. 怎么跑

```powershell
cd E:\agent-learn\memory

# ① 记忆库自测（0 成本）
E:\agent-learn\env\python.exe -m mem.store

# ② 抽取自测：从一句问答里抽「值得记住的事实」（3 次调用）
E:\agent-learn\env\python.exe -m mem.extract

# ③ 多轮对话（带记忆 + 压缩）
E:\agent-learn\env\python.exe -m mem --chat --session demo

# ④ 查看/清空某个会话的记忆（0 成本）
E:\agent-learn\env\python.exe -m mem --memory --session demo
E:\agent-learn\env\python.exe -m mem --reset  --session demo

# ⑤ 有/无记忆 A/B 评测（20 次调用）
E:\agent-learn\env\python.exe -m mem --eval

# 其他开关
#   --no-memory     关闭长期记忆（对照组）
#   --no-compress   关闭短期压缩
#   --max-turns 4   超过 4 轮触发压缩
```

入口得用 `-m mem`，包里有相对导入。Key 还是复用 `llm_client/.env`。

## 2. 目录结构

```
memory/
├── mem/
│   ├── __init__.py      包的标记
│   ├── store.py         sqlite 记忆库：表结构、upsert / get / all / search / as_prompt
│   ├── extract.py       从一轮问答抽「值得记住的事实」（LLM + JSON + 格式校验）
│   ├── chat.py          主流程：注入记忆 → 回答 → 回写事实；含 compress_history()
│   ├── evaluate.py      10 题 × 有/无记忆 A/B
│   └── __main__.py      CLI：--chat / --memory / --reset / --eval
├── data/
│   ├── memory.db        运行时生成
│   └── eval_memory.jsonl  10 条测试题（8 条需记忆 + 2 条对照）
└── results/
    ├── eval_memory.csv        A/B 明细（20 行）
    └── compress_compare.csv   压缩前后每轮 token
```

## 3. 一次提问的数据流

```
用户提问
   │
   ├─ 短期记忆：history（最近若干轮原文）
   │
   ├─ 长期记忆：memory.as_prompt(question)
   │     记忆条数 ≤ 20 → 全量注入；> 20 → 关键词检索取 top-5
   │
   ▼
[system: 人设 + 已知信息] + history + [user: 本轮问题]
   │
   ▼
LLM 回答
   │
   ├─ extract_facts(问题, 回答) → [{"key","value"}] → memory.upsert()  ← 写回 sqlite
   │
   └─ history 追加本轮问答
          │
          └─ 若 len(history) ≥ max_turns*2 → compress_history()：早期对话 → 一条摘要
```

## 4. 几个设计上的取舍

### 4.1 长期记忆为什么用 sqlite3，不用向量库

当时纠结过一阵。向量库的依赖成本不低，要么装 sentence-transformers，要么每次调 embedding API；而本周记忆量就是「几条到几十条」，量级上 sqlite 完全够用。sqlite 的好处是标准库自带、能直接写 SQL 按 key / session / 时间去查；向量库的优势在语义相似度，但那是上万条记忆之后才有意义的事。所以语义检索这事我留到记忆量真正变大之后再补。

### 4.2 存的是键值对，不是对话

```python
name            = 张伟
learning_goal   = 12 周内做出可部署的 AI Agent 系统
response_style  = 简洁，不要用表情符号
```

不存整段对话的理由很实际：体积小、可去重（`UNIQUE(session, key)`）、可审计（能直接列出「我知道你什么」）、也容易评测。

### 4.3 记忆注入用全量，不用检索

初版我让记忆走关键词重合度检索，实测完全失效：

```
查询「我叫什么名字」
  查询 token: ['我','叫','什','么','名','字','我叫','叫什','什么','么名','名字']
  name             重合 token=[]
  preference_style 重合 token=[]
  learning_goal    重合 token=[]
```

库里存的是 `name=张伟`，用户问的是「名字」，字面上完全没重叠。这一版其实不够好，我改成了：记忆条数 ≤ 20 就全量注入（召回率 100%，几百 token 可以接受），超过 20 条才退回关键词检索。

### 4.4 事实抽取要过一道格式闸门

```python
_KEY_RE = re.compile(r"^[a-z0-9_]{2,32}$")   # key 只能是 2~32 个小写字母/数字/下划线
if _KEY_RE.match(key) and value:
    facts.append({"key": key, "value": value[:200]})
```

模型会返回 `"Name"`、`"用户名字"`、`"my-key"` 这类不合规 key，一律拒收，保证写进库的 key 永远是干净标识符——这也是 `UNIQUE(session, key)` 去重能成立的前提。

### 4.5 会话隔离只靠一个字段

```sql
UNIQUE(session, key)      -- 同一会话同一个 key 只有一条 → "改名"是更新，不是新增
```

`Memory(session="alice")` 和 `Memory(session="bob")` 天然互相看不见，一条 SQL 解决，不用开多个数据库文件。

## 5. 实验结果

### 5.1 有/无记忆 A/B

10 道题，其中 8 条需要记忆。无记忆组总准确率 40.0%、需记忆题 25.0%、平均 prompt 24 token；有记忆组 10 题全对，总准确率 100.0%，需记忆题也是 100.0%，平均 prompt 128 token。

最典型的是 `m01 我叫什么名字？`：无记忆时它答「我不知道你的名字，因为你还没有告诉我。」，有记忆时答「你叫张伟。」

代价是平均 prompt 从 24 涨到 128，多 104 个 token。用 100 token 换 75 个百分点的准确率，我觉得很划算。

### 5.2 短期压缩（6 轮对话，`max_turns=2`）

| 轮次 | 无压缩 | 有压缩 | 节省 |
|---|---|---|---|
| 1 | 37 | 37 | 0 |
| 2 | 485 | 390 | +95 |
| 3 | 1547 | 1187 | +360 |
| 4 | 2715 | 1917 | +798 |
| 5 | 2864 | 1268 | +1596 |
| 6 | 3083 | 462 | +2621 |
| 合计 | 10,731 | 5,261 | −51.0% |

无压缩时 prompt 整体随轮次往上走，粗估每轮 +300~800，有压缩时基本稳定在 400~1200。（实际逐轮增量并不均匀，明细里是 +448/+1062/+1168/+149/+219——前面几轮涨得多，后面靠摘要压住了，所以这里写的是区间而不是固定值。）

## 6. 出现的错误和修正

这周的 bug 几乎全是「看着能跑，其实静默失效」那一型，值得单独记。

拼写类的：`self.bd_path` 报 `AttributeError`（db 打成 bd）；`self.conn.conmmit()` 让插入不生效（commit 打成 conmmit）；`x[1]["updata_at"]` 报 `KeyError`（updated_at 打成 updata_at）；`llm.caht(...)` 报 `AttributeError`；`{"answe": ...}` 报 `KeyError: 'answer'`。

真正让人恼火的是下面几个。`_KEY_RE` 少了 `_`，正则写成 `[a-z0-9]`，结果抽取只返回 `name`，`learning_goal` 和 `response_style` 全被丢掉——模型抽对了，是校验这边把它丢了。`data.get("fact", [])` 少个复数 s，抽取永远返回 `[]`，`.get` 静默给默认值。`return` 缩进 4 格写在 `if` 外面，循环后的代码整段变灰（unreachable）。更隐蔽的是 `mem.close()` / `return rows` 跑进了 for 循环内部，评测每组只跑第 1 题，不报任何错，只是「结果变少」。`PROJECT` 多一层 / `_ROOT` 少一层，报 `FileNotFoundError: E:\agent-learn\data\eval_memory.jsonl`，两个路径常量写反了。

`KeyError` / `AttributeError` 其实是好事，立刻暴露。真正危险的是 `.get(默认值)`、正则校验、缩进这类静默失效，所以后来我改完都先跑一次零成本自测（`-m mem.store`、`-m mem.extract`），写下一个文件之前能拦下 3 个拼写错。

## 7. 已知局限与下一步

关键词检索基本不可用：记忆超过 20 条之后 `search()` 靠字面重合，对自然语言提问召回率低，实测「我叫什么名字」和 `name=张伟` 的重合是 0。没有淘汰机制，`hits` 计数只累加，没有「长期未用就删」的策略。抽取全靠 LLM，每次对话多一次调用，模型偶尔漏抽，后面可以改成规则 + LLM 混合。没有冲突检测，用户改口（「我不叫张伟了」）只是被 `upsert` 覆盖掉，不会提示矛盾。摘要会丢细节，压缩后早期具体数值可能变模糊，这是压缩的固有代价。

下一步我想做四件事：记忆量大了之后用向量检索（embedding + 余弦相似度）替掉关键词；加淘汰策略，按 `hits` 和 `updated_at` 清理长期不用的记忆；加冲突检测，新事实和旧事实语义矛盾时提示用户确认；把记忆管理做成独立子命令（`--memory add/del/search`）。

## 8. 与第 3、4 周的关系

第 3 周给我的是 `llm.chat()`（超时 / 错误处理都现成）和 `config.load_env()`。

第 4 周给我的是「先切分再检索」这个思路——长期记忆其实是「以事实为单位的切分」，短期压缩是「以轮次为单位的切分」。

这周新加的是三样：持久化（sqlite）、事实抽取（LLM 结构化输出 + 格式校验）、上下文压缩（滚动摘要）。

能力链路到这儿是：会调接口（1）→ 会写提示词（2）→ 会调工具（3）→ 会让模型基于资料回答（4）→ 会让模型记住你（5）。
