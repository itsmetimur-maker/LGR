"""Библиотека знаний: загруженные пользователем книги и статьи (TXT, MD, DOCX, PDF).

Текст режется на фрагменты, для каждого считается вектор (bge-m3); при вопросе находятся ближайшие
по смыслу фрагменты, и ИИ ссылается на документ и место в нём. Всё хранится локально в базе.
"""
from __future__ import annotations

import io
import re
import sqlite3
import zipfile
from xml.etree import ElementTree

from ..repo import ValidationError, now_ms

CHUNK = 900        # символов во фрагменте
MAX_BYTES = 40 * 1024 * 1024


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1251"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return data.decode("utf-8", "replace")


def _docx(data: bytes) -> str:
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
    paras = []
    for p in root.iter(ns + "p"):
        t = "".join(x.text or "" for x in p.iter(ns + "t"))
        if t.strip():
            paras.append(t)
    return "\n\n".join(paras)


def _pdf(data: bytes) -> list[tuple[str, str]]:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ValidationError("Для PDF нужен пакет pypdf: выполните  pip install pypdf") from None
    out = []
    for i, page in enumerate(PdfReader(io.BytesIO(data)).pages, 1):
        t = (page.extract_text() or "").strip()
        if t:
            out.append((f"стр. {i}", t))
    if not out:
        raise ValidationError("В PDF нет текстового слоя (похоже, это скан) — такой файл прочитать нельзя")
    return out


def extract(filename: str, data: bytes) -> list[tuple[str, str]]:
    """Файл → список (место, текст)."""
    if len(data) > MAX_BYTES:
        raise ValidationError("Файл больше 40 МБ")
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    try:
        if ext == "pdf":
            return _pdf(data)
        if ext == "docx":
            return [("", _docx(data))]
        if ext in ("txt", "md", "markdown", ""):
            return [("", _decode(data))]
    except ValidationError:
        raise
    except Exception as e:  # повреждённый файл
        raise ValidationError(f"Не удалось прочитать файл: {e}") from None
    raise ValidationError(f"Формат .{ext} не поддерживается. Подходят: TXT, MD, DOCX, PDF")


def split(parts: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Резка на фрагменты по абзацам, примерно по CHUNK символов."""
    out = []
    for loc, text in parts:
        text = re.sub(r"[ \t]+", " ", text.replace("\r", ""))
        paras = [p.strip() for p in re.split(r"\n\s*\n|\n(?=[А-ЯA-Z0-9•\-])", text) if p.strip()]
        buf = ""
        for p in paras:
            while len(p) > CHUNK * 1.5:                       # очень длинный абзац — режем по предложениям
                cut = p.rfind(". ", 0, CHUNK) + 1 or CHUNK
                out.append((loc, (buf + " " + p[:cut]).strip())); buf = ""; p = p[cut:].strip()
            if len(buf) + len(p) > CHUNK and buf:
                out.append((loc, buf)); buf = p
            else:
                buf = (buf + "\n" + p).strip()
        if buf:
            out.append((loc, buf))
    return [(loc or f"фрагмент {i}", t) for i, (loc, t) in enumerate(out, 1) if len(t) > 40]


def add_doc(conn: sqlite3.Connection, filename: str, data: bytes, title: str | None = None,
            source_type: str = "document", author: str = "", year: str = "", url: str = "", notes: str = "") -> dict:
    """Добавить внешний источник; происхождение сохраняется отдельно от личного журнала."""
    chunks = split(extract(filename, data))
    if not chunks:
        raise ValidationError("В файле не найден текст")
    title = (title or re.sub(r"\.[A-Za-z0-9]+$", "", filename)).strip()[:200] or "Без названия"
    source_type = source_type if source_type in ("book", "article", "website", "document") else "document"
    author, year, url, notes = (str(x or "").strip()[:limit] for x, limit in ((author, 200), (year, 20), (url, 1000), (notes, 1000)))
    cur = conn.execute("INSERT INTO kb_docs (t, title, file, chars, chunks) VALUES (?, ?, ?, ?, ?)",
                       (now_ms(), title, filename, sum(len(t) for _, t in chunks), len(chunks)))
    doc_id = cur.lastrowid
    conn.execute("INSERT INTO kb_source_metadata (doc_id, source_type, author, year, url, notes) VALUES (?, ?, ?, ?, ?, ?)",
                 (doc_id, source_type, author, year, url, notes))
    conn.executemany("INSERT INTO kb_chunks (doc_id, idx, locator, text) VALUES (?, ?, ?, ?)",
                     [(doc_id, i, loc, t) for i, (loc, t) in enumerate(chunks, 1)])
    return {"id": doc_id, "title": title, "chunks": len(chunks), "sourceType": source_type}


def list_docs(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("""SELECT d.*, COALESCE(m.source_type, 'document') AS source_type, COALESCE(m.author, '') AS author,
                            COALESCE(m.year, '') AS year, COALESCE(m.url, '') AS url, COALESCE(m.notes, '') AS notes,
                            (SELECT COUNT(*) FROM ai_embeddings e JOIN kb_chunks c ON e.kind = 'kb' AND e.ref = CAST(c.id AS TEXT)
                             WHERE c.doc_id = d.id) AS indexed
                            FROM kb_docs d LEFT JOIN kb_source_metadata m ON m.doc_id = d.id ORDER BY d.id""")
    return [{"id": r["id"], "t": r["t"], "title": r["title"], "file": r["file"], "chars": r["chars"], "chunks": r["chunks"], "indexed": r["indexed"], "sourceType": r["source_type"], "author": r["author"], "year": r["year"], "url": r["url"], "notes": r["notes"], "provenance": "external"} for r in rows]


def delete_doc(conn: sqlite3.Connection, doc_id: int) -> None:
    conn.execute("DELETE FROM ai_embeddings WHERE kind = 'kb' AND ref IN (SELECT CAST(id AS TEXT) FROM kb_chunks WHERE doc_id = ?)", (doc_id,))
    conn.execute("DELETE FROM kb_docs WHERE id = ?", (doc_id,))


def get_chunk(conn: sqlite3.Connection, chunk_id: int) -> dict | None:
    r = conn.execute("""SELECT c.*, d.title, COALESCE(m.source_type, 'document') AS source_type, COALESCE(m.author, '') AS author,
                        COALESCE(m.year, '') AS year, COALESCE(m.url, '') AS url, COALESCE(m.notes, '') AS notes
                        FROM kb_chunks c JOIN kb_docs d ON d.id = c.doc_id LEFT JOIN kb_source_metadata m ON m.doc_id = d.id WHERE c.id = ?""", (chunk_id,)).fetchone()
    return {"id": r["id"], "doc": r["title"], "locator": r["locator"], "text": r["text"], "sourceType": r["source_type"], "author": r["author"], "year": r["year"], "url": r["url"], "notes": r["notes"], "provenance": "external"} if r else None


def all_chunks(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    return [("kb", str(r["id"]), r["text"]) for r in conn.execute("SELECT id, text FROM kb_chunks")]
