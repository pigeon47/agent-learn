r"""第 8 周 · 段 3：用 LangGraph 编排三角色（研究员 → 撰稿 → 审校 → 返工）。

对应段 2 的 roles.pipeline()：
    research()  -> 节点 research
    write()     -> 节点 write
    review()    -> 节点 review
    for round_no in range(max_rounds)  -> 边 write→review→write 的返工环
    if verdict == "pass": break        -> 条件边 route() 返回 "end"

用法（在 multiagent_mcp 目录下）：
    E:\agent-learn\env\python.exe graph_team.py "asyncio.gather 的 return_exceptions 怎么用"
"""
from __future__ import annotations

import operator
import sys
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_core.agent import config     # noqa: E402
import roles                                    # noqa: E402


MAX_STEPS = 2



class TeamState(TypedDict):
    """图里流转的全部状态。列表类用 operator.add 追加，标量直接覆盖。"""
    topic: str
    notes: str
    draft: str
    issues: list[str]
    rounds: int
    final: str
    history: Annotated[list[dict], operator.add]
    trace: Annotated[list[dict], operator.add]



def build_graph(cfg: dict, max_steps: int = MAX_STEPS):
    def research_node(state: TeamState) -> dict:
        notes = roles.research(cfg, state["topic"])
        return {"notes": notes,
                "trace": [{"agent": "researcher", "chars": len(notes)}]}



    def write_node(state: TeamState) -> dict:
        draft = roles.write(cfg, state["topic"], state["notes"])
        round_no = state["rounds"] + 1
        return {"draft": draft, "rounds": round_no,
                "trace": [{"agent": "writer", "round": round_no, "chars": len(draft)}]}



    def review_node(state: TeamState) -> dict: 
        verdict = roles.review(cfg, state["topic"], state["draft"])
        rec = {"round": state["rounds"], "score": verdict["score"],
               "verdict": verdict["verdict"], "issues": verdict["issues"]}
        update: dict = {"issues": verdict["issues"],
                        "history": [rec],
                        "trace": [{"agent": "reviewer", **rec}]}

        if verdict["verdict"] == "pass":
            update["final"] = state["draft"]
        elif verdict["issues"]:
            notes = state["notes"]
            notes += "\n\n [上一轮审校意见] \n" + "\n".join(f" -{x}" for x in verdict["issues"])
            update["notes"] = notes
        return update



    def route(state: TeamState) -> str:
        """审校后决定：结束还是打回重写。"""
        if state.get("final"):
            return "end"                        # 通过
        if state["rounds"] >= max_steps:
            return "end"                        # 轮次用完，用当前稿收尾
        return "write"                          # 返工

    build = StateGraph(TeamState)
    build.add_node("research", research_node)
    build.add_node("write", write_node)
    build.add_node("review", review_node)

    build.add_edge(START, "research")
    build.add_edge("research", "write")
    build.add_edge("write", "review")
    build.add_conditional_edges("review", route, {"write": "write", "end": END})
    return build.compile()



def initial_state(topic: str) -> dict:
    return {"topic": topic, "notes": "", "draft": "", "issues": [],
            "rounds": 0, "final": "", "history": [], "trace": []}



if __name__ == "__main__":
    config.load_env()
    cfg = config.settings()
    topic = " ".join(sys.argv[1:]).strip() or "asyncio.gather 的 return_exceptions 怎么用"

    graph = build_graph(cfg)
    out = graph.invoke(initial_state(topic), config={"recursion_limit": 30})

    print("\n" + "=" * 60)
    print(f"[研究员] 事实清单（{len(out['notes'])} 字）")
    print(f"[撰稿人] 最终稿（{len(out['draft'])} 字）:")
    print(out["final"] or out["draft"])
    print(f"\n[审校] 共 {out['rounds']} 轮 / 走了 {len(out['history'])} 次审查")
    for rec in out["history"]:
        print(f"  round {rec['round']}: verdict={rec['verdict']} "
              f"score={rec['score']} issues={len(rec['issues'])} 条")
    print("\n轨迹:", [t["agent"] for t in out["trace"]])
