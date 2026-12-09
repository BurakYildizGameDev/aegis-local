"""AegisTarget backend — A-Faz 0 iskeleti.

Uç noktalar ve bilerek eklenen hatalar A-Faz 13'te gelir (TDD-2 §15.3):

    POST /login          düz HTTP'de de çalışır (T09); token döner
    GET  /notes          kaos ile `items` silinince istemci çöker (T12)
    POST /notes          idempotent değil, debounce yok (T06)
    GET  /notes/{id}     sahiplik kontrolü yok (T17)
    GET  /admin/stats    kimlik doğrulama yok (T18)
    GET  /search?q=      SQL hata mesajını 500 gövdesinde döndürür (NET-5XX-002)
    POST /__reset        yalnızca test modunda; veritabanını sıfırlar

Emülatörden erişim: `adb reverse tcp:8000 tcp:8000` → cihazda 127.0.0.1:8000.
"""

from fastapi import FastAPI

app = FastAPI(title="AegisTarget backend", version="0.0.1")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
