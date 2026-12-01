# 第 4 周 · RAG 检索增强问答（BM25 手写实现，零第三方依赖）

这周做的事说穿了很简单：把两份 Markdown 讲义做成一个知识库，切块、建索引、检索 top-3、拼上下文，让模型带引用回答；资料里确实没有的东西，它得拒答。全程没装向量库，也没用任何 RAG 框架，标准库就够。

配置是这些：模型 `deepseek-flash`，`temperature=0`，思考模式关闭；语料 2 份 md 共 31.2 KB（`agent学习路线.md` 18.2 KB + `asyncio函数速查手册.md` 13.0 KB）；检索器是手写的 BM25，中文按「单字 + 双字 bigram」切分，另外挂了 26 个中文停用词做过滤。评测集 20 条问题（17 条可答 + 3 条语料外），跑出来 Recall@1 = 94.1%、Recall@3 = 100%、MRR = 0.961。

## 1. 怎么跑

```powershell
cd E:\agent-learn\rag

# ① 切块统计（0 成本）
E:\agent-learn\env\python.exe -m rag.chunking

# ② 检索指标（0 成本，纯本地）
E:\agent-learn\env\python.exe -m rag.evaluate

# ③ 单次问答（1 次调用）
E:\agent-learn\env\python.exe -m rag.answer "怎么让 gather 不因为一个任务失败而整体失败"

# ④ 语料外问题（1 次调用，应拒答）
E:\agent-learn\env\python.exe -m rag.answer "Kafka 怎么保证消息顺序"

# ⑤ 交互模式
E:\agent-learn\env\python.exe -m rag.answer
```

环境上有几个我自己踩过的地方：必须用 `E:\agent-learn\env\python.exe`（Python 3.12），PATH 里那个 `python` 是微软商店的占位程序，跑起来会给你弹应用商店。依赖不用额外装，标准库之外只复用了 week03 的 `httpx` / `python-dotenv`。Key 复用 `llm_client/.env`，读取走 `agent_core.agent.config.load_env()`。入口一律用 `-m rag.xxx`，因为包里有相对导入，直接 `python rag/answer.py` 会炸。

产物只有一个文件，`results/eval.csv`，是评测明细，3 档 × 17 题 = 51 行。

## 2. 目录结构

```
rag/
├── rag/
│   ├── __init__.py     包的标记
│   ├── chunking.py     切块：按 Markdown 标题分段，超长段按长度切（带边界回退）＋ 64 字符重叠
│   ├── index.py        BM25 索引：分词 + 倒排统计 + 打分排序 + 停用词过滤 + 查询分析
│   ├── answer.py       问答：检索 top-k → 拼上下文 → 带引用回答 / 拒答
│   └── evaluate.py     评测：三档 chunk 大小下的 Recall@1 / Recall@3 / MRR
├── data/
│   ├── agent学习路线.md           语料 1
│   ├── asyncio函数速查手册.md      语料 2
│   └── eval_questions.jsonl       20 条评测题（17 条 expect_doc + 3 条 NONE）
└── results/
    └── eval.csv
```

依赖方向是单向的，没有循环：

```
chunking  ←  index  ←  evaluate
              ↑
           answer  → agent_core.agent.llm（复用 LLM 调用）
```

## 3. 工作原理

```
data/*.md
   │  chunking.parse_markdown()      按标题切段 → 超长段再切 → 每块带 doc + heading
   ▼
900+ 字符/块 × 62 块（size=512，这里的 900+ 是上层原理图画的理想块大小；实测同一配置下平均 285 字符/块，见第 5 节，两个数字口径不同，都保留）
   │  index.tokenize()               中文单字+双字 bigram，英文数字按词
   ▼
BM25 索引（tf 表 + df 表 + 平均长度）
   │  index.search(question, top_k=3)  过滤停用词 → 打分 → 降序 → 取前 3
   ▼
3 个相关块  ──→ answer.build_context()  拼成带编号的资料
                        │
                        ▼
              llm.chat(SYSTEM_PROMPT + 资料 + 问题)
                        │
                        ▼
        带 [文件名 > 标题] 引用的答案，或「资料中没有相关内容」
```

写的过程中有三处设计是我花时间想过的。

**块必须带 `heading`。** 每块长这样：

```python
{"doc": "asyncio函数速查手册.md",
 "heading": "asyncio 函数速查手册 > 一、asyncio 函数总表 > 3. 等待与收集结果",
 "chunk_id": "asyncio函数速查手册#031",
 "text": "...", "chars": 510}
```

没有 `heading` 就写不出「来自文档的哪一节」，引用溯源会退化成「来自某个文件」，那基本没用。

超长段落要在自然边界断开，不能硬切：

```python
for sep in ("\n", "。", "！", "？", "；", ";", "，", ",", " "):
    pos = text.rfind(sep, lo, size)      # 在 [size-80, size] 里找最靠后的边界
```

初版我直接 `p[:size]`，把 `Task.result` 切成了 `Task.res`。改成回退之后，62 块里只剩 1 块以字母结尾（而且是个完整单词 `Exception`）。

第三处是查询侧过滤，只靠分数排序不稳：

```python
terms = [t for t in tokenize(query) if self.df.get(t, 0) > 0]   # 去掉库里没有的词
if drop_stopwords:
    terms = [t for t in terms if t not in STOPWORDS]            # 去掉 26 个中文功能词
```

不改这一步，「怎么用」「我们」「这个」这类词会把排序带偏，具体案例见第 6 节发现 1。

## 4. 检索实现细节

分词没有用 jieba，原因是想保持零依赖、也不想维护中文词典。代价是词元数变多（62 块平均 171 词元），单字噪声得靠 IDF 和停用词压住。实际效果：`事件循环` 切成 `['事','件','循','环','事件','件循','循环']`（4 单字 + 3 双字）；`asyncio 的 gather` 切成 `['asyncio','的','gather']`；`3 次 2.5 秒` 切成 `['3','次','2.5','秒']`。

BM25 打分就是教科书那套：

```
score = Σ idf(t) · tf·(k1+1) / (tf + k1·(1-b+b·dl/avgdl))
idf(t) = ln(1 + (N - df + 0.5) / (df + 0.5))
```

参数 `k1=1.5`、`b=0.75`。N=62 时几个词元的实际权重：`asyncio` 出现在 22 块里，idf 1.030；`事件` 7 块，2.128；`部署` 3 块，2.890；`kubernetes` 是 0，压根不进索引。这个梯度看着挺合理，太常见的词自然被压下去。

拒答信号来自一个查询分析函数：

```python
def analyze_query(self, query) -> dict:
    """known = 库里有且非停用词；missing = 库里完全没有；stopwords = 功能词"""
```

拿「怎么用 Kubernetes 部署服务」去试，返回的是 `known=['部','署','服','务','部署','服务']`、`missing=['么用','kubernetes','个']`、`stopwords=['用','怎么']`。关键实体 `kubernetes` 落在 missing 里，这就是可以拒答的信号。

## 5. 实验结果

### 5.1 三档 chunk 大小

17 条可答题的指标：size=256 切成 108 块，平均 185 字符；size=512 是 62 块、285 字符；size=1024 是 51 块、341 字符。三档的 Recall@1 都是 94.1%，Recall@3 都是 100.0%，MRR 都是 0.961，完全一样。

原因是这 17 道题的答案都集中在文档的少数小节里，256 字符已经能覆盖一个完整小节，chunk 大小在这批题目上根本不构成有效变量。

> 这是本实验最诚实的结论：**没有测出差异，而不是「512 最好」**。要体现 chunk 大小的影响，得有「答案跨节、需要长上下文」的题目，或者结构更松散的语料（网页正文 / PDF）。

### 5.2 唯一没排第一的题

Recall@1 = 94.1% 就是 16/17；MRR = 0.961 的算法是 (16×1.0 + 1/3) / 17。唯一没排第一的是 q13「什么时候该用 LangGraph」，实际 rank=3。

### 5.3 拒答信号

三条语料外问题的 top-1 分数分别是 q18（怎么用 Kubernetes 部署服务）11.51、q19（Kafka 怎么保证消息顺序）17.27、q20（MySQL 索引怎么优化）12.61，库中缺失的关键实体分别是 `kubernetes`、`kafka`、`mysql`，模型三次都拒答了。

这里有个反直觉的地方：这三条「库里根本没有」的问题，BM25 分数比不少真能答的题还高（q01 只有 6.87）。所以绝对分数不能当拒答判据，必须靠 `missing` 里的实体缺失信号加提示词强制拒答。

## 6. 四个关键发现

### 发现 1：停用词过滤修好了排序

我用「asyncio 的 gather 怎么用」做过对照。过滤前 top-1 是 `agent学习路线.md`（错的），分数 8.43；加了停用词之后 top-1 变成 `asyncio函数速查手册.md`（对的），分数 6.87。

把 8.43 拆开看就清楚了：那个块里 `asyncio`、`gather` 的 tf 是 0，一次都没出现，分数全来自 `用`(3.18)、`怎么`(3.18)、`怎`(1.29) 这些泛词。26 个停用词进去之后该块分数大幅下降，专用文档自然浮上来。

### 发现 2：文档级召回不等于答案级召回

q12「第 9 周要做什么」在文档级是判为命中的（命中了 `agent学习路线.md`），但实际检索出来的三块是：

```
[1] 第 7 周 · LangChain 与 LangGraph        ← 不含"第 9 周"
[2] 九、常见坑                             ← 只提到"第 9 周必须做成本看板"
[3] 第 5 周 · 记忆与状态管理                 ← 不含
```

正确小节「第 9 周 · 可观测性与工程化调试」的 BM25 得分是 0，直接被过滤了——它的正文里不含查询词，而标题没有参与索引。

模型拿到这三块，回答的是「资料中没有相关内容」。我当时愣了一下，后来觉得这是正确行为：宁可拒答，也不编造。

我试过把 `heading` 拼进索引文本，第 9 周的问题确实被召回了（rank 3），但整体指标退化：

```
原索引      : R@1=94.1%  R@3=100.0%  MRR=0.961
标题入索引  : R@1=88.2%  R@3=88.2%   MRR=0.882     （q08、q13 掉出 top-3）
```

修一个坏两个，所以没采用。现在回头看，正确方向应该是字段加权（BM25F）或者短语匹配，属于后续的检索调优。

### 发现 3：提示词得管风格，不只是管内容

初版 `SYSTEM_PROMPT` 只约束了内容（只用资料 / 标引用 / 拒答），没管输出风格。结果模型把两块互相重复的资料并列陈述，还自动插入「另外」这种过渡词——这个词在两份语料里出现 0 次，纯属模型自己的作文习惯，读起来很生硬。

加了「输出格式」段之后（每要点一行、禁止过渡词、重复只留一处），同一个问题：结构从 3 段散文变成 2 条 `- ` 要点，「另外」没了，completion tokens 从 152 降到 111（-27%），引用标注从 3 处变 2 处但没退化。

内容约束和风格约束是两类不同的东西，只写「说什么」不写「怎么说」，模型就会按它自己的习惯输出。

### 发现 4：切块边界影响引用质量

初版硬切产生过 `Task.res`（`Task.result` 被截断），模型有可能把半截词当成专有名词，用户点开引用也看到残句。加上「回退到最近换行 / 句号 / 空格」之后，半截词块从多个降到 1 个，`size=512` 的最长块从 512 降到 510（说明确实存在提前断点），检索结果本身没变。

## 7. 提示词与拒答设计

```text
规则：
1. 只能使用资料里的信息，不得引入外部知识，也不要凭印象补充。
2. 每个要点的末尾必须标注来源，格式：[文件名 > 标题路径]。
3. 如果资料不足以回答问题，只输出这一句：资料中没有相关内容。
4. 不要编造资料里没有的数字、名称、链接或结论。
5. 用中文回答，简洁，不超过 200 字。
6. 多份资料表达同一件事时，只保留最准确的一处，不要重复陈述。

输出格式：
- 每个要点单独一行，以「- 」开头，一个要点只讲一件事。
- 直接用要点陈述，不要写"另外""此外""同时""需要注意的是"这类过渡词。
- 要点按重要性排序，最重要的放第一条。
```

拒答留了三条路，彼此兜底。检索侧：`search()` 返回空就拒答，在 `answer.py` 第一道 if。查询侧：`analyze_query()["known"]` 为空（查询词全不在库）也拒答，第二道 if。模型侧：模型按要求输出固定拒答句，`answer.py` 里判定 `REFUSAL in text`。

## 8. 出现的错误和修正

这周的 bug 大多是一两行的事，但每个都花时间，记下来。

API 记混的：`json.load` 收文件对象、`json.loads` 收字符串，混用报 `AttributeError: 'str' object has no attribute 'read'`。`llm_config.load_dotenv()` 报「缺少 DEEPSEEK_API_KEY」，因为 config 模块里只有 `load_env()`，`load_dotenv` 是 dotenv 库的函数，无参调用找不到 `.env`。

少写东西的：`BM25(build_chunks)` 少了括号，`TypeError: 'function' object is not iterable`，传进去的是 lambda，得 `build_chunks()` 才得到列表。CSV 用 `writerow(all_rows)` 只有一行且内容错位，批量写要 `writerows`。`dict.key()` 应该是 `keys()`。

拼错的：`{"answe": text}` 和 `{"bits": hits}` 分别报 `KeyError: 'answer'` / `'hits'`；`{u.get('prompt.completion_tokens', 0)}` 让 token 输出恒为 `+ 0`，键名错了，`.get` 静默返回默认值，这种最讨厌。

还有两个值得单独说。一是在 docstring 里写 Windows 路径，报 `SyntaxWarning: invalid escape sequence '\w'`，得用 `r"""..."""` 原始字符串。二是分词正则漏了一个 `|` 分支，中文完全不被分词、检索永远返回空——`...\d+(?:\.\d+)?\|[\u4e00-\u9fff]+` 这三个分支必须并列。另外 `properties` 拼成 `promperties` 那次不报错，但模型看不到参数定义，所以数据字面量最好配断言校验（week03 的教训，这里同样适用）。

## 9. 已知局限与下一步

局限有四条，按我心里的严重程度排。文档级评测掩盖了块级缺口：`Recall@3 = 100%` 只说明命中正确文件，不保证答案所在小节进了上下文（发现 2 就是例子）。标题未参与索引，靠标题才能定位的问题召不回来。语料太小，2 份 31 KB，检索难度低，真实场景（几百份文档、长文档）会明显下降。没有向量检索，纯词面匹配，「并发跑一批」和「并发执行多个任务」这种同义改写匹配不上。

下一步我列了优先级。高优先两条：评测升级为 heading 级，给 `eval_questions.jsonl` 加 `expect_heading`，判定命中块的 heading 是否含该子串，让数字更诚实；字段加权（BM25F），标题命中单独加分，而不是把标题拼进正文（后者已实测会让指标退化）。中优先两条：短语匹配，query 里的「第 9 周」「asyncio.gather」这类短语在块中出现时额外加分；扩大语料，5–10 份之后再评估要不要真做上面这些调优。低优先两条：向量检索 / rerank 留到第 7 周框架阶段，当前零依赖实现够验证链路了；结构化输出，让模型吐 `{"points": [...], "sources": [...]}`，彻底消灭过渡词和格式漂移。

## 10. 与第 2、3 周的关系

第 2 周那套提示词约束方法论在这一周原样重演了：schema 是给校验器看的合同，提示词是给模型看的说明书，约束没写进提示词就等于没写。这周的「禁止过渡词 / 不许重复」是同一课。

第 3 周的 LLM 调用层直接复用了：`answer.py` 调的是 `agent_core.agent.llm.chat()` 和 `config.load_env()`，超时和错误处理没有重写一遍。

三周连起来是：会调接口（1）→ 会写提示词（2）→ 会调工具（3）→ 会让模型基于自己的资料回答（4）。

## 11. 补充模块 · 向量检索对比

第 4 周原实现只有 BM25，稀疏词面匹配。后来补了本地向量检索，在同样的条件下和 BM25 对比，想搞清楚「什么时候关键词检索够用、什么时候非得上语义检索」。

实现上新增了 `rag/vector_index.py`（`fastembed` + `BAAI/bge-small-zh-v1.5`，ONNX 后端，不需要 PyTorch）、`rag/retriever.py`（三种检索器统一接口 `search/describe/analyze_query` 加 `build_retriever(kind)`）、`rag/compare_retrieval.py`（离线对比 Recall@1/3/5、MRR、耗时，支持 `--questions` / `--tag`），另外造了 `data/eval_questions_paraphrase.jsonl`——8 条改写题，刻意不含文档里的专有名词——结果写在 `results/retrieval_compare*.csv`。

几个实现上的点：

```python
# 1) 向量归一化后，点积 = 余弦相似度
vecs = vecs / np.linalg.norm(vecs, axis=1, keepdims=True)

# 2) 中文 BGE 必须用 query_embed（带查询前缀），不能用 embed
q = list(model.query_embed([query]))[0]

# 3) 向量缓存成 npz，语料不变就不重算（首次约 2s，之后毫秒级加载）
np.savez_compressed(cache_path, vectors=vecs)

# 4) 混合检索用 RRF，不需要调权重
score[chunk] += 1.0 / (k + rank)      # k=60
```

### 11.1 指标对比（同一份语料：62 块 / 2 篇文档）

原题集 17 条，问题里带 `gather`、`LangGraph` 这类专有词：

| 检索器 | Recall@1 | Recall@3 | Recall@5 | MRR | 查询耗时 |
|---|---|---|---|---|---|
| BM25 | 0.94 | 1.00 | 1.00 | 0.961 | 0.1 ms |
| 向量 bge-small-zh | 0.94 | 1.00 | 1.00 | 0.971 | 1.9 ms |
| 混合（RRF） | 0.94 | 1.00 | 1.00 | 0.971 | 7.2 ms |

改写题 8 条，用自然语言描述，刻意避开专有词：

| 检索器 | Recall@1 | Recall@3 | Recall@5 | MRR | 查询耗时 |
|---|---|---|---|---|---|
| BM25 | 0.75 | 0.88 | 0.88 | 0.812 | 0.1 ms |
| 向量 bge-small-zh | 0.88 | 0.88 | 0.88 | 0.875 | 101 ms（含首次加载） |
| 混合（RRF） | 0.88 | 0.88 | 0.88 | 0.875 | 14.2 ms |

唯一有分歧的题是「怎么让模型记住之前聊过的内容？」，BM25 排第 2，向量排第 1。文档里写的是「记忆化 / 上下文压缩」，用户说的是「记住之前聊过的」，两边没有共同词，BM25 只能靠泛词乱撞。

### 11.2 端到端差异

同一个问题「怎么让模型记住之前聊过的内容」，各跑一次。BM25 的 top-1 来源是 `asyncio函数速查手册.md`，跟问题完全无关；向量检索的 top-1 是 `agent学习路线.md > 第 5 周 · 记忆与状态管理`，很精准。引用一致性上，BM25 的 3 个来源跨了 2 篇文档，还出现了 `[同上]`；向量的 3 个来源全在同一章节。token 上，BM25 是 633 + 318，向量是 1060 + 602。

也就是说，检索更准不等于更便宜。向量把上下文填得更满，token 反而更多，这里需要在准确率和成本之间做取舍。

### 11.3 四条结论

关键词能命中时，BM25 足够而且快约 20 倍——原题集两者同分，BM25 0.1 ms、向量 1.9 ms。

用户把问题改写成自然语言之后，BM25 掉了 19 个百分点（Recall@1 从 0.94 掉到 0.75）。

同样条件下向量只掉 6 个百分点（0.94 → 0.88）。

RRF 混合基本取了两者之长，改写题上跟向量同分 0.88，开销是向量的 1/7（14.2 ms vs 101 ms）。

### 11.4 用法

```powershell
cd E:\agent-learn\rag
$env:PYTHONUTF8="1"; $env:PYTHONIOENCODING="utf-8"
$env:HF_ENDPOINT="https://hf-mirror.com"      # 国内必须，见 11.5

# 三选一
E:\agent-learn\env\python.exe -m rag.answer --retriever bm25   "asyncio 的 gather 怎么用"
E:\agent-learn\env\python.exe -m rag.answer --retriever vector "怎么让模型记住之前聊过的内容"
E:\agent-learn\env\python.exe -m rag.answer --retriever hybrid "怎么让模型记住之前聊过的内容" --top-k 5

# 离线对比（0 模型调用）
E:\agent-learn\env\python.exe -m rag.compare_retrieval
E:\agent-learn\env\python.exe -m rag.compare_retrieval --questions data/eval_questions_paraphrase.jsonl --tag paraphrase
```

### 11.5 补充部分的坑

huggingface.co 在国内不可达，报 `ValueError: Could not load model BAAI/bge-small-zh-v1.5 from any source`，设 `HF_ENDPOINT=https://hf-mirror.com` 就行（实测镜像可达）。

我一开始用 `embed()` 做查询，中文检索效果明显差，因为少了查询前缀，得用 `model.query_embed([query])`。

还有一个认知上的坑：原题集里两者都 R@3=1.00，我差点得出「向量没用」的结论。改写题是必须造的，不然测不出语义检索的价值。

向量首查 101 ms 也别当稳态，稳态约 2 ms，首查那一次是在加载模型。

### 11.6 什么时候该上向量

语料只有几十块、问题里带专有词（技术手册、API 速查），BM25 就够了，别平白引入 embedding 依赖。语料上千块、用户爱用口语提问、同义词多，上混合 RRF（准确率优先）或者纯向量。离线环境不能下模型的，回到 BM25——这套向量方案虽然跑在本地，但首次还是要下模型。
