from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

#本文件在agent/ 子目录，比tools_probe.py 深一层，所以要.parent.parent才能到E:\agent-learn
AGENT_DIR = Path(__file__).resolve().parent #...\agent_core\agent
PROJECT_DIR = AGENT_DIR.parent              #...\agent_core

def load_env() -> None:
    """先找项目.env,再返回week01那份;都没有找到就依赖系统环境。"""
    candidates = [
        PROJECT_DIR / ".env",
        PROJECT_DIR.parent / "llm_client" / ".env",
    ]
    for path in candidates:
        if path.exists():
            load_dotenv(path)
            print(f"[配置]读取{path}")
        load_dotenv()
def settings() -> dict:
    """返回{"api_key","base_url","model","timeout"};缺Key立即退出"""
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        sys.exit(
            "缺少 DEEPSEEK_API_KEY。\n"
            " 修法:把llm_client/.env 复制到 agent_core/.env,"
            "或设置系统环境变量"
        )
    return {
        "api_key" : key,
        "base_url": os.environ.get("DEEPSEEK_BASE_URL","https://api.deepseek.com").rstrip("/"),
        "model": os.environ.get("DEEPSEEK_MODEL","deepseek-flash"),
        "reasoning_effort": os.environ.get("REASONING_EFFORT", "off"),
        "timeout": float(os.environ.get("DEEPSEEK_TIMEOUT","90")),
    }