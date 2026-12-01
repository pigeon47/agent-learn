"""工具公共设施：路径白名单、临时目录、UA、HTML 转文本。"""
from __future__ import annotations

import os

import re
from pathlib import Path

# 工作区根：默认是项目根，可用环境变量 AGENT_WORKSPACE 改成任意目录
_env_root = os.environ.get("AGENT_WORKSPACE", "").strip()
ALLOWED_ROOT = (Path(_env_root).expanduser().resolve() if _env_root
                else Path(__file__).resolve().parents[3])
SCRATCH = ALLOWED_ROOT / "scratch"
SCRATCH.mkdir(parents=True, exist_ok=True)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")
ACCEPT = "zh-CN,zh;q=0.9,en;q=0.8"

_TAG = re.compile(r"(?s)<[^>]+>")
_SCRIPT = re.compile(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>")



def html_to_text(html: str) -> str:
    html = _SCRIPT.sub(" ",html)
    html = _TAG.sub(" ",html)
    html = (html.replace("&nbsp;", " ").replace("&amp;", "&")
                .replace("&lt;", "<").replace("&gt;", ">")
                .replace("&quot;", '"').replace("&#39;", "'"))
    return re.sub(r"\s+", " ", html).strip()



def confirm_outside(kind: str, question: str) -> bool:
    """越权时先问用户；命令行/服务都走 approvals.ask。"""
    from .. import approvals
    reply = approvals.ask(kind, question, ["允许", "拒绝"], default="拒绝")
    return str(reply).strip() in {"允许", "同意", "可以", "yes", "y", "allow", "ok"}


def safe_path(path: str, must_exist: bool = True, ask_outside: bool = True) -> Path:
    p = Path(path)
    if not p.is_absolute():
        p = ALLOWED_ROOT / p
    p = p.resolve()
    if not str(p).startswith(str(ALLOWED_ROOT)):
        if not ask_outside or not confirm_outside(
                "sandbox", f"要访问工作区外的路径 {p}，是否允许？"):
            raise ValueError(f"只能访问工作区 {ALLOWED_ROOT} 以内的路径")
    if must_exist and not p.exists():
        raise ValueError(f"不存在: {path}")
    return p



def scratch_path(path: str) -> Path:
    p = Path(path)
    if not p.is_absolute():
        p = ALLOWED_ROOT / p
    p = p.resolve()
    if not str(p).startswith(str(SCRATCH)):
        raise ValueError(f"只允许写到 {SCRATCH} 以内")
    return p


# ------------------------------------------------------------------ 敏感文件
# 即使在 ALLOWED_ROOT 以内，这些文件也不允许读写（凭据类）
_SENSITIVE_NAMES = {
    ".env", ".env.local", ".env.development", ".env.production",
    "id_rsa", "id_ed25519", "id_dsa", "known_hosts",
    ".netrc", ".pgpass", "credentials",
}
_SENSITIVE_SUFFIX = {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".crt"}
_SENSITIVE_PARTS = {".git", ".ssh", ".aws", ".gnupg", ".kube"}


def is_sensitive(p: Path) -> bool:
    """判断是不是凭据类文件：白名单只保证"路径合法"，这里负责"文件可读"。"""
    name = p.name.lower()
    if name in _SENSITIVE_NAMES or name.startswith(".env"):
        return True
    if p.suffix.lower() in _SENSITIVE_SUFFIX:
        return True
    parts = {part.lower() for part in p.parts}
    return bool(parts & _SENSITIVE_PARTS)


_BLOCKED_NAMES = {"windows", "program files", "program files (x86)",
                  "programdata", "system32", "system volume information"}


def _refresh_dependents() -> None:
    """工作区变了以后，刷新依赖它的模块级常量（如 backup.TRASH）。"""
    try:
        from . import backup
        backup.TRASH = SCRATCH / ".trash"
    except Exception:
        pass


def current_workspace() -> dict:
    return {"root": str(ALLOWED_ROOT), "scratch": str(SCRATCH)}


def set_workspace(path: str, create: bool = True) -> dict:
    """运行时切换工作区。只接受绝对路径，且拒绝系统目录。"""
    global ALLOWED_ROOT, SCRATCH

    raw = (path or "").strip().strip('"')
    if not raw:
        raise ValueError("路径不能为空")

    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise ValueError("请给出绝对路径，例如 D:\\my_project")
    p = p.resolve()

    if p == Path(p.anchor):
        raise ValueError("不能把整个盘符设为工作区")
    if p.name.lower() in _BLOCKED_NAMES:
        raise ValueError(f"不允许把 {p.name} 设为工作区")

    if p.exists() and not p.is_dir():
        raise ValueError(f"{p} 不是目录")
    if not p.exists():
        if not create:
            raise ValueError(f"{p} 不存在")
        p.mkdir(parents=True, exist_ok=True)

    ALLOWED_ROOT = p
    SCRATCH = p / "scratch"
    SCRATCH.mkdir(parents=True, exist_ok=True)
    _refresh_dependents()
    save_state()
    return current_workspace()


# ---------------------------------------------------------------- 权限档位
PERMISSION_MODES = {
    "readonly": "仅查看：不能写/删任何文件",
    "workspace": "工作区修改：工作区内可写，工作区外需你批准",
    "full": "完全权限：任何位置都可写/删，不再询问",
}
_permission = "workspace"


def current_permission() -> dict:
    return {"mode": _permission, "modes": PERMISSION_MODES,
            "workspace": str(ALLOWED_ROOT), "scratch": str(SCRATCH)}


def set_permission(mode: str, confirm: bool = False) -> dict:
    """切换权限档位。full 需要显式 confirm=True（网页会弹一次确认框）。"""
    global _permission
    m = (mode or "").strip().lower()
    if m not in PERMISSION_MODES:
        raise ValueError(f"未知权限档位：{mode}（可选 {', '.join(PERMISSION_MODES)}）")
    if m == "full" and not confirm:
        raise ValueError("切换到「完全权限」需要确认：agent 将不再询问就能改动任意位置的文件")
    _permission = m
    save_state()
    return current_permission()


def ensure_writable(target: Path, what: str = "写入") -> None:
    """写操作前的统一闸门。

    readonly  → 直接拒绝
    full      → 放行
    workspace → scratch/ 内放行；工作区外要求用户批准
    """
    if _permission == "readonly":
        raise ValueError("当前是「仅查看」权限：不能修改文件（可在网页顶部切到工作区修改）")
    if _permission == "full":
        return
    # workspace 模式
    try:
        inside_scratch = str(Path(target).resolve()).startswith(str(SCRATCH))
    except OSError:
        inside_scratch = False
    if inside_scratch:
        return
    if not confirm_outside("sandbox", f"要{what}工作区外的 {target}，是否允许？"):
        raise ValueError(f"用户拒绝{what}工作区外的路径：{target}")


# ---------------------------------------------------------------- 状态持久化
_STATE_FILE_NAME = ".agent_state.json"


def _state_file() -> Path:
    # 状态放在"项目根"，不随工作区漂移，避免换目录后丢配置
    return Path(__file__).resolve().parents[3] / _STATE_FILE_NAME


def save_state() -> None:
    import json
    try:
        _state_file().write_text(json.dumps(
            {"workspace": str(ALLOWED_ROOT), "permission": _permission},
            ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def load_state() -> dict:
    """启动时恢复上次的工作区与权限（文件不存在或路径失效则用默认值）。"""
    global ALLOWED_ROOT, SCRATCH, _permission
    import json

    info = {"workspace": str(ALLOWED_ROOT), "permission": _permission, "restored": False}
    f = _state_file()
    if not f.exists():
        return info
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return info

    ws = str(data.get("workspace") or "").strip()
    if ws:
        p = Path(ws)
        try:
            if p.is_dir():
                ALLOWED_ROOT = p.resolve()
                SCRATCH = ALLOWED_ROOT / "scratch"
                SCRATCH.mkdir(parents=True, exist_ok=True)
                info["workspace"] = str(ALLOWED_ROOT)
                info["restored"] = True
        except OSError:
            pass

    perm = str(data.get("permission") or "").strip()
    if perm in PERMISSION_MODES:
        _permission = perm
        info["permission"] = perm

    _refresh_dependents()
    return info
