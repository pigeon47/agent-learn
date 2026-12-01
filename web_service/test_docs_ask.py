"""验收：文档生成（docx/xlsx/pdf）+ 越权询问 + 中途提问 + 前端要素。

    E:\\agent-learn\\env\\python.exe test_docs_ask.py          # 离线（0 成本）
    E:\\agent-learn\\env\\python.exe test_docs_ask.py --live   # 真实 agent（2-4 次调用）
"""
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, r"E:\agent-learn\agent_core")
sys.path.insert(0, r"E:\agent-learn\web_service")

from fastapi.testclient import TestClient      # noqa: E402

import app as appmod                            # noqa: E402
from agent_core.agent import approvals   # noqa: E402  # 与服务端同一模块
from agent_core.agent import tools       # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  [PASS] {name}  {detail[:90]}")
    else:
        failed += 1
        print(f"  [FAIL] {name}  {detail[:150]}")


SCRATCH = Path(r"E:\agent-learn\scratch")

# ================================================================ A. 文档生成
print("=== A. 文档生成工具 ===")
ok, out = tools.call_tool("make_docx", {
    "filename": "验收报告.docx", "title": "验收报告",
    "content": "# 一级标题\n## 二级标题\n- 要点一\n- 要点二\n正文段落。",
})
check("make_docx 调用成功", ok, out[:80])
check("docx 落盘 > 1KB", (SCRATCH / "验收报告.docx").exists() and (SCRATCH / "验收报告.docx").stat().st_size > 1024,
      str((SCRATCH / "验收报告.docx").stat().st_size if (SCRATCH / "验收报告.docx").exists() else "缺文件"))

rows = json.dumps([["姓名", "分数"], ["张三", 90], ["李四", 85]], ensure_ascii=False)
ok, out = tools.call_tool("make_xlsx", {"filename": "验收数据.xlsx", "rows": rows})
check("make_xlsx 调用成功", ok, out[:80])
check("xlsx 落盘", (SCRATCH / "验收数据.xlsx").exists(),
      str((SCRATCH / "验收数据.xlsx").stat().st_size if (SCRATCH / "验收数据.xlsx").exists() else "缺文件"))

ok, out = tools.call_tool("make_pdf", {
    "filename": "验收文档.pdf", "title": "验收文档",
    "content": "第一段：中文渲染测试。\n第二段：ABC 123。",
})
check("make_pdf 调用成功", ok, out[:80])
pdf = SCRATCH / "验收文档.pdf"
check("pdf 落盘 > 1KB", pdf.exists() and pdf.stat().st_size > 1024,
      str(pdf.stat().st_size if pdf.exists() else "缺文件"))

# ================================================================ B. 越权询问（HTTP 流程）
print("\n=== B. 越权/敏感：询问用户 ===")
result = {}


def worker():
    result["reply"] = approvals.ask("sandbox", "要访问 E:/secret/x.txt，是否允许？", ["允许", "拒绝"])


t = threading.Thread(target=worker)
t.start()
time.sleep(0.3)

with TestClient(appmod.app) as c:
    r = c.get("/pending")
    items = r.json().get("items", [])
    check("/pending 能查到待答项", r.json().get("count", 0) >= 1, str(items)[:120])
    if items:
        rid = items[0]["id"]
        check("待答项带 kind/options", items[0].get("kind") == "sandbox" and items[0].get("options"),
              str(items[0])[:100])
        r2 = c.post("/answer", json={"id": rid, "answer": "允许"})
        check("/answer 命中", r2.json().get("ok") is True, str(r2.json()))
        t.join(3)
        check("ask() 返回用户答案", result.get("reply") == "允许", str(result.get("reply")))
    r3 = c.post("/answer", json={"id": "not-exist", "answer": "允许"})
    check("回答不存在的项 ok=false", r3.json().get("ok") is False, str(r3.json()))

# 超时走默认值
t0 = time.time()
reply = approvals.ask("clarify", "要 A 还是 B？", ["A", "B"], default="拒绝", timeout=0.5)
check("超时返回默认值", reply == "拒绝", f"{reply} 用时 {time.time()-t0:.1f}s")

# ================================================================ C. 同步 handler（CLI/测试用）
print("\n=== C. 同步处理器 ===")
approvals.set_handler(lambda kind, q, opts: "允许")
try:
    from agent_core.agent.tools.base import safe_path
    p = safe_path("E:/Windows/win.ini", must_exist=False)
    check("批准后可访问仓库外路径", str(p).endswith("win.ini"), str(p))
finally:
    approvals.clear_handler()

try:
    from agent_core.agent.tools.base import safe_path
    safe_path("E:/Windows/win.ini", must_exist=False)
    check("未设处理器时默认拒绝", False, "本应抛错")
except ValueError as e:
    check("未设处理器时默认拒绝（超时/拒绝）", "只能访问" in str(e), str(e)[:60])

# ================================================================ D. 工具清单与前端
print("\n=== D. 注册与前端要素 ===")
check("工具数 17", len(tools.TOOL_IMPL) == 17, str(len(tools.TOOL_IMPL)))
for name in ("make_docx", "make_xlsx", "make_pdf", "ask_user"):
    check(f"已注册 {name}", name in tools.TOOL_IMPL, "")

html = Path(r"E:\agent-learn\web_service\static\index.html").read_text(encoding="utf-8")
for token in ("askMask", "pollPending", "/pending", "/answer", "filesPanel", "loadFiles"):
    check(f"前端含 {token}", token in html, "")

# ================================================================ E. 真实 agent
if "--live" in sys.argv:
    print("\n=== E. 真实 agent 生成 Word（2-4 次调用）===")
    from agent_core.agent import config as w3cfg
    from agent_core.agent import loop as w3loop
    w3cfg.load_env()
    cfg = w3cfg.settings()
    res = w3loop.run_agent(
        cfg,
        "用 make_docx 生成一份《测试报告.docx》，标题是 测试报告，内容包含 ## 背景 和 - 第一条 - 第二条，然后给我下载链接",
        max_steps=5,
        ask_handler=lambda kind, q, opts: "允许",
    )
    ans = res["answer"]
    print(f"  答案: {ans[:150]}")
    check("答案提到 docx", ".docx" in ans, ans[:80])
    check("答案含下载链接", "/download?path=scratch/" in ans, ans[:100])

print(f"\n=== 结果：{passed}/{passed + failed} 通过 ===")
sys.exit(1 if failed else 0)
