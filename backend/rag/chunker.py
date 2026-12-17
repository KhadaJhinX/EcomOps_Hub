"""文档切块器：按 Markdown 标题分层切分，再按句/字数滑窗，保留语义边界。"""

from __future__ import annotations

import re

_SENT_SPLIT = re.compile(r"(?<=[。！？；\n])")
_HEADING = re.compile(r"^(#{1,6})\s*(.+)$", re.MULTILINE)


def _split_long(text: str, size: int, overlap: int) -> list[str]:
    """对超长段落按句子边界滑窗切分。"""
    if len(text) <= size:
        return [text] if text.strip() else []
    sentences = [s for s in _SENT_SPLIT.split(text) if s.strip()]
    chunks: list[str] = []
    buf = ""
    for s in sentences:
        if len(buf) + len(s) <= size:
            buf += s
        else:
            if buf.strip():
                chunks.append(buf.strip())
            tail = buf[-overlap:] if overlap and len(buf) > overlap else ""
            buf = tail + s
    if buf.strip():
        chunks.append(buf.strip())
    return chunks


def chunk_document(content: str, size: int = 320, overlap: int = 60) -> list[dict]:
    """返回 [{seq, text, heading}]。"""
    if not content.strip():
        return []

    # 1) 按标题做粗切分，记录层级路径
    sections: list[tuple[str, str]] = []
    matches = list(_HEADING.finditer(content))
    if not matches:
        sections.append(("", content))
    else:
        if matches[0].start() > 0 and content[: matches[0].start()].strip():
            sections.append(("", content[: matches[0].start()]))
        stack: list[str] = []
        for i, m in enumerate(matches):
            level = len(m.group(1))
            title = m.group(2).strip()
            stack = stack[: level - 1] + [title]
            heading_path = " > ".join(stack)
            body_start = m.end()
            body_end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
            body = content[body_start:body_end].strip()
            if body:
                sections.append((heading_path, body))

    # 2) 段内滑窗
    out: list[dict] = []
    seq = 0
    for heading, body in sections:
        for para in re.split(r"\n\s*\n", body):
            para = para.strip()
            if not para:
                continue
            for piece in _split_long(para, size, overlap):
                prefix = f"[{heading}] " if heading else ""
                text = prefix + piece
                if len(text) < 12:
                    continue
                out.append({"seq": seq, "text": text, "heading": heading})
                seq += 1
    return out
