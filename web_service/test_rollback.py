"""验收：删除 / 覆盖回滚 / 恢复 / 回收站 / 服务端接口。"""
import sys
from pathlib import Path

sys.path.insert(0, r"E:\agent-learn\agent_core")
sys.path.insert(0, r"E:\agent-learn\web_service")

from fastapi.testclient import TestClient      # noqa: E402

import app as appmod                            # noqa: E402
from agent_core.agent import tools      # noqa: E402
from agent_core.agent.tools import backup  # noqa: E402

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
sample = SCRATCH / "rollback_test.md"
sample.write_text("v1 内容\n", encoding="utf-8")

print("=== A. 工具注册 ===")
check("工具数 21", len(tools.TOOL_IMPL) == 21, str(len(tools.TOOL_IMPL)))
for n in ("delete_file", "restore_file", "list_trash"):
    check(f"已注册 {n}", n in tools.TOOL_IMPL, "")

print("\n=== B. 覆盖前自动快照 ===")
ok, out = tools.call_tool("write_file", {"path": "scratch/rollback_test.md", "content": "v2 内容\n"})
check("覆盖写入成功", ok, out[:70])
check("当前内容是 v2", sample.read_text(encoding="utf-8").startswith("v2"),
      sample.read_text(encoding="utf-8")[:20])
trash = backup.list_trash()
check("trash 里有 v1 快照", trash["count"] >= 1, str(trash["items"][:2]))

print("\n=== C. restore_file 回滚覆盖 ===")
ok, out = tools.call_tool("restore_file", {"name": "rollback_test.md"})
check("restore 成功", ok, out[:80])
check("内容回到 v1", sample.read_text(encoding="utf-8").startswith("v1"),
      sample.read_text(encoding="utf-8")[:20])

print("\n=== D. delete_file 软删除 + 恢复 ===")
ok, out = tools.call_tool("delete_file", {"path": "scratch/rollback_test.md"})
check("软删除成功", ok and "soft" in out, out[:90])
check("文件已不在 scratch", not sample.exists(), str(sample.exists()))

ok, out = tools.call_tool("restore_file", {"name": "rollback_test.md"})
check("从 trash 恢复", ok and sample.exists(), out[:80])
check("恢复后内容可读", sample.read_text(encoding="utf-8").strip() != "", "")

print("\n=== E. 边界 ===")
ok, out = tools.call_tool("delete_file", {"path": "scratch/不存在.txt"})
check("删不存在文件报错", not ok and "不存在" in out, out[:70])
ok, out = tools.call_tool("delete_file", {"path": "web_service/app.py"})
check("删 scratch 之外需批准（默认拒绝）", not ok, out[:80])
ok, out = tools.call_tool("restore_file", {"name": "从来没写过.md"})
check("恢复不存在的备份报错", not ok and "没有" in out, out[:70])

print("\n=== F. 服务端接口 ===")
with TestClient(appmod.app) as c:
    sample.write_text("http 测试\n", encoding="utf-8")
    r = c.post("/files/delete", json={"path": "scratch/rollback_test.md"})
    check("/files/delete 200", r.status_code == 200, str(r.status_code))
    check("返回 trash 路径", "trash" in (r.json() if r.status_code == 200 else {}), str(r.json())[:90])

    r = c.get("/trash", params={"limit": 5})
    check("/trash 200 且有条目", r.status_code == 200 and r.json().get("count", 0) >= 1,
          str(r.json())[:90])

    r = c.post("/files/restore", json={"name": "rollback_test.md"})
    check("/files/restore 200", r.status_code == 200, str(r.status_code))
    check("恢复后文件存在", sample.exists(), "")

    r = c.post("/files/delete", json={"path": "web_service/app.py"})
    check("删 scratch 外被拒（403）", r.status_code == 403, str(r.status_code))

    r = c.post("/files/delete", json={"path": "scratch/没有这个.txt"})
    check("删不存在 404", r.status_code == 404, str(r.status_code))

print(f"\n=== 结果：{passed}/{passed + failed} 通过 ===")
sys.exit(1 if failed else 0)
