# AegisTarget backend

AegisTarget'ın konuştuğu, **bilerek hatalı** küçük FastAPI servisi (TDD-2 §15.3). Ana
`aegis-local` paketinden bağımsızdır.

> **Durum (A-Faz 0):** yalnızca `GET /health`. Uç noktalar ve hatalar (T06, T09, T12, T17,
> T18, NET-5XX-002) A-Faz 13'te eklenir.

```bash
cd test-targets/backend
uv run uvicorn app:app --host 127.0.0.1 --port 8000
curl http://127.0.0.1:8000/health          # {"status":"ok"}

# emülatörden erişim
adb reverse tcp:8000 tcp:8000
```

Yalnızca `127.0.0.1`'de dinler; dışarıya açılmamalıdır (IDOR ve kimliksiz uç noktalar içerir).
