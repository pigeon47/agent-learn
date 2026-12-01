r"""文件回滚：写前快照 + 软删除（移到 .trash）+ 恢复。

设计目标：让 agent 的写操作**可撤销**，而不是"写完就没法回头"。

    SCRATCH/.trash/<时间戳>__<原文件名>       ← 每次覆盖/删除前的快照
    delete_file(path)  → 软删除（移进 trash），不真删
    restore_file(name) → 把最近一次快照还原回原位
    list_trash()       → 看有哪些可恢复版本
"""
from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

from .base import SCRATCH, confirm_outside, ensure_writable, scratch_path

TRASH = SCRATCH / ".trash"


def _ensure_trash() -> None:
    TRASH.mkdir(parents=True, exist_ok=True)


def snapshot(path: Path) -> Path | None:
    """写之前先备份到 .trash；文件不存在就跳过。"""
    if not path.exists() or not path.is_file():
        return None
    _ensure_trash()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    dst = TRASH / f"{stamp}__{path.name}"
    shutil.copy2(path, dst)
    return dst


def delete_file(path: str) -> dict:
    """软删除：移到 .trash，可 restore_file 还原。"""
    try:
        p = scratch_path(path)
    except ValueError:
        if not confirm_outside("danger", f"要删除工作区内的文件 {path}（不可自动回滚），是否允许？"):
            raise
        p = Path(path).resolve()
        if p.exists():
            p.unlink()
            return {"deleted": str(p), "soft": False}
        raise ValueError(f"文件不存在：{path}")

    if not p.exists():
        raise ValueError(f"文件不存在：{path}")
    ensure_writable(p, what="删除")
    _ensure_trash()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    dst = TRASH / f"{stamp}__{p.name}"
    shutil.move(str(p), str(dst))
    return {"deleted": f"scratch/{p.name}", "soft": True,
            "trash": f"scratch/.trash/{dst.name}",
            "restore_hint": f"restore_file('{p.name}')"}


def list_trash(limit: int = 20) -> dict:
    """列出可恢复的快照（按时间倒序）。"""
    _ensure_trash()
    items = sorted(TRASH.glob("*__*"), key=lambda p: p.stat().st_mtime, reverse=True)
    return {"count": len(items), "items": [
        {"trash": f"scratch/.trash/{p.name}", "name": p.name, "size": p.stat().st_size}
        for p in items[:limit]
    ]}


def restore_file(name: str) -> dict:
    """把最近一次快照还原。

    name 可以是：
        原文件名（report.md）→ 找最新的 <时间戳>__report.md
        trash 文件名（20261120-101500-123__report.md）→ 精确还原
    """
    _ensure_trash()
    key = Path(name).name

    if "__" in key and (TRASH / key).exists():
        src = TRASH / key
        target_name = key.split("__", 1)[1]
    else:
        candidates = sorted(TRASH.glob(f"*__{key}"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not candidates:
            raise ValueError(f".trash 里没有 {name} 的备份")
        src = candidates[0]
        target_name = key

    dst = SCRATCH / target_name
    ensure_writable(dst, what="恢复")
    shutil.copy2(src, dst)
    return {"restored": f"scratch/{target_name}", "from": f"scratch/.trash/{src.name}",
            "size": dst.stat().st_size}


SPECS = [
    {"type": "function", "function": {
        "name": "delete_file",
        "description": "删除文件（软删除：移到 scratch/.trash，可用 restore_file 还原）。只能删 scratch/ 下的文件；删其它位置需要用户批准。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "文件路径，如 scratch/report.md"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "restore_file",
        "description": "恢复被删除/被覆盖的文件（从 scratch/.trash 取最近一次快照）。",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": "原文件名，如 report.md"}},
            "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "list_trash",
        "description": "查看 scratch/.trash 里有哪些可恢复的历史版本。",
        "parameters": {"type": "object", "properties": {
            "limit": {"type": "integer", "description": "最多显示几条，默认 20"}}}}},
]

IMPL = {
    "delete_file": delete_file,
    "restore_file": restore_file,
    "list_trash": list_trash,
}
