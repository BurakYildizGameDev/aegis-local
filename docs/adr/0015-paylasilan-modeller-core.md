# 0015 — Paylaşılan sözleşme modelleri core'da

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-09 |
| **Faz** | A-Faz 1 |
| **İlgili** | TDD-2 §5 "Dizin ve Modül Sınırları", §8.3; `.importlinter`; altın kural K9 |

## Bağlam

Özgün tasarımda `FindingCandidate` `oracles/base.py`'de, `RunEvent` oracle arayüzünün yanında,
`DynamicHints` statik analizörde tanımlıydı. Ama `FindingCandidate`'i statik analizör de üretir
(`static → oracles` yasak), `RunEvent`'i olay yazıcı ve rapor üretici kullanır, `DynamicHints`'i
statik üretir ve motor tüketir (`engine → static` yasak). Katman kuralları korunursa bu tipler
tanımlandıkları yerde kullanılamaz.

## Karar

İki veya daha fazla katmanın paylaştığı sözleşme tipleri `core`'dadır:

| Tip | Yer |
|---|---|
| `FindingCandidate` | `core/findings.py` |
| `RunEvent`, `EVENT_KINDS` | `core/events.py` |
| `DynamicHints`, `ComponentHint`, `IntentFilterHint` | `core/hints.py` |
| `CanaryInfo`, `CanaryHit` | `core/canary.py` (protokol `CanaryLookup` → `oracles/base.py`) |
| `Report` ve alt modelleri | `core/report.py` |

Kural: yeni bir tip birden çok katmanda gerekiyorsa `core`'a konur; `core` hiçbir aegis
katmanını ve dış kütüphaneyi (pydantic, yaml dışında) içe aktaramaz (import-linter denetler).

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| `aegis.contracts` ayrı paketi | `core` zaten bu rolde; iki "temel" paket sınırı bulanıklaştırır |
| Katman kurallarını gevşetmek (`static → oracles`) | Statik analiz oracle çalışma zamanına bağlanır; döngüsel bağımlılık riski |
| Yapısal tipler (Protocol) her katmanda | Pydantic doğrulaması ve JSON şeması kaybolur |

## Sonuçlar

- `docs/schemas/` şemaları yalnızca `core`'dan üretilir.
- `core` büyür; modüller konu başına ayrılarak (models, findings, events, hints, canary, report) okunur tutulur.
