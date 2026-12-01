"""运行期上下文：让工具拿到本次运行的 cfg / 事件回调 / 嵌套深度。"""
from __future__ import annotations

from contextvars import ContextVar

current_cfg: ContextVar[dict | None] = ContextVar("current_cfg", default=None)
on_event_cb: ContextVar[object | None] = ContextVar("on_event_cb", default=None)
depth: ContextVar[int] = ContextVar("agent_depth", default=0)


def emit(kind: str, **fields) -> None:
    cb = on_event_cb.get()
    if cb is None:
        return
    try:
        cb({"kind": kind, **fields})
    except Exception:
        pass
