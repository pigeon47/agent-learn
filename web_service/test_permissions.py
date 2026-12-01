"""验收：三档权限 + 目录浏览接口（离线，不调用模型）。"""
import sys
from pathlib import Path

sys.path.insert(0, r"E:\agent-learn\agent_core")
sys.path.insert(0, r"E:\agent-learn\web_service")

from fastapi.testclient import TestClient      # noqa: E402

import app as appmod                            # noqa: E402
from agent_core.agent import tools      # noqa: E402
from agent_core.agent import approvals            # noqa: E402
from agent_core.agent.tools import base  # noqa: E402

approvals.DEFAULT_TIMEOUT = 0.5   # 测试里没人回答确认框，别真等 120 秒
_orig_confirm = base.confirm_outside

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  [PASS] {name}  {str(detail)[:78]}")
    else:
        failed += 1
        print(f"  [FAIL] {name}  {str(detail)[:140]}")


TMP = Path(r"E:\code\ws_perm_demo")
TMP.mkdir(parents=True, exist_ok=True)
orig_ws = base.current_workspace()

with TestClient(appmod.app) as c:
    print("=== A. 权限接口 ===")
    r = c.get("/perm")
    check("GET /perm 200", r.status_code == 200, r.text[:70])
    check("三档都在", set(r.json()["modes"]) == {"readonly", "workspace", "full"})

    print("\n=== B. 仅查看：写操作被拒 ===")
    check("切到 readonly", c.post("/perm", json={"mode": "readonly"}).status_code == 200)
    ok, out = tools.call_tool("write_file", {"path": "scratch/ro.txt", "content": "x"})
    check("write_file 被拒", not ok and "仅查看" in out, out[:80])
    ok, out = tools.call_tool("make_docx", {"filename": "ro.docx", "title": "t", "content": "# t"})
    check("生成文档被拒", not ok and "仅查看" in out, out[:80])
    ok, out = tools.call_tool("delete_file", {"path": "scratch/whatever.txt"})
    check("删除被拒", not ok, out[:70])
    ok, out = tools.call_tool("read_file", {"path": "README.md"})
    check("读取仍可（仅查看=能看）", ok or "不存在" in out, out[:60])

    print("\n=== C. 工作区修改：scratch 内可写 ===")
    check("切到 workspace", c.post("/perm", json={"mode": "workspace"}).status_code == 200)
    ok, out = tools.call_tool("write_file", {"path": "scratch/rw.txt", "content": "ok"})
    check("write_file 成功", ok, out[:80])

    print("\n=== D. 工作区修改：工作区外需批准（桩成拒绝） ===")
    base.confirm_outside = lambda kind, question: False      # 模拟用户点"拒绝"
    outside = TMP / "outside.txt"
    ok, out = tools.call_tool("write_file", {"path": str(outside), "content": "x"})
    check("工作区外被拒", not ok, out[:90])
    check("文件未生成", not outside.exists())

    print("\n=== E. 完全权限：工作区外直接写 ===")
    check("切到 full", c.post("/perm", json={"mode": "full", "confirm": True}).status_code == 200)
    ok, out = tools.call_tool("write_file", {"path": str(outside), "content": "full-mode"})
    check("工作区外成功写入", ok, out[:90])
    check("文件真的存在", outside.exists())
    base.confirm_outside = _orig_confirm

    print("\n=== F. 非法档位 ===")
    r = c.post("/perm", json={"mode": "root"})
    check("未知档位 400", r.status_code == 400, r.text[:70])

    print("\n=== G. 目录浏览 /browse ===")
    r = c.get("/browse")
    check("根级返回盘符", r.status_code == 200 and len(r.json()["dirs"]) > 0,
          str([d["name"] for d in r.json()["dirs"]][:5]))
    r = c.get("/browse", params={"path": r"E:\agent-learn"})
    names = [d["name"] for d in r.json()["dirs"]]
    check("列子目录含 web_service", "web_service" in names, str(names[:6]))
    check("有 parent", (r.json()["parent"] or "").rstrip("\\") == "E:")
    r = c.get("/browse", params={"path": "relative"})
    check("相对路径 400", r.status_code == 400)
    r = c.get("/browse", params={"path": r"E:\不存在的目录xyz"})
    check("不存在 404", r.status_code == 404)

    print("\n=== H. 收尾：恢复权限与工作区 ===")
    c.post("/perm", json={"mode": "workspace"})
    c.post("/workspace", json={"path": orig_ws["root"]})
    check("权限恢复 workspace", c.get("/perm").json()["mode"] == "workspace")
    check("工作区恢复", c.get("/workspace").json()["root"] == orig_ws["root"])
    if outside.exists():
        outside.unlink()

print(f"\n=== 结果：{passed}/{passed + failed} 通过 ===")
sys.exit(1 if failed else 0)
