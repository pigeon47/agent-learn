"""验证下载链接闭环：/download、/files、前端 linkify、真实 agent 是否给链接。"""
import re
import sys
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

# ---------------------------------------------------------------- 准备一个产物文件
scratch = Path(r"E:\agent-learn\scratch")
sample = scratch / "download_test.md"
sample.write_text("# 测试文件\n\n下载链接测试。\n", encoding="utf-8")

with TestClient(appmod.app) as c:
    print("=== A. /download ===")
    r = c.get("/download", params={"path": "scratch/download_test.md"})
    check("scratch 文件可下载 200", r.status_code == 200, str(r.status_code))
    check("内容正确", "下载链接测试" in r.text, r.text[:40])
    check("带 Content-Disposition", "attachment" in r.headers.get("content-disposition", ""),
          r.headers.get("content-disposition", "")[:60])

    r = c.get("/download", params={"path": "../../llm_client/.env"})
    check("越权路径被拒（403/404）", r.status_code in (403, 404), str(r.status_code))

    r = c.get("/download", params={"path": "scratch/不存在.txt"})
    check("不存在文件 404", r.status_code == 404, str(r.status_code))

    print("\n=== B. /files ===")
    r = c.get("/files", params={"dir": "scratch", "limit": 5})
    d = r.json()
    check("/files 200", r.status_code == 200, str(r.status_code))
    names = [f["name"] for f in d.get("files", [])]
    check("列表含刚建的文件", "download_test.md" in names, str(names[:5]))
    check("每项带 download 链接",
          all(f.get("download", "").startswith("/download?path=") for f in d.get("files", [])),
          str(d.get("files", [])[:1]))
    r = c.get("/files", params={"dir": ".."})
    check("非法目录 403", r.status_code == 403, str(r.status_code))

    print("\n=== C. 前端 linkify ===")
    html = (HERE / "static/index.html").read_text(encoding="utf-8")
    check("有 linkifyFiles", "function linkifyFiles" in html, "")
    check("识别 scratch/uploads", "scratch|uploads" in html, "")
    check("生成 /download 链接", "/download?path=" in html, "")
    check("下载链接不强制新标签", 'startsWith("/download")' in html, "")

# ---------------------------------------------------------------- D. 真实 agent
if LIVE:
    print("\n=== D. 真实 agent 是否给下载链接（2 次调用）===")
    appmod.config.load_env()
    from agent import config as w3cfg
    from agent import loop as w3loop
    w3cfg.load_env()
    cfg = w3cfg.settings()
    res = w3loop.run_agent(cfg, "把 'print(1)' 写到 scratch/link_demo.py，然后给我下载链接", max_steps=5)
    ans = res["answer"]
    print(f"  答案: {ans[:160]}")
    check("答案含 /download 链接", "/download?path=scratch/" in ans, ans[:100])
    check("文件确实存在", (scratch / "link_demo.py").exists(), "")

print(f"\n=== 结果：{passed}/{passed + failed} 通过 ===")
sys.exit(1 if failed else 0)
