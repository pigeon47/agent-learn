r"""补充模块 3 · A2A（Agent2Agent）服务端。

按 A2A 规范（a2a-sdk 1.3.0）实现：
    1. Agent Card 发布在 /.well-known/agent-card.json
    2. JSON-RPC 2.0 端点 /a2a：message/send、message/stream、tasks/get、tasks/cancel
    3. 把 week03 的 agent 包成 AgentExecutor（真正的"另一个 agent 调用你"）

启动：
    cd E:\agent-learn\protocol_a2a
    E:\agent-learn\env\python.exe -m uvicorn server:app --port 8100

自检（不启动服务，进程内调用）：
    E:\agent-learn\env\python.exe test_a2a.py
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from uuid import uuid4

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "agent_core"))

from a2a.server.agent_execution import AgentExecutor, RequestContext   # noqa: E402
from a2a.server.events import EventQueue                               # noqa: E402
from a2a.server.request_handlers import DefaultRequestHandler           # noqa: E402
from a2a.server.routes import (add_a2a_routes_to_fastapi,               # noqa: E402
                               create_agent_card_routes, create_jsonrpc_routes)
from a2a.server.tasks import InMemoryTaskStore                         # noqa: E402
from a2a.types import (AgentCapabilities, AgentCard, AgentInterface,   # noqa: E402
                       AgentSkill, TaskState, TaskStatus, TaskStatusUpdateEvent)
from fastapi import FastAPI                                            # noqa: E402

from agent import config as w3_config                                  # noqa: E402
from agent import loop as w3_loop                                      # noqa: E402

# ---------------------------------------------------------------- 兼容导入
# a2a-sdk 不同小版本把 helpers 放在不同位置，这里做一次容错
try:
    from a2a.helpers import new_artifact, new_task, new_text_part      # noqa: E402
except ImportError:                                                    # pragma: no cover
    from a2a.utils import new_artifact, new_text_part                  # type: ignore  # noqa: E402

try:
    from a2a.helpers import new_text_artifact_update_event             # noqa: E402
except ImportError:                                                    # pragma: no cover
    new_text_artifact_update_event = None

RPC_URL = "/a2a"
CARD_URL = "/.well-known/agent-card.json"


# ---------------------------------------------------------------- Agent Card
def build_agent_card(base_url: str = "http://127.0.0.1:8100") -> AgentCard:
    """A2A 的"名片"：别的 agent 靠它发现你能干什么。"""
    return AgentCard(
        name="week03-react-agent",
        description="基于 ReAct 循环的通用工具 Agent：查时间/天气、算数、跑 Python、读仓库文件、搜本地笔记、联网搜索。",
        supported_interfaces=[
            AgentInterface(url=f"{base_url}{RPC_URL}",
                           protocol_binding="JSONRPC",
                           protocol_version="1.0"),
        ],
        version="1.0.0",
        capabilities=AgentCapabilities(streaming=True, push_notifications=False),
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        skills=[
            AgentSkill(
                id="tool-use",
                name="多工具任务执行",
                description="按需调用 get_time / calculator / get_weather / python_exec / read_file / "
                            "search_notes / web_search 等 13 个工具完成任务。",
                tags=["tools", "react", "chinese"],
                examples=["现在几点了？", "128*64 等于多少", "我的笔记里 gather 怎么处理异常"],
            ),
        ],
    )


# ---------------------------------------------------------------- AgentExecutor
class Week03AgentExecutor(AgentExecutor):
    """把 week03 的 run_agent 包装成 A2A 的 AgentExecutor。"""

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        question = (context.get_user_input() or "").strip()
        task_id = context.task_id or str(uuid4())
        ctx_id = context.context_id or str(uuid4())

        # ① 先 enqueue Task（协议要求：Task 必须在 status/artifact 事件之前出现）
        await event_queue.enqueue_event(
            new_task(task_id, ctx_id, TaskState.TASK_STATE_WORKING))

        # ② 再发 working 状态
        await event_queue.enqueue_event(
            TaskStatusUpdateEvent(
                task_id=task_id, context_id=ctx_id,
                status=TaskStatus(state=TaskState.TASK_STATE_WORKING),
            )
        )

        try:
            if not question:
                raise ValueError("空消息")
            result = await asyncio.to_thread(
                w3_loop.run_agent, self.cfg, question, 6)
            answer = result["answer"]
            state = TaskState.TASK_STATE_COMPLETED
        except Exception as exc:                       # noqa: BLE001
            answer = f"执行失败：{type(exc).__name__}: {exc}"
            state = TaskState.TASK_STATE_FAILED

        # ② 产出 artifact（真正的业务结果）
        artifact = new_artifact([new_text_part(answer)], name="answer",
                                artifact_id=str(uuid4()))
        if new_text_artifact_update_event is not None:
            evt = new_text_artifact_update_event(task_id=task_id, context_id=ctx_id,
                                                 text=answer, artifact_id=artifact.artifact_id,
                                                 name="answer")
        else:                                           # pragma: no cover
            from a2a.types import TaskArtifactUpdateEvent
            evt = TaskArtifactUpdateEvent(task_id=task_id, context_id=ctx_id,
                                          artifact=artifact, last_chunk=True)
        await event_queue.enqueue_event(evt)

        # ③ 终态
        await event_queue.enqueue_event(
            TaskStatusUpdateEvent(
                task_id=task_id, context_id=ctx_id,
                status=TaskStatus(state=state),
            )
        )

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        task_id = context.task_id or str(uuid4())
        await event_queue.enqueue_event(
            TaskStatusUpdateEvent(
                task_id=task_id, context_id=context.context_id or str(uuid4()),
                status=TaskStatus(state=TaskState.TASK_STATE_CANCELED),
            )
        )


# ---------------------------------------------------------------- FastAPI 装配
def create_app(base_url: str = "http://127.0.0.1:8100") -> FastAPI:
    w3_config.load_env()
    cfg = w3_config.settings()

    card = build_agent_card(base_url)
    handler = DefaultRequestHandler(
        agent_executor=Week03AgentExecutor(cfg),
        task_store=InMemoryTaskStore(),
        agent_card=card,
    )

    app = FastAPI(title="week03 agent · A2A", version="1.0.0")
    add_a2a_routes_to_fastapi(
        app,
        agent_card_routes=create_agent_card_routes(card, card_url=CARD_URL),
        jsonrpc_routes=create_jsonrpc_routes(handler, rpc_url=RPC_URL,
                                            enable_v0_3_compat=True),
    )

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True, "agent": card.name, "rpc": RPC_URL, "card": CARD_URL}

    return app


app = create_app()
