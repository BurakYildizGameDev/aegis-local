# AegisTarget backend

AegisTarget'ın konuştuğu, **bilerek hatalı** küçük FastAPI servisi (TDD-2 §15.3). Ana
`aegis-local` paketinden bağımsızdır.

| Uç nokta | Hata |
|---|---|
| `POST /login` | Düz HTTP üzerinden de çalışır (T09); `access_token` döner |
| `GET /notes` | Normal; yanıttan `items` silinirse istemci çöker (T12) |
| `POST /notes` | İdempotent değil: aynı istek iki not oluşturur (T06) |
| `GET /notes/{id}` | Sahiplik kontrolü yok (T17) |
| `GET /admin/stats` | Kimlik doğrulama yok (T18) |
| `GET /search?q=` | SQL hata mesajını 500 gövdesinde döndürür (`NET-5XX-002`); ör. `q='` |
| `GET /search/page?q=` | Girdiyi HTML'e kodlamadan yazar (`NET-REFL-001`); ör. `q=<b>x` |
| `POST /__reset` | Veritabanını sıfırlar; yalnızca `AEGIS_TARGET_TEST_MODE=1` iken, yoksa 404 |
| `GET /health` | — |

```bash
cd test-targets/backend
uv run python serve.py                     # HTTP 8000 + HTTPS 8443 (kendi imzalı sertifika), aynı veri
curl http://127.0.0.1:8000/health          # {"status":"ok"}

# proxy'siz koşuda emülatörden erişim (`aegis run --enable-proxy` ile gerekmez)
adb reverse tcp:8000 tcp:8000
```

Kullanıcılar: `demo@aegis.test` / `Aegis-2026` ve `demo2@aegis.test` / `Aegis-2027`. Veri bellektedir, süreç
kapanınca kaybolur; kalıcı olması için `AEGIS_TARGET_DB=<dosya>`.

Yalnızca `127.0.0.1`'de dinler; dışarıya açılmamalıdır (IDOR ve kimliksiz uç noktalar içerir).
