r"""第 8 周 · 段 2：三角色协作（研究员 → 撰稿人 → 审校），带返工循环。

三个角色各用一份 system prompt，只做一件事：
    研究员 research()：查资料（调 week03 的 web_search / search_notes）
    撰稿人 write()   ：根据资料写稿
    审校   review()  ：只挑错，输出 JSON（pass / revise）

pipeline() 串起来：写 → 审 → 不过就打回重写，最多 max_rounds 轮。

用法（在 multiagent_mcp 目录下）：
    E:\agent-learn\env\python.exe roles.py "asyncio.gather 的 return_exceptions 怎么用"
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

from agent_core.agent import config, llm, tools     # noqa: E402

RESEARCH_SYSTEM = """你是资料研究员。任务：围绕用户给的题目，调用工具收集事实。

要求：
1. 先用 search_notes 查本地笔记；不够再用 web_search 联网。
2. 只输出"事实清单"，每条一行，以 - 开头，不要写成文章。
3. 每条都要能在工具返回里找到依据；找不到就写"（未找到可靠资料）"。
4. 最多 6 条。
"""

WRITER_SYSTEM = """你是技术撰稿人。任务：根据给定资料写一段回答。

要求：
1. 只能使用资料里的内容，资料没有的信息不要补（尤其不要编数字、版本号）。
2. 用中文，200 字以内，先给结论，再给要点。
3. 不要写"根据资料"这类前缀，直接给内容。
"""

REVIEW_SYSTEM = """你是严格的审校。任务：检查稿件是否可用。

检查项：
1. 是否回答了用户问题
2. 是否有资料里找不到的内容（编造）
3. 是否超长或啰嗦

只输出 JSON，不要解释：
{"verdict": "pass" 或 "revise", "score": 1-5, "issues": ["问题1", "问题2"]}

评分 <= 3 或存在编造时，verdict 必须是 revise。
"""

def _chat(cfg: dict, system: str, user: str) -> str:
    message, usage = llm.chat(cfg, [
        {"role": "system", "content": system},
        {"role": "user", "content": user}
    ])
    return (message.get("content") or "").strip()



def research(cfg: dict, topic: str, max_steps: int = 3) -> str:
    """研究员：自己决定调哪些工具，最后产出事实清单。"""
    messages = [
        {"role": "system", "content": RESEARCH_SYSTEM},
        {"role": "user", "content": topic},
    ]
    for _step in range(max_steps):
        message, _usage = llm.chat(cfg, messages, tools.TOOLS)
        tool_calls = message.get("tool_calls")
        if not tool_calls:
            return (message.get("content") or "").strip()
        messages.append(message)
        for tc in tool_calls:
            name = tc["function"]["name"]
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            _ok, result_text = tools.call_tool(name, args)
            messages.append({"role": "tool", "tool_call_id": tc["id"],
                             "content": result_text})
    message, _usage = llm.chat(cfg, messages + [
        {"role": "user", "content": "请直接用已有的资料给出事实清单，不要再调用工具。"}
    ])
    return (message.get("content") or "").strip()



def write(cfg: dict, topic: str, notes: str) -> str:
    """撰稿人：只依据资料写。"""
    return _chat(cfg, WRITER_SYSTEM, f" [题目] {topic}\n\n [资料] \n {notes}")



def review(cfg: dict, topic: str, draft: str) -> dict:
    """审校：输出 JSON。解析失败时保守判 revise。"""
    raw = _chat(cfg, REVIEW_SYSTEM, f" [题目] {topic} \n\n [稿件] \n {draft}")
    try:
        start, end = raw.find("{"), raw.rfind("}")
        data = json.loads(raw[start:end + 1]) if start >= 0 else {}
    except json.JSONDecodeError:
        data = {}
    verdict = str(data.get("verdict", "")).lower()
    if verdict not in ("pass", "revise"):
        verdict = "revise"
    return {"verdict": verdict,
            "score": data.get("score", 0),
            "issues": data.get("issues", []),
            "raw": raw[:300]}



def pipeline(cfg: dict, topic: str, max_rounds: int = 2, verbose: bool = True) -> dict:
    """写 → 审 → 打回重写，最多 max_rounds 轮。"""
    notes = research(cfg, topic)
    if verbose:
        print(f"\n[研究员] 事实清单 ({len(notes)} 字) :\n{notes}")

    draft, tries = "", []
    for round_no in range(1, max_rounds + 1):
        draft = write(cfg, topic, notes)
        verdict = review(cfg, topic, draft)
        tries.append({"round": round_no, "score": verdict["score"],
                      "verdict": verdict["verdict"], "issues": verdict["issues"]})
        if verbose:
            print(f"\n[撰稿人] 第 {round_no} 稿（{len(draft)} 字）:\n{draft}")
            print(f"\n[审校] verdict={verdict['verdict']} score={verdict['score']} "
                  f"issues={verdict['issues']}")
        if verdict["verdict"] == "pass":
            break
        if round_no < max_rounds and verdict["issues"]:
            notes = notes + "\n\n [上一轮审较意见] \n" + "\n".join(
                f"-{x}" for x in verdict["issues"])

    return {"topic": topic, "notes": notes, "draft": draft,
            "rounds": len(tries), "tries": tries}




if __name__ == "__main__":
    config.load_env()
    cfg = config.settings()
    topic = " ".join(sys.argv[1:]).strip() or "asyncio.gather 的 return_exceptions 怎么用"

    result = pipeline(cfg, topic)
    print("\n" + "=" * 60)
    print(f"最终稿（审查 {result['rounds']} 轮）:\n{result['draft']}")
    print("\n各轮得分:", [t["score"] for t in result["tries"]],
          "| verdict:", [t["verdict"] for t in result["tries"]])