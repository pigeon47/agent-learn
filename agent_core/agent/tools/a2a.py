r"""A2A 下发工具：把多个互不依赖的子任务并行派给"下级 agent"。

    delegate_tasks(["现在几点了", "128*64 等于多少"])  → 并行执行，一起返回

为什么用 A2A 而不是直接 while 循环调用本机函数：
    走标准协议（agent-card 发现 + JSON-RPC），子 agent 可以在别的进程/机器上，
    上位 agent 不需要知道它的内部实现。
"""
from __future__ import annotations

import contextvars
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx

from .. import runtime_ctx

DEFAULT_BASE = os.environ.get("A2A_BASE", "http://127.0.0.1:8100")
TERMINAL = {"completed", "failed", "canceled", "rejected"}
MAX_TASKS = 4
MAX_CHARS = 2000


def _discover(base_url: str, timeout: float) -> tuple[str, dict]:
    """读 agent-card，拿到 RPC 地址（不写死路径）。"""
    with httpx.Client(timeout=timeout) as c:
        r = c.get(base_url.rstrip("/") + "/.well-known/agent-card.json")
        r.raise_for_status()
        card = r.json()
    url = ""
    for itf in card.get("supportedInterfaces") or []:
        if str(itf.get("protocolBinding", "")).upper() == "JSONRPC":
            url = itf.get("url", "")
            break
    return (url or base_url.rstrip("/") + "/a2a"), card


def _rpc(rpc_url: str, method: str, params: dict, rid: str, timeout: float) -> dict:
    body = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
    with httpx.Client(timeout=timeout) as c:
        r = c.post(rpc_url, json=body)
        r.raise_for_status()
        data = r.json()
    if "error" in data:
        raise RuntimeError(f"A2A {data['error'].get('code')}: {data['error'].get('message')}")
    return data["result"]


def _text_of(task: dict) -> str:
    for art in task.get("artifacts") or []:
        for part in art.get("parts") or []:
            if part.get("kind") == "text":
                return str(part.get("text") or "")
    return ""


def _run_one(rpc_url: str, text: str, timeout: float, rid: str) -> dict:
    t0 = time.perf_counter()
    msg = {"messageId": rid, "role": "user", "parts": [{"kind": "text", "text": text}]}
    task = _rpc(rpc_url, "message/send", {"message": msg}, rid, timeout)

    deadline = time.time() + timeout
    while (task.get("status") or {}).get("state") not in TERMINAL and time.time() < deadline:
        time.sleep(0.5)
        task = _rpc(rpc_url, "tasks/get", {"id": task["id"]}, rid + "-g", timeout)

    return {
        "task": text,
        "state": (task.get("status") or {}).get("state"),
        "task_id": task.get("id"),
        "seconds": round(time.perf_counter() - t0, 2),
        "answer": _text_of(task)[:800],
    }


def _self_cfg() -> dict:
    """兜底：没有运行上下文时自己读配置，保证子 agent 总能起来。"""
    from .. import config

    config.load_env()
    return config.settings()


def _run_inprocess(task: str, max_steps: int, cfg: dict | None = None) -> dict:
    """在本进程内开一个子 agent（独立消息历史、独立 ReAct 循环）。"""
    from .. import loop as agent_loop

    if cfg is None:
        cfg = runtime_ctx.current_cfg.get()
    if cfg is None:
        cfg = _self_cfg()          # 兜底：自己加载，不需要 A2A 服务，也不需要上下文

    tok = runtime_ctx.depth.set(runtime_ctx.depth.get() + 1)
    t0 = time.perf_counter()
    try:
        res = agent_loop.run_agent(cfg, task, max_steps=max_steps)
    finally:
        runtime_ctx.depth.reset(tok)

    return {
        "task": task,
        "state": res.get("stopped") or "completed",
        "task_id": res.get("run_id", ""),
        "seconds": round(time.perf_counter() - t0, 2),
        "answer": str(res.get("answer", ""))[:1200],
        "tools_used": res.get("tools_used", []),
    }


def delegate_tasks(tasks: list[str], base_url: str = "", timeout: int = 180,
                   max_steps: int = 4) -> dict[str, Any]:
    """并行把多个子任务交给子 agent 并行完成。

    默认在本进程内开子 agent（不需要额外服务）；设 A2A_BASE 或传 base_url 则走 A2A。
    """
    items = [str(t).strip() for t in (tasks or []) if str(t).strip()]
    if not items:
        raise ValueError("tasks 不能为空")
    if len(items) > MAX_TASKS:
        raise ValueError(f"一次最多 {MAX_TASKS} 个子任务（当前 {len(items)}）")
    for t in items:
        if len(t) > MAX_CHARS:
            raise ValueError(f"子任务过长（>{MAX_CHARS} 字符）")

    if runtime_ctx.depth.get() >= 1:
        raise ValueError("子 agent 里不能再派子 agent（避免无限递归）")

    base = base_url or os.environ.get("A2A_BASE", "")
    cfg_now = runtime_ctx.current_cfg.get()          # 在主线程先取好，再显式传下去
    t0 = time.perf_counter()
    runtime_ctx.emit("delegate", count=len(items), mode="a2a" if base else "inproc")

    results = None
    agent_name = ""
    if base:
        try:
            rpc_url, card = _discover(base, float(min(timeout, 30)))
            with ThreadPoolExecutor(max_workers=min(len(items), MAX_TASKS)) as pool:
                futures = [pool.submit(_run_one, rpc_url, t, float(timeout),
                                       f"dg-{i}-{int(time.time()*1000)}")
                           for i, t in enumerate(items)]
                results = [f.result() for f in futures]
            agent_name = card.get("name", "")
        except Exception as exc:                      # noqa: BLE001
            # A2A 服务没起/连不上 → 自动改走本进程子 agent，不影响任务
            runtime_ctx.emit("delegate_fallback", reason=f"{type(exc).__name__}: {exc}"[:120])
            results = None
            base = ""

    if results is None:
        with ThreadPoolExecutor(max_workers=min(len(items), MAX_TASKS)) as pool:
            # 线程不继承 contextvars → 每个子任务带一份拷贝进去
            futures = [pool.submit(contextvars.copy_context().run,
                                   _run_inprocess, t, max_steps, cfg_now) for t in items]
            results = [f.result() for f in futures]
        agent_name = "self-subagent"

    return {
        "agent": agent_name,
        "count": len(results),
        "elapsed": round(time.perf_counter() - t0, 2),
        "results": results,
    }


SPECS = [
    {"type": "function", "function": {
        "name": "delegate_tasks",
        "description": ("把多个互不依赖的子任务**并行**派给下级 agent（走 A2A 协议），"
                        "全部完成后统一返回。适合：同时查几件事、同时算几个值。"
                        "最多 4 个子任务；有依赖关系的任务不要用它。"),
        "parameters": {"type": "object", "properties": {
            "tasks": {"type": "array", "items": {"type": "string"},
                      "description": "子任务文本列表，例如 [\"现在几点了\", \"128*64 等于多少\"]"},
            "base_url": {"type": "string",
                         "description": "A2A 服务地址，默认 http://127.0.0.1:8100"}},
            "required": ["tasks"]}}},
]

IMPL = {"delegate_tasks": delegate_tasks}
