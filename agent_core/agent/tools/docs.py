r"""文档生成工具：docx / xlsx / pdf（都只能写 scratch/）。

为什么需要它：write_file 只能写纯文本；用户要的"文档"通常是 Word/Excel/PDF。
实现要点：
    - docx：python-docx，支持 # / ## 标题、- 列表、普通段落
    - xlsx：openpyxl，rows 支持"二维数组"或"对象数组"
    - pdf ：reportlab + 内置中文 CID 字体 STSong-Light（不需要外部字体文件）
"""
from __future__ import annotations

import json
from pathlib import Path

from .backup import snapshot
from .base import ensure_writable, scratch_path


def _norm_name(filename: str, default_ext: str) -> str:
    name = (filename or "").strip() or f"output{default_ext}"
    if not name.lower().endswith(default_ext):
        name += default_ext
    return name


def make_docx(filename: str, title: str, content: str) -> dict:
    """生成 Word 文档。content 里 # 开头当标题、- 开头当列表，其余当段落。"""
    from docx import Document

    name = _norm_name(filename, ".docx")
    path = scratch_path(f"scratch/{name}")
    path.parent.mkdir(parents=True, exist_ok=True)

    doc = Document()
    if title.strip():
        doc.add_heading(title.strip(), level=0)
    for raw in (content or "").splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith("### "):
            doc.add_heading(line[4:].strip(), level=3)
        elif line.startswith("## "):
            doc.add_heading(line[3:].strip(), level=2)
        elif line.startswith("# "):
            doc.add_heading(line[2:].strip(), level=1)
        elif line.lstrip().startswith(("- ", "* ")):
            doc.add_paragraph(line.lstrip()[2:].strip(), style="List Bullet")
        else:
            doc.add_paragraph(line)
    snapshot(path)
    ensure_writable(path)
    doc.save(str(path))
    return {"path": f"scratch/{name}", "size": path.stat().st_size,
            "download": f"/download?path=scratch/{name}"}


def make_xlsx(filename: str, rows: str = "", headers: str = "") -> dict:
    """生成 Excel。rows 传 JSON：二维数组 或 对象数组；headers 传逗号分隔列名。"""
    from openpyxl import Workbook

    name = _norm_name(filename, ".xlsx")
    path = scratch_path(f"scratch/{name}")
    path.parent.mkdir(parents=True, exist_ok=True)

    data = json.loads(rows) if isinstance(rows, str) and rows.strip() else rows
    if not isinstance(data, list):
        raise ValueError("rows 必须是 JSON 数组")

    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"

    head = [h.strip() for h in headers.split(",") if h.strip()] if headers else []
    if not head and data and isinstance(data[0], dict):
        head = list(data[0].keys())
    if head:
        ws.append(head)

    for row in data:
        if isinstance(row, dict):
            ws.append([row.get(h, "") for h in head])
        elif isinstance(row, (list, tuple)):
            ws.append(list(row))
        else:
            ws.append([row])

    snapshot(path)
    ensure_writable(path)
    wb.save(str(path))
    return {"path": f"scratch/{name}", "size": path.stat().st_size,
            "rows": len(data), "download": f"/download?path=scratch/{name}"}


def make_pdf(filename: str, title: str, content: str) -> dict:
    """生成 PDF（内置中文 CID 字体，无需额外字体文件）。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    name = _norm_name(filename, ".pdf")
    path = scratch_path(f"scratch/{name}")
    path.parent.mkdir(parents=True, exist_ok=True)

    try:
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        font = "STSong-Light"
    except Exception:                    # pragma: no cover
        font = "Helvetica"

    styles = getSampleStyleSheet()
    body = ParagraphStyle("cn", parent=styles["Normal"], fontName=font,
                          fontSize=11, leading=18)
    head = ParagraphStyle("cnH", parent=styles["Heading1"], fontName=font, fontSize=18)

    story = []
    if title.strip():
        story += [Paragraph(title.strip(), head), Spacer(1, 12)]
    for raw in (content or "").splitlines():
        text = raw.strip()
        if not text:
            story.append(Spacer(1, 6))
            continue
        story.append(Paragraph(text.replace("&", "&amp;").replace("<", "&lt;"), body))

    snapshot(path)
    ensure_writable(path)
    SimpleDocTemplate(str(path), pagesize=A4).build(story)
    return {"path": f"scratch/{name}", "size": path.stat().st_size,
            "download": f"/download?path=scratch/{name}"}


def ask_user(question: str, options: str = "") -> dict:
    """任务中途向用户提问（澄清需求/确认做法）。"""
    from .. import approvals

    opts = [o.strip() for o in options.split(",") if o.strip()] if options else None
    # 用户不回答时必须中止，而不是让 agent 自己决定
    reply = approvals.ask("clarify", question, opts, default="", on_timeout="raise")
    return {"question": question, "reply": reply}


SPECS = [
    {"type": "function", "function": {
        "name": "make_docx",
        "description": "生成 Word 文档（.docx）。content 支持 # / ## 标题、- 列表。文件名只写名字即可，会自动落到 scratch/ 并附带下载链接。",
        "parameters": {"type": "object", "properties": {
            "filename": {"type": "string", "description": "文件名，如 report.docx"},
            "title": {"type": "string", "description": "文档标题"},
            "content": {"type": "string", "description": "正文，多行文本"}},
            "required": ["filename", "content"]}}},
    {"type": "function", "function": {
        "name": "make_xlsx",
        "description": "生成 Excel 表格（.xlsx）。rows 传 JSON 数组（二维数组或对象数组）。",
        "parameters": {"type": "object", "properties": {
            "filename": {"type": "string", "description": "文件名，如 data.xlsx"},
            "rows": {"type": "string", "description": "JSON 数组，如 [[\"姓名\",\"分数\"],[\"张三\",90]]"},
            "headers": {"type": "string", "description": "可选，逗号分隔列名"}},
            "required": ["filename", "rows"]}}},
    {"type": "function", "function": {
        "name": "make_pdf",
        "description": "生成 PDF（.pdf），内置中文字体。适合最终交付的阅读版。",
        "parameters": {"type": "object", "properties": {
            "filename": {"type": "string", "description": "文件名，如 report.pdf"},
            "title": {"type": "string", "description": "标题"},
            "content": {"type": "string", "description": "正文"}},
            "required": ["filename", "content"]}}},
    {"type": "function", "function": {
        "name": "ask_user",
        "description": "任务中途向用户提问（需求不清、要在两种做法间选择、需要授权时）。会暂停并等待用户回答。",
        "parameters": {"type": "object", "properties": {
            "question": {"type": "string", "description": "要问用户的话"},
            "options": {"type": "string", "description": "可选，逗号分隔的选项"}},
            "required": ["question"]}}},
]

IMPL = {
    "make_docx": make_docx,
    "make_xlsx": make_xlsx,
    "make_pdf": make_pdf,
    "ask_user": ask_user,
}
