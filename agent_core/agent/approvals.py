r"""人机协同：运行中询问用户（越权/敏感文件/澄清）。

两种使用方式：
    1. 命令行（CLI）：set_handler(cli_handler) → 直接在终端 input()
    2. 服务（HTTP）：不设 handler → ask() 把问题登记到 PENDING，等前端轮询 /pending
       并 POST /answer 回答；超时后走默认值

关键点：ask() 是**阻塞**的（当前线程等待）。服务里 agent 跑在 asyncio.to_thread
的线程中，所以阻塞不会卡住事件循环。
"""
from __future__ import annotations

import threading
import time
import uuid

class NeedUserInput(Exception):
    """用户长时间未回答：中止本轮，而不是替用户编一个答案。"""

    def __init__(self, question: str, kind: str = "clarify") -> None:
        super().__init__(question)
        self.question = question
        self.kind = kind


PENDING: dict[str, dict] = {}
_LOCK = threading.Lock()

_handler = None                      # 同步处理器（CLI 用）
_local = threading.local()           # 每条线程自己的处理器（避免串台）

DEFAULT_TIMEOUT = 120.0


def set_handler(fn) -> None:
    """给当前线程设置同步处理器：fn(kind, question, options) -> str"""
    _local.handler = fn


def clear_handler() -> None:
    _local.handler = None


def get_handler():
    return getattr(_local, "handler", None) or _handler


def use_cli_handler() -> None:
    """命令行场景：直接在终端问。"""
    def _cli(kind: str, question: str, options: list[str] | None) -> str:
        hint = f"（可选：{'/'.join(options)}）" if options else ""
        try:
            return input(f"\n[需要你确认] {question}{hint}\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            return "拒绝"
    set_handler(_cli)


def ask(kind: str, question: str, options: list[str] | None = None,
        default: str = "拒绝", timeout: float = DEFAULT_TIMEOUT,
        on_timeout: str = "default") -> str:
    """向用户提问并等待回答。

    kind: sandbox / sensitive / clarify / danger
    on_timeout:
        "default" 超时返回 default（适合"越权访问"这类，超时即拒绝，安全）
        "raise"   超时抛 NeedUserInput（适合"澄清需求"，绝不能替用户决定）
    """
    handler = get_handler()
    if handler is not None:                        # CLI：同步问
        return handler(kind, question, options)

    rid = f"ask-{uuid.uuid4().hex[:8]}"
    event = threading.Event()
    record = {
        "id": rid,
        "kind": kind,
        "question": question,
        "options": options or [],
        "created_at": time.time(),
        "answer": "",
        "event": event,
    }
    with _LOCK:
        PENDING[rid] = record

    got = event.wait(timeout)
    with _LOCK:
        PENDING.pop(rid, None)
    if not got:
        if on_timeout == "raise":
            raise NeedUserInput(question, kind)
        return default
    return record["answer"] or default


def answer(rid: str, text: str) -> bool:
    """前端回答；返回是否命中待答项。"""
    with _LOCK:
        record = PENDING.get(rid)
        if record is None:
            return False
        record["answer"] = text
    record["event"].set()
    return True


def list_pending() -> list[dict]:
    with _LOCK:
        return [{"id": r["id"], "kind": r["kind"], "question": r["question"],
                 "options": r["options"], "created_at": r["created_at"]}
                for r in PENDING.values()]
