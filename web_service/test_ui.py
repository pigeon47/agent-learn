"""新前端验收：语法、静态资源、上传、附件注入、取消。

用法：E:\\agent-learn\\env\\python.exe test_ui.py
成本：--live 才调模型；默认用假 agent。
"""
import re
import sys
import threading
import time
from pathlib import Path

HERE = Path(r"E:\agent-learn\web_service")
sys.path.insert(0, str(HERE))

from fastapi.testclient import TestClient      # noqa: E402

import app as appmod                            # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  [PASS] {name}  {detail[:90]}")
    else:
        failed += 1
        print(f"  [FAIL] {name}  {detail[:150]}")


LIVE = "--live" in sys.argv
if not LIVE:
    def fake_run_agent(cfg, question, max_steps=6, messages=None, stream=False,
                       on_delta=None, image_path=None, cancel_check=None):
        time.sleep(0.4)
        if cancel_check and cancel_check():
            return {"answer": "已按你的要求终止。", "steps": 0, "tools_used": [],
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0},
                    "trace": [], "stopped": "canceled", "run_id": "r-fake"}
        return {"answer": f"[假答案] {question[:80]}", "steps": 1, "tools_used": [],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "trace": [], "stopped": "answered", "run_id": "r-fake"}
    appmod.loop.run_agent = fake_run_agent
    print("（假 agent 模式）")

# ---------------------------------------------------------------- 1. 静态资源
print("\n=== 1. 静态资源 ===")
html = (HERE / "static/index.html").read_text(encoding="utf-8")
for name, token in [
    ("引入 marked", "/static/vendor/marked.min.js"),
    ("引入 katex", "/static/vendor/katex.min.js"),
    ("引入 auto-render", "/static/vendor/auto-render.min.js"),
    ("引入 katex css", "katex.min.css"),
    ("有终止按钮", 'id="stop"'),
    ("有拖拽处理", "dragenter"),
    ("有上传调用", '/upload'),
    ("链接新窗口", 'target = "_blank"'),
]:
    check(name, token in html, token)

with TestClient(appmod.app) as c:
    for p in ("/static/vendor/marked.min.js", "/static/vendor/katex.min.js",
              "/static/vendor/katex.min.css", "/static/vendor/fonts/KaTeX_Main-Regular.woff2"):
        r = c.get(p)
        check(f"静态可访问 {p.split('/')[-1]}", r.status_code == 200, str(r.status_code))

    # ------------------------------------------------------------ 2. 上传
    print("\n=== 2. 上传 ===")
    r = c.post("/upload", files={"file": ("note.md", b"# Hello\n\n$E=mc^2$", "text/markdown")})
    check("md 上传 200", r.status_code == 200, str(r.status_code))
    md = r.json() if r.status_code == 200 else {}
    check("识别为 text", md.get("kind") == "text", str(md))
    check("返回磁盘路径", bool(md.get("path")) and Path(md["path"]).exists(), str(md.get("path")))

    r = c.post("/upload", files={"file": ("pic.png", b"\x89PNG\r\n\x1a\n" + b"0" * 100, "image/png")})
    check("png 上传 200", r.status_code == 200, str(r.status_code))
    img = r.json() if r.status_code == 200 else {}
    check("识别为 image", img.get("kind") == "image", str(img))

    r = c.post("/upload", files={"file": ("bad.exe", b"MZ", "application/octet-stream")})
    check("不支持类型 400", r.status_code == 400, str(r.status_code))

    # ------------------------------------------------------------ 3. 附件进上下文
    print("\n=== 3. 附件随消息发送 ===")
    r = c.post("/chat", json={
        "question": "这个附件说了什么",
        "attachments": [{"name": "note.md", "path": md.get("path", ""), "kind": "text"}],
        "max_steps": 3,
    })
    check("/chat 200", r.status_code == 200, str(r.status_code))
    ans = (r.json().get("answer") if r.status_code == 200 else "")
    if not LIVE:
        check("附件内容进了问题", "Hello" in ans or "E=mc" in ans, str(ans)[:100])

    # 越权路径（不在 uploads 下）应被忽略
    r = c.post("/chat", json={"question": "读一下", "max_steps": 3,
                              "attachments": [{"name": "x", "path": r"E:\agent-learn\llm_client\.env",
                                               "kind": "text"}]})
    check("越权附件被忽略仍 200", r.status_code == 200, str(r.status_code))

    # ------------------------------------------------------------ 4. 取消
    print("\n=== 4. 协作式取消 ===")
    r = c.post("/chat/cancel", json={"request_id": "not-running"})
    check("取消不存在的请求返回 ok=false", r.json().get("ok") is False, str(r.json()))

    result = {}

    def slow_call():
        result["resp"] = c.post("/chat", json={
            "question": "慢慢算", "request_id": "req-test-1", "max_steps": 3})

    t = threading.Thread(target=slow_call)
    t.start()
    time.sleep(0.1)
    r = c.post("/chat/cancel", json={"request_id": "req-test-1"})
    check("取消进行中的请求 ok=true", r.json().get("ok") is True, str(r.json()))
    t.join()
    if not LIVE:
        check("被取消的答案标注终止",
              "终止" in (result.get("resp").json().get("answer", "") if result.get("resp") else ""),
              str(result.get("resp").json() if result.get("resp") else ""))

print(f"\n=== 结果：{passed}/{passed + failed} 通过 ===")
sys.exit(1 if failed else 0)
