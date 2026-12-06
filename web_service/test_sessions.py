"""验收会话持久化：接口层 + 落库（离线，不调模型）。

    E:\agent-learn\env\python.exe test_sessions.py
"""
import sys
from pathlib import Path

sys.path.insert(0, r"E:\agent-learn")
sys.path.insert(0, r"E:\agent-learn\agent_core")
sys.path.insert(0, r"E:\agent-learn\web_service")

from fastapi.testclient import TestClient      # noqa: E402

import app as appmod                            # noqa: E402
import sessions                                 # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  [PASS] {name}  {str(detail)[:76]}")
    else:
        failed += 1
        print(f"  [FAIL] {name}  {str(detail)[:140]}")


# 用假的 run_agent，避免真调模型
def fake_run_agent(cfg, question, max_steps=10, messages=None, **kw):
    return {"answer": f"回答：{question}（模拟）", "steps": 1, "tools_used": [],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "trace": [], "stopped": "answered", "run_id": "r-fake"}


orig_run = appmod.loop.run_agent
appmod.loop.run_agent = fake_run_agent

try:
    with TestClient(appmod.app) as c:
        print("=== A. 会话 CRUD ===")
        r = c.post("/sessions", json={})
        check("POST /sessions 200", r.status_code == 200, r.text[:70])
        sid = r.json()["id"]
        check("返回 id 和标题", sid.startswith("s-") and r.json()["title"], r.json())

        r = c.get("/sessions")
        check("GET /sessions 200", r.status_code == 200)
        check("列表里有刚建的", any(x["id"] == sid for x in r.json()["items"]))

        r = c.get(f"/sessions/{sid}")
        check("GET 单个 200", r.status_code == 200, r.text[:60])
        check("新会话消息为空", r.json()["messages"] == [])

        r = c.patch(f"/sessions/{sid}", json={"title": "改个名字"})
        check("PATCH 改名", r.status_code == 200 and
              c.get(f"/sessions/{sid}").json()["title"] == "改个名字")

        r = c.get("/sessions/不存在")
        check("查询不存在 404", r.status_code == 404)

        print("\n=== B. 普通 /chat 后落库 ===")
        r = c.post("/chat", json={"question": "第一个问题", "history": [],
                                  "attachments": [], "session_id": sid})
        check("/chat 200", r.status_code == 200, r.text[:60])
        msgs = c.get(f"/sessions/{sid}").json()["messages"]
        check("落库 2 条（问+答）", len(msgs) == 2, [m["role"] for m in msgs])
        check("内容对得上", msgs[0]["content"] == "第一个问题" and "模拟" in msgs[1]["content"])

        print("\n=== C. 不带 session_id 时自动新建 ===")
        before_items = {x["id"] for x in c.get("/sessions").json()["items"]}
        r = c.post("/chat", json={"question": "自动开会话的提问", "history": [], "attachments": []})
        after_items = {x["id"] for x in c.get("/sessions").json()["items"]}
        new_ids = after_items - before_items
        check("会话数 +1", len(new_ids) == 1, f"新增 {len(new_ids)} 个")
        newest = next((x for x in c.get("/sessions").json()["items"]
                       if x["id"] in new_ids), {})
        check("标题取自首问", "自动开会话" in (newest.get("title") or ""), newest.get("title"))

        print("\n=== D. 同一个会话追加第二轮 ===")
        c.post("/chat", json={"question": "第二个问题", "history": [], "attachments": [],
                              "session_id": sid})
        msgs = c.get(f"/sessions/{sid}").json()["messages"]
        check("累计 4 条", len(msgs) == 4, len(msgs))
        check("顺序正确", [m["role"] for m in msgs] ==
              ["user", "assistant", "user", "assistant"], [m["role"] for m in msgs])

        print("\n=== E. 删除 ===")
        r = c.delete(f"/sessions/{sid}")
        check("DELETE 200", r.status_code == 200)
        check("查不到了", c.get(f"/sessions/{sid}").status_code == 404)
        check("消息也清了", sessions.get_session(sid) is None)
        check("删不存在的 404", c.delete("/sessions/没这个").status_code == 404)

        print("\n=== F. 重启后仍在（直接查库） ===")
        r = c.post("/sessions", json={"title": "重启后应该还在"})
        keep = r.json()["id"]
        sessions.append_message(keep, "user", "重启前说的话")
        reloaded = sessions.get_session(keep)
        check("库里有这条会话", reloaded is not None and len(reloaded["messages"]) == 1,
              reloaded["title"] if reloaded else None)
        c.delete(f"/sessions/{keep}")
finally:
    appmod.loop.run_agent = orig_run

print("\n=== G. 前端是否有侧栏 ===")
html = Path(r"E:\agent-learn\web_service\static\index.html").read_text(encoding="utf-8")
for k in ('id="sidebar"', "/sessions", "loadSessions", "newSession"):
    check(f"含 {k}", k in html)

print(f"\n=== 结果：{passed}/{passed + failed} 通过 ===")
sys.exit(1 if failed else 0)
