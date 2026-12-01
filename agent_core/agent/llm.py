"""一次API请求,只负责"发出去,拿回来",不含任何循环逻辑。（第 11 周：加重试与退避）"""
from __future__ import annotations

import json
import random
import time

import httpx

# 这些状态码值得重试；其余 4xx（400/401/422）说明请求本身有问题，重试没意义
RETRY_STATUS = {429, 500, 502, 503, 504}

# 网络层异常也值得重试
RETRY_EXC = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)



class _Retry(Exception):
    """内部信号：这次失败可以重试。"""


class Canceled(Exception):
    """用户中途取消：带出已经收到的部分内容。"""

    def __init__(self, partial: str = "") -> None:
        super().__init__("canceled by user")
        self.partial = partial



def _backoff(attempt: int, base: float = 1.0, cap: float = 8.0) -> None:
    """指数退避 + 抖动：1s → 2s → 4s（上限 8s），加 0~0.3s 随机避免齐步重试。"""
    delay = min(cap, base* (2 ** (attempt - 1)))
    time.sleep(delay + random.uniform(0, 0.3))



REASONING_MODES = ("off", "low", "medium", "high")


def _reasoning_mode(cfg: dict) -> str:
    mode = str(cfg.get("reasoning_effort") or "off").strip().lower()
    if mode in ("", "none", "disabled", "0", "false"):
        return "off"
    return mode if mode in ("low", "medium", "high") else "off"


def _reasoning_payload(cfg: dict) -> dict:
    """把推理强度翻译成请求参数：off 关思考；其余开思考并给强度。"""
    mode = _reasoning_mode(cfg)
    if mode == "off":
        return {"thinking": {"type": "disabled"}}
    return {"thinking": {"type": "enabled"}, "reasoning_effort": mode}


def _merge_reasoning_usage(usage: dict) -> dict:
    """把 completion_tokens_details.reasoning_tokens 提到 usage['reasoning_tokens']。"""
    if not isinstance(usage, dict):
        return usage
    detail = usage.get("completion_tokens_details") or {}
    rt = detail.get("reasoning_tokens")
    if rt:
        usage = dict(usage)
        usage["reasoning_tokens"] = rt
    return usage


def _max_attempts(cfg: dict) -> int:
    return max(1, int(cfg.get("max_attempts", 3)))



def chat(cfg: dict, messages: list[dict], tools: list[dict] | None = None,
         on_reasoning=None) -> tuple[dict, dict]:
    """返回(message, usage)。5xx/429/超时会重试，4xx 立即抛。"""

    payload: dict = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": 0.0,
    }
    payload.update(_reasoning_payload(cfg))     # 推理强度：off 关思考，其余开并给强度
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"         # 只能用 auto, required/指定工具会 400

    url = f"{cfg['base_url']}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    attempts = _max_attempts(cfg)
    last_err = ""

    for attempt in range(1, attempts + 1):
        try:
            with httpx.Client(timeout=cfg["timeout"]) as client:
                resp = client.post(url, headers=headers, json=payload)
        except RETRY_EXC as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            if attempt == attempts:
                raise RuntimeError(f"网络错误 (已重试 {attempts} 次) : {last_err}") from exc
            _backoff(attempt)
            continue

        if resp.status_code == 200:
            data = resp.json()
            message = data["choices"][0]["message"]
            think = (message.get("reasoning_content") or "").strip()
            if think:
                message["reasoning"] = think
                if on_reasoning is not None:
                    on_reasoning(think)
            return message, _merge_reasoning_usage(data.get("usage") or {})

        if resp.status_code not in RETRY_STATUS:
            raise RuntimeError(f"HTTP{resp.status_code}: {resp.text[:300]}")

        last_err = f"HTTP{resp.status_code}: {resp.text[:200]}"
        if attempt == attempts:
            break
        _backoff(attempt)

    raise RuntimeError(f"模型服务不可用 (已重试 {attempts} 次) : {last_err}")



def chat_stream(cfg: dict, messages: list[dict], tools: list[dict] | None = None,
                on_delta=None, cancel_check=None, on_reasoning=None) -> tuple[dict, dict]:
    """流式版本: 边收边回调 on_delta(文本片段), 最后返回和 chat() 同形状的 (message, usage).

    关注点：
        1.工具调用的轮次里 delta.content 是空的, 只有 tool_calls 分片,
          所以 on_delta 不会打印任何东西——这正是我们想要的 (用户看不到内部调度)。
        2.tool_calls 的 arguments 是**分片**拼起来的, 必须按 index 累积。
        3. usage 大多数情况下只在最后一块出现, 取不到就是 0。
        4.（第 11 周）连接/状态码阶段可重试；一旦开始吐数据就不再重试
          ——否则用户会看到重复内容。
    """
    payload: dict = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": 0.0,
        "stream": True,
    }
    payload.update(_reasoning_payload(cfg))     # 推理强度
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    url = f"{cfg['base_url']}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    attempts = _max_attempts(cfg)
    last_err = ""

    for attempt in range(1, attempts + 1):
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_slots: dict[int, dict] = {}
        usage: dict = {}
        try:
            with httpx.Client(timeout=cfg["timeout"]) as client:
                with client.stream("POST", url, headers=headers, json=payload) as resp:
                    if resp.status_code != 200:
                        body = resp.read().decode("utf-8", "replace")
                        if resp.status_code in RETRY_STATUS and attempt < attempts:
                            raise _Retry(f"HTTP{resp.status_code}: {body[:200]}")
                        raise RuntimeError(f"HTTP {resp.status_code}: {body[:300]}")

                    for line in resp.iter_lines():
                        if cancel_check is not None and cancel_check():
                            raise Canceled("".join(content_parts))
                        line = line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[len("data:"):].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue

                        if chunk.get("usage"):
                            usage = chunk["usage"]

                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}

                        think = delta.get("reasoning_content")
                        if think:
                            reasoning_parts.append(think)
                            if on_reasoning is not None:
                                on_reasoning(think)

                        piece = delta.get("content")
                        if piece:
                            content_parts.append(piece)
                            if on_delta:
                                on_delta(piece)

                        for tc in delta.get("tool_calls") or []:
                            idx = tc.get("index", 0)
                            slot = tool_slots.setdefault(
                                idx, {"id": "", "type": "function",
                                      "function": {"name": "", "arguments": ""}})
                            if tc.get("id"):
                                slot["id"] = tc["id"]
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                slot["function"]["name"] = fn["name"]
                            if fn.get("arguments"):
                                slot["function"]["arguments"] += fn["arguments"]

            message: dict = {"role": "assistant", "content": "".join(content_parts)}
            if reasoning_parts:
                message["reasoning"] = "".join(reasoning_parts)
            if tool_slots:
                message["tool_calls"] = [tool_slots[i] for i in sorted(tool_slots)]
            return message, usage
        
        except Canceled:
            raise
        except _Retry as exc:
            last_err = str(exc)
            if attempt == attempts:
                break
            _backoff(attempt)
        except RETRY_EXC as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            if attempt == attempts:
                raise RuntimeError(f"网络错误 (已重试 {attempts} 次) : {last_err}") from exc
            _backoff(attempt)

    raise RuntimeError(f"模型服务不可用 (已重试 {attempts} 次) : {last_err}")