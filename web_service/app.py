r"""第 10 周 · agent HTTP 服务（FastAPI）。

启动：
    cd E:\agent-learn\web_service
    E:\agent-learn\env\python.exe -m uvicorn app:app --port 8000

接口：
    GET  /health          健康检查
    POST /chat            同步问答（返回完整结果）
    POST /chat/stream     流式问答（SSE，逐字推送）
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import sessions
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse,StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse as _FileResponse
from pydantic import BaseModel, Field, field_validator

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "agent_core"))

from agent_core.agent import approvals, config, guards, llm, loop, tools
from agent_core.agent.tools import backup as file_backup       # noqa: E402
from metrics import router as metrics_router                        # noqa: E402


class ChatTurn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str


class Attachment(BaseModel):
    name: str = ""
    path: str
    kind: str = Field(default="text", pattern="^(text|image)$")


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    max_steps: int = Field(default=6, ge=1, le=15)
    history: list[ChatTurn] = Field(default_factory=list)
    timeout_s: float = Field(default=60, ge=5, le=300)
    max_attempts: int = Field(default=3, ge=1, le=5)
    max_history_turns: int = Field(default=5, ge=0, le=50)
    reasoning_effort: str = Field(default="off",
                                  description="推理强度：off / low / medium / high")
    @field_validator("reasoning_effort")
    @classmethod
    def _check_effort(cls, v: str) -> str:
        v = (v or "off").strip().lower()
        if v not in {"off", "low", "medium", "high"}:
            raise ValueError("reasoning_effort 只能是 off / low / medium / high")
        return v

    attachments: list[Attachment] = Field(default_factory=list)
    request_id: str = ""
    session_id: str = Field(default="", description="会话 id，留空则自动新建")


class ChatResponse(BaseModel):
    answer: str
    steps: int
    tools_used: list[str]
    run_id: str
    usage: dict



@asynccontextmanager
async def lifespan(app: FastAPI):
    config.load_env()               #只加载一次
    app.state.cfg = config.settings()
    yield



app = FastAPI(title="agent-service", lifespan=lifespan)
app.include_router(metrics_router)


MAX_CONCURRENCY = int(os.environ.get("MAX_CONCURRENCY", "8"))
QUEUE_TIMEOUT = float(os.environ.get("QUEUE_TIMEOUT", "15"))
CHAT_SEM = asyncio.Semaphore(MAX_CONCURRENCY)


_STATIC = Path(__file__).parent / "static"
_UPLOAD_DIR = Path(__file__).parent / "uploads"
_UPLOAD_DIR.mkdir(exist_ok=True)

MAX_UPLOAD_MB = 10
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
TEXT_EXT = {".md", ".txt", ".json", ".jsonl", ".py", ".csv", ".log", ".yml", ".yaml"}
CANCEL_FLAGS: dict[str, threading.Event] = {}
app.mount("/static", StaticFiles(directory=_STATIC), name="static")



@app.get("/")
async def index():
    return FileResponse(_STATIC / "index.html")



# 只允许下载这两个目录里的文件（scratch = agent 产物，uploads = 用户上传）
@app.get("/download")
async def download(path: str) -> _FileResponse:
    """按工作区相对路径下载文件，例如 /download?path=scratch/report.md"""
    rel = path.replace("\\", "/").lstrip("/")
    target = (Path(__file__).resolve().parents[1] / rel).resolve()

    allowed = False
    for root in (Path(__file__).resolve().parents[1] / "scratch",
                 _UPLOAD_DIR):
        try:
            target.relative_to(root.resolve())
            allowed = True
            break
        except ValueError:
            continue
    if not allowed:
        raise HTTPException(status_code=403, detail="只允许下载 scratch/ 与 uploads/ 下的文件")
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"文件不存在：{rel}")
    return _FileResponse(target, filename=target.name, media_type="application/octet-stream")


@app.post("/files/delete")
async def files_delete(payload: dict) -> dict:
    """软删除 scratch/ 下文件（进 .trash，可恢复）。"""
    path = str(payload.get("path") or "")
    if not path.startswith("scratch/"):
        raise HTTPException(status_code=403, detail="只允许删除 scratch/ 下的文件")
    try:
        return file_backup.delete_file(path)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/files/restore")
async def files_restore(payload: dict) -> dict:
    name = str(payload.get("name") or "")
    try:
        return file_backup.restore_file(name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/trash")
async def trash(limit: int = 20) -> dict:
    return file_backup.list_trash(limit)


@app.get("/workspace")
async def get_workspace() -> dict:
    """当前工作区范围。"""
    from agent_core.agent.tools import base as ws_base
    return ws_base.current_workspace()


@app.post("/workspace")
async def set_workspace_endpoint(payload: dict) -> dict:
    """切换工作区（绝对路径；会自动创建目录和 scratch/）。"""
    from agent_core.agent.tools import base as ws_base
    try:
        return ws_base.set_workspace(str(payload.get("path") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/perm")
async def get_perm() -> dict:
    from agent_core.agent.tools import base as ws_base
    return ws_base.current_permission()


@app.post("/perm")
async def set_perm_endpoint(payload: dict) -> dict:
    from agent_core.agent.tools import base as ws_base
    try:
        return ws_base.set_permission(str(payload.get("mode") or ""),
                                      confirm=bool(payload.get("confirm")))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/pick-folder")
async def pick_folder(payload: dict | None = None, dry: int = 0) -> dict:
    """弹出系统原生「选择文件夹」对话框，返回绝对路径（仅本机可用）。"""
    import subprocess
    import sys as _sys

    if dry:
        try:
            out = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                                  "$PSVersionTable.PSVersion.Major"],
                                 capture_output=True, text=True, timeout=15)
            return {"ok": out.returncode == 0, "dry": True,
                    "powershell": (out.stdout or out.stderr).strip()[:40]}
        except Exception as exc:                      # noqa: BLE001
            return {"ok": False, "dry": True, "error": f"{type(exc).__name__}: {exc}"}

    start = str((payload or {}).get("start") or "")
    script = ("Add-Type -AssemblyName System.Windows.Forms | Out-Null\n"
              "$d = New-Object System.Windows.Forms.FolderBrowserDialog\n"
              "$d.Description = '选择工作区文件夹'\n"
              "$d.ShowNewFolderButton = $true\n"
              'if ("' + start + '") { $d.SelectedPath = "' + start + '" }\n'
              "$r = $d.ShowDialog()\n"
              "if ($r -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }\n")

    try:
        out = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-Command", script],
                             capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="选择超时（5 分钟未操作）")
    except FileNotFoundError:
        raise HTTPException(status_code=501, detail="这台机器没有 powershell.exe，请手动输入路径")

    path = (out.stdout or "").strip().splitlines()
    path = path[-1].strip() if path else ""
    if not path:
        return {"ok": False, "cancelled": True, "detail": "已取消"}
    return {"ok": True, "path": path}


@app.get("/browse")
async def browse(path: str = "") -> dict:
    """给网页用的目录浏览器：不传 path 列盘符，传 path 列子目录。"""
    import string

    if not path:
        drives = []
        for letter in string.ascii_uppercase:
            d = Path(letter + ":\\")
            if d.exists():
                drives.append({"name": letter + ":", "path": str(d)})
        return {"path": "", "parent": None, "dirs": drives, "files": 0}

    p = Path(path).expanduser()
    if not p.is_absolute():
        raise HTTPException(status_code=400, detail="请给绝对路径")
    p = p.resolve()
    if not p.is_dir():
        raise HTTPException(status_code=404, detail=f"{p} 不是目录")

    dirs, files = [], 0
    try:
        for child in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            try:
                if child.is_dir():
                    if child.name.startswith("$") or child.name in {"System Volume Information"}:
                        continue
                    dirs.append({"name": child.name, "path": str(child)})
                else:
                    files += 1
            except (PermissionError, OSError):
                continue
            if len(dirs) >= 200:
                break
    except PermissionError:
        raise HTTPException(status_code=403, detail=f"没有权限读取 {p}")

    return {"path": str(p), "parent": str(p.parent) if p.parent != p else None,
            "dirs": dirs, "files": files}


@app.get("/files")
async def list_files(dir: str = "scratch", limit: int = 50) -> dict:
    """列出 scratch/ 或 uploads/ 下的文件，供页面展示。"""
    base = (Path(__file__).resolve().parents[1] / dir).resolve()
    legit = [(Path(__file__).resolve().parents[1] / "scratch").resolve(), _UPLOAD_DIR.resolve()]
    if not any(base == p for p in legit):
        raise HTTPException(status_code=403, detail="只允许列 scratch/ 与 uploads/")
    if not base.is_dir():
        return {"dir": dir, "count": 0, "files": []}
    items = [p for p in base.iterdir() if p.is_file() and not p.name.startswith(".")]
    items.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return {"dir": dir, "count": len(items), "files": [
        {"name": p.name, "size": p.stat().st_size,
         "path": f"{dir}/{p.name}",
         "download": f"/download?path={dir}/{p.name}"}
        for p in items[:limit]
    ]}


@app.get("/pending")
async def pending() -> dict:
    """当前是否有"需要用户回答"的提问（越权/敏感/澄清）。"""
    items = approvals.list_pending()
    return {"count": len(items), "items": items}


@app.post("/answer")
async def answer(payload: dict) -> dict:
    """回答一个待回答问题，agent 会继续运行。"""
    rid = str(payload.get("id") or "")
    text = str(payload.get("answer") or "")
    ok = approvals.answer(rid, text)
    return {"ok": ok, "id": rid, "answer": text}


@app.post("/upload")
async def upload(file: UploadFile = File(...)) -> dict:
    """上传附件：图片走 vision，文本注入上下文。"""
    name = Path(file.filename or "file").name
    ext = Path(name).suffix.lower()
    if ext in IMAGE_EXT:
        kind = "image"
    elif ext in TEXT_EXT:
        kind = "text"
    else:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型：{ext or '无扩展名'}")

    data = await file.read()
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(status_code=400, detail=f"文件超过 {MAX_UPLOAD_MB}MB")

    safe = f"{uuid.uuid4().hex[:8]}_{name}"
    dst = _UPLOAD_DIR / safe
    dst.write_bytes(data)
    return {"name": name, "path": str(dst), "kind": kind, "size": len(data)}


@app.post("/chat/cancel")
async def cancel(payload: dict) -> dict:
    """终止一个进行中的请求（协作式：agent 在下一步开始前退出）。"""
    rid = str(payload.get("request_id") or "")
    flag = CANCEL_FLAGS.get(rid)
    if flag is None:
        return {"ok": False, "reason": "没有进行中的请求"}
    flag.set()
    return {"ok": True, "request_id": rid}


@app.on_event("startup")
async def _restore_state() -> None:
    from agent_core.agent.tools import base as ws_base
    info = ws_base.load_state()
    print(f"[工作区]恢复 workspace={info['workspace']} permission={info['permission']}")


@app.get("/health")
async def health():
    return {"ok": True, "model": app.state.cfg["model"],
            "tools": len(tools.TOOL_IMPL),
            "reasoning_effort": app.state.cfg.get("reasoning_effort", "off"),
            "max_concurrency": MAX_CONCURRENCY}




def _build_question(req: ChatRequest) -> tuple[str, str | None]:
    """把附件并进问题：文本文件塞进上下文，第一张图片走 vision。"""
    question = req.question
    image_path: str | None = None
    text_blocks: list[str] = []
    budget = 8000

    for att in req.attachments:
        p = Path(att.path).resolve()
        if not str(p).startswith(str(_UPLOAD_DIR.resolve())) or not p.exists():
            continue
        if att.kind == "image" and image_path is None:
            image_path = str(p)
            continue
        if att.kind == "text":
            try:
                content = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            snippet = content[: min(4000, budget)]
            budget -= len(snippet)
            text_blocks.append(f"[附件 {att.name or p.name}]\n{snippet}")
            if budget <= 0:
                break

    if text_blocks:
        question = question + "\n\n以下是附件内容：\n" + "\n\n".join(text_blocks)
    return question, image_path


def _screen(req: ChatRequest) -> None:
    """输入过滤：命中高置信度恶意模式直接 400。"""
    verdict, reason = guards.screen_input(req.question)
    if verdict == "block":
        raise HTTPException(status_code=400, detail=f"请求被安全策略拒绝: {reason}")



def _cfg_for(req: ChatRequest) -> dict:
    """按请求覆盖超时与重试次数，不动全局 cfg。"""
    return {**app.state.cfg, "timeout": req.timeout_s,
            "max_attempts": req.max_attempts,
        "reasoning_effort": req.reasoning_effort,
            "max_history_turns": req.max_history_turns}



async def _run_locked(fn, *args, **kwargs):
    """并发限流 + 上游错误映射。

    排队超过 QUEUE_TIMEOUT  -> 429（服务侧繁忙）
    上游 429                -> 429（模型限流）
    上游 5xx / 网络错误      -> 503（暂时不可用）
    """
    try:
        await asyncio.wait_for(CHAT_SEM.acquire(), timeout=QUEUE_TIMEOUT)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=429, detail="服务繁忙，请稍后重试")
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except RuntimeError as exc:
        msg = str(exc)
        if "HTTP429" in msg:
            raise HTTPException(status_code=429, detail=f"上游限流，请稍后重试: {msg[:120]}")
        if any(f"HTTP{c}" in msg for c in (500, 502, 503, 504)) or "网路错误" in msg or "不可用" in msg:
            raise HTTPException(status_code=503, detail=f"模型服务暂时不可用: {msg[:120]}")
        raise
    finally:
        CHAT_SEM.release()


@app.get("/sessions")
async def list_sessions() -> dict:
    """会话列表，最近更新的在前。"""
    items = sessions.list_sessions()
    return {"count": len(items), "items": items}


@app.post("/sessions")
async def create_session(payload: dict | None = None) -> dict:
    """新建会话（标题可留空）。"""
    title = str((payload or {}).get("title") or "")
    return sessions.create_session(title)


@app.get("/sessions/{sid}")
async def get_session(sid: str) -> dict:
    data = sessions.get_session(sid)
    if data is None:
        raise HTTPException(status_code=404, detail=f"会话不存在：{sid}")
    return data


@app.patch("/sessions/{sid}")
async def rename_session(sid: str, payload: dict) -> dict:
    ok = sessions.rename_session(sid, str(payload.get("title") or ""))
    if not ok:
        raise HTTPException(status_code=404, detail=f"会话不存在：{sid}")
    return {"ok": True, "id": sid}


@app.delete("/sessions/{sid}")
async def delete_session(sid: str) -> dict:
    ok = sessions.delete_session(sid)
    if not ok:
        raise HTTPException(status_code=404, detail=f"会话不存在：{sid}")
    return {"ok": True, "id": sid}


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    _screen(req)
    question, image_path = _build_question(req)
    flag = CANCEL_FLAGS.setdefault(req.request_id or str(uuid.uuid4()), threading.Event())
    messages = [{"role": t.role, "content": t.content} for t in req.history]
    try:
        result = await _run_locked(
            loop.run_agent, _cfg_for(req), question, req.max_steps, messages,
            image_path=image_path, cancel_check=flag.is_set)
    finally:
        CANCEL_FLAGS.pop(req.request_id, None)

    # 落库：一问一答
    try:
        sid = sessions.ensure_session(req.session_id, question)
        sessions.append_message(sid, "user", question, make_title=True)
        sessions.append_message(sid, "assistant", result["answer"])
    except Exception as exc:                      # noqa: BLE001
        print(f"[会话] 保存失败：{type(exc).__name__}: {exc}")

    return ChatResponse(
        answer=result["answer"],
        steps=result["steps"],
        tools_used=result["tools_used"],
        run_id=result["run_id"],
        usage=result["usage"],
    )



@app.post("/chat/stream")
async def chat_stream(req: ChatRequest):
    """SSE：先推 meta，再逐字推 delta，最后推 done。"""
    _screen(req)

    flag = CANCEL_FLAGS.setdefault(req.request_id or str(uuid.uuid4()), threading.Event())

    async def gen():
        try:
            await asyncio.wait_for(CHAT_SEM.acquire(), timeout=QUEUE_TIMEOUT)
        except asyncio.TimeoutError:
            yield f"data: {json.dumps({'type': 'error', 'message': '服务繁忙，请稍后重试'}, ensure_ascii=False)}\n\n"
            return
        
        queue: asyncio.Queue = asyncio.Queue()
        loop_ = asyncio.get_running_loop()

        def on_delta(text: str) -> None:        # 在子线程里被调用
            loop_.call_soon_threadsafe(queue.put_nowait, ("delta", text))

        def on_event(ev: dict) -> None:         # 过程事件：步骤 / 工具 / 子 agent
            loop_.call_soon_threadsafe(queue.put_nowait, ("progress", ev))


        def work() -> None:
            try:
                question, image_path = _build_question(req)
                messages = [{"role": t.role, "content": t.content} for t in req.history]
                result = loop.run_agent(_cfg_for(req), question, req.max_steps,
                                        messages, stream=True, on_delta=on_delta,
                                        image_path=image_path,
                                        cancel_check=flag.is_set,
                                        on_event=on_event)
                try:
                    sid = sessions.ensure_session(req.session_id, question)
                    sessions.append_message(sid, "user", question, make_title=True)
                    sessions.append_message(sid, "assistant", result.get("answer", ""))
                    result["session_id"] = sid
                except Exception as exc:              # noqa: BLE001
                    print(f"[会话] 保存失败：{type(exc).__name__}: {exc}")
                loop_.call_soon_threadsafe(queue.put_nowait, ("done", result))
            except Exception as exc:                    # noqa: BLE001
                loop_.call_soon_threadsafe(
                    queue.put_nowait, ("error", f"{type(exc).__name__}: {exc}"))
            finally:
                loop_.call_soon_threadsafe(queue.put_nowait, ("end", None)) 

        task = asyncio.create_task(asyncio.to_thread(work))

        yield f"data: {json.dumps({'type': 'meta', 'question': req.question}, ensure_ascii=False)}\n\n"
        while True:
            kind, payload = await queue.get()
            if kind == "end":
                break
            if kind == "progress":
                yield f"data: {json.dumps({'type': 'progress', **payload}, ensure_ascii=False)}\n\n"
            elif kind == "delta":
                yield f"data: {json.dumps({'type': 'delta', 'text': payload}, ensure_ascii=False)}\n\n"
            elif kind == "done":
                meta = {"type": "done", "answer": payload["answer"],
                        "session_id": payload.get("session_id", ""),
                        "reasoning_chars": len(payload.get("reasoning") or ""),
                        "stopped": payload.get("stopped", ""),
                        "steps": payload["steps"],
                        "tools_used": payload["tools_used"],
                        "run_id": payload["run_id"], "usage": payload["usage"]}
                yield f"data: {json.dumps(meta, ensure_ascii=False)}\n\n"
            elif kind == "error":
                yield f"data: {json.dumps({'type': 'error', 'message': payload}, ensure_ascii=False)}\n\n"
        await task
        CHAT_SEM.release()
        CANCEL_FLAGS.pop(req.request_id, None)

    return StreamingResponse(gen(), media_type="text/event-stream")