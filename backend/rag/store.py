"""知识库持久化：加载 data/kb/*.md → 切块 → 向量化 → 落库。"""

from __future__ import annotations

import hashlib
from pathlib import Path

from .. import db
from ..config import KB_DIR
from . import chunker, embedder


def _doc_category(path: Path, meta: dict) -> str:
    return meta.get("category") or path.stem.split("-")[-1]


def _parse_front_matter(text: str) -> tuple[dict, str]:
    """极简 YAML front matter 解析（仅支持 key: value）。"""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    meta: dict = {}
    for line in text[3:end].strip().splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, text[end + 4 :]


def load_kb_files() -> list[dict]:
    docs: list[dict] = []
    if not KB_DIR.exists():
        return docs
    for path in sorted(KB_DIR.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        meta, body = _parse_front_matter(raw)
        docs.append(
            {
                "title": meta.get("title") or path.stem,
                "category": _doc_category(path, meta),
                "source": meta.get("source") or f"kb/{path.name}",
                "content": body.strip(),
                "file": path.name,
            }
        )
    return docs


def _fingerprint() -> str:
    h = hashlib.md5()
    for path in sorted(KB_DIR.glob("*.md")):
        st = path.stat()
        h.update(f"{path.name}:{st.st_size}:{int(st.st_mtime)}".encode())
    return h.hexdigest()


def _get_fp() -> str:
    row = db.query_one("SELECT value_json FROM app_settings WHERE key='kb_fingerprint'")
    return db.jload(row["value_json"], {}).get("fp", "") if row else ""


def _set_fp(fp: str) -> None:
    db.execute(
        "INSERT INTO app_settings(key, value_json, updated_at, updated_by) VALUES('kb_fingerprint',?,?,?)"
        " ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
        (db.jdump({"fp": fp}), db.now(), "system"),
    )


def reindex_all(force: bool = True) -> dict:
    """全量重建知识库索引。"""
    cfg = db.get_setting("rag")
    emb = embedder.Embedder(cfg)
    size = int(cfg.get("chunk_size", 320))
    overlap = int(cfg.get("chunk_overlap", 60))

    docs = load_kb_files()
    if force:
        db.execute("DELETE FROM kb_chunks")
        db.execute("DELETE FROM kb_documents")

    total_chunks = 0
    for d in docs:
        doc_id = db.execute(
            "INSERT INTO kb_documents(title, category, source, content, created_at) VALUES(?,?,?,?,?)",
            (d["title"], d["category"], d["source"], d["content"], db.now()),
        )
        pieces = chunker.chunk_document(d["content"], size, overlap)
        if not pieces:
            continue
        vectors = emb.embed([p["text"] for p in pieces])
        rows = [
            (doc_id, p["seq"], p["text"], embedder.dumps(v))
            for p, v in zip(pieces, vectors)
        ]
        db.executemany(
            "INSERT INTO kb_chunks(doc_id, seq, text, embedding) VALUES(?,?,?,?)", rows
        )
        total_chunks += len(rows)

    _set_fp(_fingerprint())
    return {"documents": len(docs), "chunks": total_chunks, "embedder": emb.name}


def ensure_kb_index() -> dict:
    fp = _fingerprint()
    row = db.query_one("SELECT COUNT(*) AS c FROM kb_chunks")
    if (row or {}).get("c", 0) == 0 or _get_fp() != fp:
        return reindex_all(force=True)
    return {"documents": 0, "chunks": (row or {}).get("c", 0), "embedder": "cached"}


def kb_stats() -> dict:
    docs = db.query_one("SELECT COUNT(*) AS c FROM kb_documents") or {"c": 0}
    chunks = db.query_one("SELECT COUNT(*) AS c FROM kb_chunks") or {"c": 0}
    cats = db.query(
        "SELECT category, COUNT(*) AS c FROM kb_documents GROUP BY category"
    )
    return {
        "documents": docs["c"],
        "chunks": chunks["c"],
        "categories": cats,
        "files": [p.name for p in sorted(KB_DIR.glob("*.md"))],
    }
