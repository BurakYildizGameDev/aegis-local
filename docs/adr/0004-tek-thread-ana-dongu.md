# 0004 — Ana döngü tek thread; arka plan yalnızca kuyruğa yazar

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-09 |
| **Faz** | A-Faz 0 |
| **İlgili** | TDD-1 §4.2–4.3; TDD-2 §5 "Tohum (Seed) ve Saat"; altın kural K3 |

## Bağlam

Aynı tohumla iki koşunun aynı aksiyon kararlarını vermesi (determinizm) replay ve
minimizasyonun temelidir. Oracle'lar olayları farklı sırada görürse aynı girdi farklı
bulgu üretebilir. Öte yandan logcat okuma ve mitmproxy doğası gereği eşzamanlıdır.

## Karar

- Orkestratör tek thread'de "tick" döngüsü çalıştırır: drain → observe → check → decide →
  act → settle → sample → judge → record → budget.
- Arka plan thread'leri (logcat okuyucuları) ve süreçler (mitmproxy) yalnızca kuyruğa yazar;
  ana döngü her tick'te kuyrukları boşaltır, olaylara `seq` verir.
- Tüm rastgelelik `RunContext.rng(*etiketler)` alt üreteçlerinden, tüm zaman `Clock`
  arayüzünden gelir; motor kodunda `random.random()`, `time.time()`, `uuid4()` yasaktır
  (`tests/unit/test_red_lines.py` K3 kuralı denetler).

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| asyncio ana döngü | uiautomator2/adb çağrıları senkron; kazanç az, karmaşıklık fazla |
| Oracle başına thread | Olay sırası belirsizleşir; determinizm kaybolur |

## Sonuçlar

- `FakeClock` ile motor testleri gerçek bekleme olmadan saniyeler içinde biter.
- Aksiyon hızı tek thread ile sınırlıdır (~1–2 aksiyon/s); bu bilinçli bir takastır
  (gözlem derinliği > hız).
