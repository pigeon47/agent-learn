"""ReAct 循环：想 → 做 → 看，最多 max_steps 步。（第 9 周：接入统一 trace）

行为与第 3 周完全一致，只多两件事：
    1. 每一步/每次工具调用都写一条 span 到 observability/runs/trace.jsonl
    2. 返回值多一个 "run_id"，便于和 trace 关联

对应关系：
    run   = 一次 run_agent
    step  = 一轮循环（想 + 做的整体）
    llm   = 一次 llm.chat
    tool  = 一次 tools.call_tool
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

from . import approvals, guards, llm, runtime_ctx, tools



_MIME = {"png": "png", "jpg": "jpeg", "jpeg": "jpeg", "webp": "webp", "gif": "gif"}

# 统一 trace 采集器在 observability 下，按 week03 -> 项目根 的路径引进来
_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT / "observability") not in sys.path:
    sys.path.insert(0, str(_ROOT / "observability"))
import spanlog as tracer           # noqa: E402        (用别名避开下面的局部变量 trace)


def _user_content(question: str, image_path: str | None):
    """有图就把 user content 变成 [文字, 图片] 两段。"""
    if not image_path:
        return question
    p = Path(image_path)
    mime = _MIME.get(p.suffix.lower().lstrip("."))
    if not mime:
        raise ValueError("只支持 png/jpg/jpeg/webp/gif")
    b64 = base64.b64encode(p.read_bytes()).decode()
    return [
        {"type": "text", "text": question},
        {"type": "image_url",
         "image_url": {"url": f"data:image/{mime};base64,{b64}"}},
    ]


# ---------------------------------------------------------------- 上下文裁剪（第 12 周）
def trim_history(messages: list[dict], max_turns: int = 5,
                 summary_chars: int = 400, min_trim_chars: int = 800) -> list[dict]:
    """只保留最近 max_turns 轮对话，更早的轮次压成一句摘要。

    "一轮" = 一个 user + 一个 assistant（纯文本）。
    带 tool_calls 的 assistant 消息与 tool 消息都属于最近这一轮的内部过程，
    直接保留，不参与压缩判断。
    """
    if max_turns <= 0 or not messages:
        return messages

    system_msgs = [m for m in messages if m.get("role") == "system"]
    turns: list[dict] = [m for m in messages
                         if m.get("role") in ("user", "assistant") and not m.get("tool_calls")]

    limit = max_turns * 2
    if len(turns) <= limit:
        return messages

    old_turns = turns[:-limit]
    recent = turns[-limit:]

    # 摘要本身有固定开销：旧内容太短时裁剪反而更贵，直接放弃
    old_chars = sum(len((m.get("content") or "")) for m in old_turns)
    if old_chars < min_trim_chars:
        return messages

    lines = []
    for m in old_turns:
        text = (m.get("content") or "").strip().replace("\n", " ")
        if not text:
            continue
        who = "用户" if m["role"] == "user" else "助手"
        lines.append(f"{who}：{text[:60]}")
    summary = "（早前对话摘要）" + " | ".join(lines)
    summary = summary[:summary_chars]

    return [*system_msgs,
            {"role": "system", "content": summary},
            *recent]


def run_agent(cfg: dict, question: str, max_steps: int = 10,
              messages: list[dict] | None = None,
              stream: bool = False, on_delta=None,
              image_path: str | None = None,
              cancel_check=None,
              ask_handler=None,
              on_event=None) -> dict:
    """跑一次完整任务,messages 传入已有历史则续用 (多轮对话) , None 则新建

    ask_handler: 运行中向用户提问的处理器；None 表示走服务端 HTTP 轮询（approvals.PENDING）
    """
    if ask_handler is not None:
        approvals.set_handler(ask_handler)
    tok_cfg = runtime_ctx.current_cfg.set(cfg)
    tok_ev = runtime_ctx.on_event_cb.set(on_event)
    try:
        return _run_agent_inner(cfg, question, max_steps, messages, stream,
                                on_delta, image_path, cancel_check)
    finally:
        runtime_ctx.current_cfg.reset(tok_cfg)
        runtime_ctx.on_event_cb.reset(tok_ev)
        if ask_handler is not None:
            approvals.clear_handler()


def _run_agent_inner(cfg: dict, question: str, max_steps: int,
                     messages: list[dict] | None, stream: bool,
                     on_delta, image_path: str | None, cancel_check) -> dict:
    if not question.strip():
        raise ValueError("问题不能为空，请描述你想让我做什么")
    if messages is None:
        messages = []
    if not any(m.get("role") == "system" for m in messages):
        messages.insert(0, {"role": "system", "content": guards.SYSTEM_PROMPT})
    messages = trim_history(messages, int(cfg.get("max_history_turns", 5)))
    messages.append({"role": "user", "content": _user_content(question, image_path)})

    run_id = tracer.new_run(question, max_steps=max_steps,      
                            has_image=bool(image_path), stream=stream)

    trace: list[dict] = []
    reasoning_total: list[str] = []
    tools_used: list[str] = []
    usage_total = {"prompt_tokens": 0, "completion_tokens": 0}

    for step in range(1, max_steps + 1):
        if cancel_check is not None and cancel_check():
            trace.append({"step": step, "type": "canceled", "content": "用户终止"})
            return {
                "answer": "已按你的要求终止。",
                "steps": step - 1,
                "tools_used": tools_used,
                "usage": usage_total,
                "trace": trace,
                "stopped": "canceled",
                "run_id": run_id,
            }
        runtime_ctx.emit("step", step=step, max_steps=max_steps)
        with tracer.span("step", "iteration", run_id, step=step) as sp:
            with tracer.span("llm", "chat", run_id, sp.span_id, step=step) as lp:
                try:
                    def _on_reasoning(text: str, _step=step) -> None:
                        runtime_ctx.emit("reasoning", step=_step, text=text)

                    if stream:
                        message, usage = llm.chat_stream(
                            cfg, messages, tools.TOOLS,
                            on_delta=on_delta, cancel_check=cancel_check,
                            on_reasoning=_on_reasoning)
                    else:
                        message, usage = llm.chat(cfg, messages, tools.TOOLS,
                                                  on_reasoning=_on_reasoning)
                except llm.Canceled as exc:
                    partial = (getattr(exc, "partial", "") or "").strip()
                    answer = (partial + "\n\n（已按你的要求终止）") if partial else "已按你的要求终止。"
                    trace.append({"step": step, "type": "canceled", "content": "流式中断"})
                    return {
                        "answer": answer,
                        "steps": step,
                        "tools_used": tools_used,
                        "usage": usage_total,
                        "trace": trace,
                        "stopped": "canceled",
                        "run_id": run_id,
                    }
                _think = (message.get("reasoning") or "").strip()
                if _think:
                    reasoning_total.append(_think)
                    runtime_ctx.emit("reasoning_done", step=step, chars=len(_think))
                _txt = (message.get("content") or "").strip()
                if _txt and message.get("tool_calls"):
                    runtime_ctx.emit("thought", step=step, text=_txt[:300])
                tool_calls = message.get("tool_calls")
                lp.add(usage=usage or {}, tool_calls=len(tool_calls or []))

            usage_total["prompt_tokens"] += (usage or {}).get("prompt_tokens", 0)
            usage_total["completion_tokens"] += (usage or {}).get("completion_tokens", 0)

            # 没有 tool_call = 模型给出最终答案,循环结束
            if not tool_calls:
                answer = (message.get("content") or "").strip()
                answer, hits = guards.redact_output(answer, trace)
                if hits:
                    trace.append({"step": step, "type": "guard", "content": ",".join(hits)})
                messages.append({"role": "assistant", "content": answer})
                trace.append({"step": step, "type": "answer", "content": answer})
                return {
                    "answer": answer or "(模型返回了空内容)",
                    "steps": step,
                    "tools_used": tools_used,
                    "usage": usage_total,
                    "trace": trace,
                    "stopped": "answered",
                    "reasoning": "".join(reasoning_total),
                    "run_id": run_id,
                }

            # ★ 关键：assistant 消息必须原样放回历史，否则模型不知道自己要过工具
            messages.append(message)

            for tc in tool_calls:
                name = tc["function"]["name"]
                raw_args = tc["function"]["arguments"] or "{}"
                try:
                    args = json.loads(raw_args)     # arguments 是字符串, 要 decode
                except json.JSONDecodeError:
                    args = {}

                runtime_ctx.emit("tool", step=step, name=name, args=args)
                with tracer.span("tool", name, run_id, sp.span_id,
                                 step=step, args=args) as ts:
                    try:
                        ok, result_text = tools.call_tool(name, args)
                    except approvals.NeedUserInput as exc:
                        ts.add(ok=False, result_chars=0)
                        trace.append({"step": step, "type": "input_required",
                                      "content": exc.question})
                        return {
                            "answer": ("我需要你先回答一个问题才能继续：\n\n"
                                       f"**{exc.question}**\n\n"
                                       "（等你回答后，把这条需求再发一次，我就接着做）"),
                            "steps": step,
                            "tools_used": tools_used,
                            "usage": usage_total,
                            "trace": trace,
                            "stopped": "input_required",
                            "run_id": run_id,
                        }
                    ts.add(ok=ok, result_chars=len(result_text))
                    runtime_ctx.emit("tool_result", step=step, name=name, ok=ok,
                                     chars=len(result_text), preview=result_text[:160])

                tools_used.append(name)
                trace.append({
                    "step": step,
                    "type": "tool_call",
                    "tool": name,
                    "arguments": args,
                    "ok": ok,
                    "result": result_text,
                })

                # 结果回传: role 固定 "tool", tool_call_id 必须和上面配对
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": result_text,
                })

    # 走满 max_steps 还没收尾 → 求助人类（安全策略）
    runtime_ctx.emit("give_up", step=max_steps, reason="达到最大步数")
    trace.append({"step": max_steps, "type": "give_up", "content": "达到最大步数"})
    return {
        "answer": f"达到最大步数({max_steps}) 仍未完成,已停止并请求人工介入。",
        "steps": max_steps,
        "tools_used": tools_used,
        "usage": usage_total,
        "trace": trace,
        "stopped": "max_steps",
        "run_id": run_id,
    }