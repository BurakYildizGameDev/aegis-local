"""AegisTarget backend — bilerek hatalı küçük FastAPI servisi (TDD-2 §15.3).

    POST /login          düz HTTP'de de çalışır (T09); token döner
    GET  /notes          kullanıcının notları; kaos ile `items` silinince istemci çöker (T12)
    POST /notes          idempotent değil: aynı istek iki kez gelirse iki not oluşur (T06)
    GET  /notes/{id}     sahiplik kontrolü YOK: başkasının notu da okunur (T17)
    GET  /admin/stats    kimlik doğrulama YOK (T18)
    GET  /search?q=      SQL'i birleştirir, hata metnini 500 gövdesinde döndürür (NET-5XX-002)
    GET  /search/page?q= girdiyi HTML'e kodlamadan yazar (NET-REFL-001)
    POST /__reset        yalnızca AEGIS_TARGET_TEST_MODE=1 iken; veritabanını sıfırlar
    GET  /health

Veri bellekteki SQLite'tadır; süreç kapanınca kaybolur. `AEGIS_TARGET_DB=<dosya>` ile kalıcı olur.
Emülatörden erişim: `adb reverse tcp:8000 tcp:8000` → cihazda 127.0.0.1:8000.
"""

import html
import os
import secrets
import sqlite3
import threading
from collections.abc import Iterable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

# AegisTarget'ın giriş bilgileri (README) + IDOR testi için ikinci kullanıcı.
USERS = (("demo@aegis.test", "Aegis-2026"), ("demo2@aegis.test", "Aegis-2027"))
SCHEMA = """
DROP TABLE IF EXISTS users; DROP TABLE IF EXISTS tokens; DROP TABLE IF EXISTS notes;
CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT UNIQUE, password TEXT);
CREATE TABLE tokens (token TEXT PRIMARY KEY, user_id INTEGER);
CREATE TABLE notes (id INTEGER PRIMARY KEY, owner_id INTEGER, title TEXT, body TEXT);
"""


class LoginRequest(BaseModel):
    email: str
    password: str


class NoteRequest(BaseModel):
    title: str
    body: str = ""


class Store:
    """Tek bağlantı + kilit: FastAPI senkron uç noktaları birden çok thread'de çalıştırır."""

    def __init__(self, path: str) -> None:
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self.reset()

    def reset(self) -> None:
        with self._lock, self._db:
            self._db.executescript(SCHEMA)
            self._db.executemany("INSERT INTO users (email, password) VALUES (?, ?)", USERS)
            self._db.executemany(
                "INSERT INTO notes (owner_id, title, body) VALUES (?, ?, ?)",
                [(1, "Alışveriş", "süt, ekmek"), (1, "Toplantı", "14:00"), (2, "Özel not", "yalnızca demo2")],
            )

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self._db.execute(sql, tuple(params)).fetchall()]

    def insert(self, sql: str, params: Iterable[Any]) -> int:
        with self._lock, self._db:
            return int(self._db.execute(sql, tuple(params)).lastrowid or 0)


def create_app(db_path: str | None = None, test_mode: bool | None = None) -> FastAPI:
    app = FastAPI(title="AegisTarget backend", version="0.1.2")
    store = Store(db_path or os.environ.get("AEGIS_TARGET_DB", ":memory:"))
    testing = os.environ.get("AEGIS_TARGET_TEST_MODE") == "1" if test_mode is None else test_mode

    def current_user(authorization: Annotated[str, Header()] = "") -> int:
        token = authorization.removeprefix("Bearer ").strip()
        rows = store.query("SELECT user_id FROM tokens WHERE token = ?", [token])
        if not rows:
            raise HTTPException(401, "geçersiz ya da eksik token")
        return int(rows[0]["user_id"])

    User = Annotated[int, Depends(current_user)]

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/login")
    def login(request: LoginRequest) -> dict[str, Any]:
        rows = store.query(
            "SELECT id, email FROM users WHERE email = ? AND password = ?", [request.email, request.password]
        )
        if not rows:
            raise HTTPException(401, "e-posta ya da parola hatalı")
        token = secrets.token_urlsafe(24)
        store.insert("INSERT INTO tokens (token, user_id) VALUES (?, ?)", [token, rows[0]["id"]])
        return {"access_token": token, "token_type": "bearer", "user": rows[0]}

    @app.get("/notes")
    def list_notes(user: User) -> dict[str, Any]:
        items = store.query("SELECT id, title, body FROM notes WHERE owner_id = ? ORDER BY id", [user])
        return {"items": items, "total": len(items)}

    @app.post("/notes", status_code=201)
    def create_note(request: NoteRequest, user: User) -> dict[str, Any]:
        # T06: istek kimliği ya da tekilleştirme yok; çift dokunma iki kayıt oluşturur.
        note_id = store.insert(
            "INSERT INTO notes (owner_id, title, body) VALUES (?, ?, ?)", [user, request.title, request.body]
        )
        return {"id": note_id, "title": request.title, "body": request.body}

    @app.get("/notes/{note_id}")
    def read_note(note_id: int, user: User) -> dict[str, Any]:
        # T17: `owner_id = user` koşulu bilerek yok.
        rows = store.query("SELECT id, title, body FROM notes WHERE id = ?", [note_id])
        if not rows:
            raise HTTPException(404, "not bulunamadı")
        return rows[0]

    @app.get("/admin/stats")
    def admin_stats() -> dict[str, Any]:
        # T18: kimlik doğrulama bilerek yok.
        users = store.query("SELECT email FROM users ORDER BY id")
        notes = store.query("SELECT COUNT(*) AS n FROM notes")[0]["n"]
        return {"users": [row["email"] for row in users], "notes": notes}

    @app.get("/search", response_model=None)
    def search(q: str = "") -> dict[str, Any] | JSONResponse:
        # NET-5XX-002: girdi SQL'e birleştirilir, veritabanı hatası istemciye olduğu gibi döner.
        sql = f"SELECT id, title FROM notes WHERE title LIKE '%{q}%'"
        try:
            return {"query": q, "results": store.query(sql)}
        except sqlite3.Error as exc:
            return JSONResponse({"error": f"sqlite3.{type(exc).__name__}: {exc}", "sql": sql}, 500)

    @app.get("/search/page")
    def search_page(q: str = "") -> HTMLResponse:
        # NET-REFL-001: girdi HTML'e kodlanmadan yazılır (doğrusu `html.escape(q)`).
        found = store.query("SELECT title FROM notes WHERE instr(title, ?) > 0", [q])
        items = "".join(f"<li>{html.escape(row['title'])}</li>" for row in found)
        return HTMLResponse(f"<html><body><p>Aranan: {q}</p><ul>{items}</ul></body></html>")

    @app.post("/__reset")
    def reset() -> dict[str, str]:
        if not testing:
            raise HTTPException(404, "Not Found")
        store.reset()
        return {"status": "reset"}

    return app


app = create_app()
