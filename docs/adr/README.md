# Mimari Karar Kayıtları (ADR)

Her ADR `NNNN-baslik.md` biçimindedir ve [0000-sablon.md](0000-sablon.md)'yi izler.
Çekirdek sözleşmeleri (TDD-2 §5) değiştiren her PR bir ADR içermelidir.

| No | Karar | Durum | Faz |
|---|---|---|---|
| [0001](0001-python-pydantic-src-duzeni.md) | Python 3.12+, Pydantic v2 sözleşme modelleri, `src/` düzeni | Kabul edildi | A0 |
| [0002](0002-serilestirilebilir-surucu-arayuzu.md) | Sürücü arayüzü serileştirilebilir; RPC'ye hazır | Kabul edildi | A0 |
| [0003](0003-events-jsonl-tek-kaynak.md) | `events.jsonl` tek gerçek kaynağı; raporlar türetilir | Kabul edildi | A0 |
| [0004](0004-tek-thread-ana-dongu.md) | Ana döngü tek thread; arka plan yalnızca kuyruğa yazar | Kabul edildi | A0 |
| [0005](0005-yetenek-bayraklari.md) | Yetenek bayrakları; platform dalı yasak | Kabul edildi | A0 |
| 0006 | Oracle şiddet belirlemez; şiddet tablosu yapılandırmada | Planlandı | A1 |
| 0007 | mitmproxy ayrı süreçte; kaos eklenti içinde | Planlandı | A13 |
| 0008 | IDOR yalnızca gerçek backend + kapsam dosyası | Planlandı | A15 |
| 0009 | Ekran soyutlama seviyeleri ve uyarlamalı inceltme | Planlandı | A6 |
| 0010 | Canary tabanlı gizlilik oracle'ları | Planlandı | A7 |
| 0011 | Windows izolasyonu için ajan mimarisi | Kapsam dışı (tam proje Faz 15) | — |
| 0012 | LLM yalnızca loopback, karar yetkisi yok | Kapsam dışı (tam proje Faz 18) | — |
| 0013 | Parmak izi normalizasyonu ve `FINGERPRINT_VERSION` | Planlandı | A1 |
| [0014](0014-android-ca-stratejisi.md) | Android CA stratejisi: debug-overrides birincil | Kabul edildi | A0 |
| 0015 | Paylaşılan sözleşme modelleri core'da | Planlandı | A1 |
| 0016 | Olay türü kaydı (`EVENT_KINDS`) + `technical` olay türü | Planlandı | A1 |
| 0017 | Canary eşlemesi için `BaseDriver.watch_strings` | Planlandı | A1 |
