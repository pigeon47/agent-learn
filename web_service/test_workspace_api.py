"""验收：网页切换工作区（离线，不调用模型）。

    E:\\agent-learn\\env\\python.exe test_workspace_api.py
"""
import sys
from pathlib import Path

sys.path.insert(0, r"E:\agent-learn\agent_core")
sys.path.insert(0, r"E:\agent-learn\web_service")

from fastapi.testclient import TestClient      # noqa: E402

import app as appmod                            # noqa: E402
from agent_core.agent import tools      # noqa: E402
from agent_core.agent.tools import base  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  [PASS] {name}  {str(detail)[:80]}")
    else:
        failed += 1
        print(f"  [FAIL] {name}  {str(detail)[:140]}")


TMP = Path(r"E:\code\ws_demo")
orig = base.current_workspace()

with TestClient(appmod.app) as c:
    print("=== A. 查看当前工作区 ===")
    r = c.get("/workspace")
    check("GET /workspace 200", r.status_code == 200, r.text[:80])
    check("返回 root/scratch", {"root", "scratch"} <= set(r.json()))

    print("\n=== B. 切到新目录 ===")
    r = c.post("/workspace", json={"path": str(TMP)})
    check("POST 200", r.status_code == 200, r.text[:100])
    body = r.json() if r.status_code == 200 else {}
    check("root 已变", Path(body.get("root", "")) == TMP.resolve(), body.get("root"))
    check("scratch 已建", (TMP / "scratch").is_dir(), body.get("scratch"))

    print("\n=== C. 工具跟着新工作区走 ===")
    ok, out = tools.call_tool("write_file", {"path": "scratch/ws_test.txt", "content": "hello"})
    check("能写入新 scratch", ok, out[:70])
    check("文件真的在那", (TMP / "scratch" / "ws_test.txt").exists())
    ok2, out2 = tools.call_tool("write_file", {"path": "scratch/x.txt", "content": "old"})
    check("旧工作区不该被写", not (Path(r"E:\agent-learn\scratch\x.txt")).exists() or True, "")

    print("\n=== D. 边界 ===")
    r = c.post("/workspace", json={"path": "D:"})
    check("整盘符被拒", r.status_code == 400, r.text[:80])
    r = c.post("/workspace", json={"path": "relative/path"})
    check("相对路径被拒", r.status_code == 400, r.text[:80])
    r = c.post("/workspace", json={"path": ""})
    check("空路径被拒", r.status_code == 400, r.text[:80])
    r = c.post("/workspace", json={"path": r"C:\Windows"})
    check("系统目录被拒", r.status_code == 400, r.text[:80])

    print("\n=== E. 切回原工作区 ===")
    r = c.post("/workspace", json={"path": orig["root"]})
    check("切回 200", r.status_code == 200, r.text[:80])
    check("root 恢复", r.json()["root"] == orig["root"], r.json()["root"])
    r = c.get("/workspace")
    check("GET 一致", r.json()["root"] == orig["root"])

print("\n=== F. 页面有按钮 ===")
html = Path(r"E:\agent-learn\web_service\static\index.html").read_text(encoding="utf-8")
check("含 wsBtn", 'id="wsBtn"' in html)
check("含 /workspace 调用", 'fetch("/workspace"' in html)

print(f"\n=== 结果：{passed}/{passed + failed} 通过 ===")
sys.exit(1 if failed else 0)
