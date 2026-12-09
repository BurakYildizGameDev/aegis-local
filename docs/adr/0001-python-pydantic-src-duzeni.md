# 0001 — Python 3.12+, Pydantic v2 sözleşme modelleri, `src/` düzeni

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-09 |
| **Faz** | A-Faz 0 |
| **İlgili** | TDD-2 §3.3, §4.1, §5 |

## Bağlam

Araç; adb, uiautomator2, androguard ve mitmproxy gibi Python ekosistemindeki olgun
kütüphanelerin üzerine kurulur. Sürücü arayüzü ileride süreç/makine sınırını aşacağı için
(ADR 0002) veri modellerinin doğrulanabilir ve JSON'a çevrilebilir olması gerekir.

Tasarımın v2.0 hali `requires-python >=3.11` diyordu. 9 Aralık 2026 itibarıyla yapılan
kontrolde mitmproxy'nin 11.1.0'dan (Ocak 2025) bu yana tüm sürümlerinin (hedeflenen
12.x dahil) `requires-python >=3.12` şart koştuğu görüldü: 3.11'de `network` ekstrası
kurulamaz.

## Karar

- **Python ≥ 3.12.** CI 3.12 ve 3.13'te (Ubuntu) ve 3.12'de (Windows) çalışır.
  `.python-version` = 3.12; `uv` gerekirse yorumlayıcıyı kendisi indirir.
- **Pydantic v2** tüm sözleşme modelleri için: `extra="forbid"`, `frozen=True`.
- **`src/` düzeni**, paket adı `aegis`, dağıtım adı `aegis-local`, derleme arka ucu hatchling.
- Bağımlılık yöneticisi **uv**; `uv.lock` depoya girer, CI `--locked` ile kurar.
- Bağımlılık grupları: `android`, `network`, `llm`, `dev` (TDD-2 §3.3).

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Python 3.11 + `network` ekstrası için ayrı yorumlayıcı | İki yorumlayıcı, iki kilit dosyası; mitmproxy ana koşunun parçası |
| mitmproxy 11.0.x'e sabitlemek (3.10+ destekler) | Güvenlik düzeltmeleri ve WireGuard/local mod iyileştirmeleri kaçar |
| dataclasses / attrs | Doğrulama ve JSON Schema üretimi elle yazılmak zorunda kalır |
| Poetry / pip-tools | uv daha hızlı; Python sürümünü de yönetiyor |

## Sonuçlar

- `match`, `StrEnum`, PEP 695 tip sözdizimi serbestçe kullanılabilir.
- Python 3.11 kullanan geliştiriciler `uv python install 3.12` ile ilerler.
- `aegis schema export` (A1) Pydantic modellerinden JSON Schema üretir.
