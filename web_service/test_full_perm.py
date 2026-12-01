"""验收：完全权限需确认一次、确认后保持、可随时切回（离线）。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, r"E:\agent-learn\agent_core")
sys.path.insert(0, r"E:\agent-learn\web_service")

from fastapi.testclient import TestClient      # noqa: E402

import app as appmod                            # noqa: E402
from agent_core.agent.tools import base  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  [PASS] {name}  {str(detail)[:76]}")
    else:
        failed += 1
        print(f"  [FAIL] {name}  {str(detail)[:140]}")


STATE = Path(r"E:\agent-learn\.agent_state.json")
orig_ws = base.current_workspace()

with TestClient(appmod.app) as c:
    print("=== A. 不带确认 → 拒绝 ===")
    r = c.post("/perm", json={"mode": "full"})
    check("无 confirm 被拒 400", r.status_code == 400, r.text[:90])
    check("当前仍是 workspace", c.get("/perm").json()["mode"] == "workspace")

    print("\n=== B. 带确认 → 生效并保持 ===")
    r = c.post("/perm", json={"mode": "full", "confirm": True})
    check("confirm 后 200", r.status_code == 200, r.text[:60])
    check("档位=full", r.json()["mode"] == "full")
    r2 = c.get("/perm")
    check("再查仍是 full（无自动降级）", r2.json()["mode"] == "full")
    check("写入状态文件", STATE.exists(), str(STATE))
    saved = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    check("文件里记录 full", saved.get("permission") == "full", saved)

    print("\n=== C. 重启后仍是 full（模拟 load_state）===")
    info = base.load_state()
    check("load_state 恢复 full", info["permission"] == "full", info)
    check("工作区也恢复", info["workspace"] == orig_ws["root"], info["workspace"])

    print("\n=== D. 随时切回 ===")
    r = c.post("/perm", json={"mode": "workspace"})
    check("切回 workspace 200", r.status_code == 200, r.text[:50])
    check("立即生效", c.get("/perm").json()["mode"] == "workspace")
    saved = json.loads(STATE.read_text(encoding="utf-8"))
    check("状态文件同步", saved.get("permission") == "workspace", saved.get("permission"))

    r = c.post("/perm", json={"mode": "readonly"})
    check("切到 readonly 200", r.status_code == 200)
    check("readonly 生效", c.get("/perm").json()["mode"] == "readonly")
    c.post("/perm", json={"mode": "workspace"})

print("\n=== E. 前端确认框存在 ===")
html = Path(r"E:\agent-learn\web_service\static\index.html").read_text(encoding="utf-8")
check("含确认文案", "完全权限需要确认" in html)
check("full 才带 confirm", 'confirm: wsMode === "full"' in html)

print(f"\n=== 结果：{passed}/{passed + failed} 通过 ===")
sys.exit(1 if failed else 0)
