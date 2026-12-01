r"""补充模块 3 · A2A 客户端（纯 HTTP + JSON-RPC，不依赖 SDK 客户端）。

用法（服务已启动在 8100）：
    cd E:\agent-learn\protocol_a2a
    E:\agent-learn\env\python.exe client.py "128*64 等于多少"

或者在自己的代码里：
    from client import A2AClient
    c = A2AClient("http://127.0.0.1:8100")
    print(c.card["name"], [s["id"] for s in c.card["skills"]])
    task = c.send("现在几点了")
    print(task["status"]["state"], task["artifacts"][0]["parts"][0]["text"])
"""
from __future__ import annotations

import json
import time
from typing import Any
from uuid import uuid4

import httpx

CARD_PATH = "/.well-known/agent-card.json"
RPC_PATH = "/a2a"

TERMINAL_STATES = {"completed", "failed", "canceled", "rejected"}


class A2AClient:
    def __init__(self, base_url: str = "http://127.0.0.1:8100", timeout: float = 180) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = httpx.Client(timeout=timeout)
        self._id = 0
        self.card: dict[str, Any] = self.fetch_card()

    # ------------------------------------------------------------ 发现
    def fetch_card(self) -> dict:
        r = self.client.get(self.base_url + CARD_PATH)
        r.raise_for_status()
        return r.json()

    @property
    def rpc_url(self) -> str:
        """从卡里取 RPC 地址（规范做法：不要写死路径）。"""
        for itf in self.card.get("supportedInterfaces") or []:
            if itf.get("protocolBinding", "").upper() == "JSONRPC":
                return itf["url"]
        return self.base_url + RPC_PATH

    # ------------------------------------------------------------ JSON-RPC
    def _rpc(self, method: str, params: dict) -> dict:
        self._id += 1
        body = {"jsonrpc": "2.0", "id": str(self._id), "method": method, "params": params}
        r = self.client.post(self.rpc_url, json=body)
        data = r.json()
        if "error" in data:
            raise RuntimeError(f"A2A 错误 {data['error'].get('code')}: {data['error'].get('message')}")
        return data["result"]

    # ------------------------------------------------------------ 业务方法
    def send(self, text: str, context_id: str | None = None,
             message_id: str | None = None) -> dict:
        """message/send：发一条消息，返回 Task（可能已完成，也可能 working）。"""
        message = {
            "messageId": message_id or str(uuid4()),
            "role": "user",
            "parts": [{"kind": "text", "text": text}],
        }
        if context_id:
            message["contextId"] = context_id
        return self._rpc("message/send", {"message": message})

    def get_task(self, task_id: str) -> dict:
        return self._rpc("tasks/get", {"id": task_id})

    def cancel(self, task_id: str) -> dict:
        return self._rpc("tasks/cancel", {"id": task_id})

    def wait(self, task_id: str, timeout: float = 120, interval: float = 0.5) -> dict:
        """轮询直到任务到达终态。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            task = self.get_task(task_id)
            if (task.get("status") or {}).get("state") in TERMINAL_STATES:
                return task
            time.sleep(interval)
        raise TimeoutError(f"任务 {task_id} 在 {timeout}s 内未完成")

    # ------------------------------------------------------------ 便捷
    def ask(self, text: str) -> str:
        """发一条消息并取回纯文本答案。"""
        task = self.send(text)
        if (task.get("status") or {}).get("state") not in TERMINAL_STATES:
            task = self.wait(task["id"])
        for art in task.get("artifacts") or []:
            for part in art.get("parts") or []:
                if part.get("kind") == "text":
                    return part["text"]
        return ""


def main() -> None:
    import sys

    text = " ".join(sys.argv[1:]).strip() or "现在几点了"
    c = A2AClient()
    print(f"发现 agent: {c.card['name']} v{c.card['version']}")
    print(f"  RPC 地址: {c.rpc_url}")
    print(f"  技能: {[s['id'] for s in c.card.get('skills') or []]}")

    t0 = time.perf_counter()
    task = c.send(text)
    task = c.wait(task["id"], timeout=120) if task["status"]["state"] not in TERMINAL_STATES else task
    print(f"\n问题: {text}")
    print(f"任务: {task['id']} | 状态: {task['status']['state']} | {time.perf_counter()-t0:.2f}s")
    print(f"答案: {c.ask.__doc__ and ''}{task['artifacts'][0]['parts'][0]['text'][:200]}")


if __name__ == "__main__":
    main()
