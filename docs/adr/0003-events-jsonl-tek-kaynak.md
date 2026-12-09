# 0003 — `events.jsonl` tek gerçek kaynağı; raporlar türetilir

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-09 |
| **Faz** | A-Faz 0 |
| **İlgili** | TDD-2 §5 "Olay Günlüğü Formatı", "Koşu Dizini Düzeni"; altın kural K4 |

## Bağlam

Rapor, replay, minimizasyon ve iki koşu arasındaki fark (`aegis diff`) aynı bilgiye
dayanır. Bilginin bir kısmı bellekte kalıp diske yazılmazsa bu araçlar birbirinden farklı
sonuç üretir; araç çökerse de bilgi kaybolur.

## Karar

- Koşu sırasında olan her şey sırayla `events.jsonl`'a yazılır (append-only, her satırda
  `flush`, her 50 satırda `fsync`). Satırlar `RunEvent` modelidir (`v`, `seq`, `ts`, `kind`, `data`).
- `findings.json`, `report.json`, `report.html`, SARIF ve JUnit **yalnızca** `events.jsonl`
  ve kanıt dizininden üretilir; `aegis report <run_dir>` bunları yeniden üretebilir.
- Büyük veriler satıra gömülmez; kanıt deposuna yazılıp `E######` kimliğiyle anılır.
- Okuyucu yarım son satırı yok sayar (araç çöktüyse).

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| SQLite olay deposu | Çökme sonrası okunabilirlik iyi ama satır bazlı diff/inceleme zor; ek bağımlılık |
| Raporu koşu sırasında bellekte biriktirmek | Çökmede kayıp; replay/diff tutarsız |

## Sonuçlar

- `ts` monotonik saatten (koşu başından saniye); duvar saati yalnızca `run_started`'da.
- Olay türleri bir kayıtla sınırlanır (A1, ADR 0016); bilinmeyen tür okunurken atlanır.
- Ek B: "rapora giren ama `events.jsonl`'da olmayan bilgi" kırmızı çizgidir.
