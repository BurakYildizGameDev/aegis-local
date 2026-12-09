# 0005 — Yetenek bayrakları; platform dalı yasak

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-09 |
| **Faz** | A-Faz 0 |
| **İlgili** | TDD-2 §5 "Sözleşme Kuralları" 2, `Capability`; altın kural K1 |

## Bağlam

İlk sürüm yalnızca Android'i destekler, ama Windows ve iOS sürücüleri motor değişmeden
eklenebilmelidir. Motor kodunda `if platform == "android"` dalları birikirse her yeni
platform motoru yeniden yazmayı gerektirir.

## Karar

- `engine/`, `oracles/` ve `reporting/` platform adını bilmez. Davranış farkları
  sürücünün `capabilities()` ile bildirdiği `Capability` bayraklarıyla yönetilir
  (ör. `RAPID_TAP` yoksa motor TAP döngüsüne düşer ve rapora sınırlama yazar).
- Platforma özgü ayrıntılar `DeviceEvent.metadata`, `UIElement.attributes` gibi açık
  sözlüklerde taşınır.
- `Platform` ve `Capability` enum'ları Windows/iOS değerlerini bugünden içerir; Android
  sürücüsü onları beyan etmez.
- Denetim: `tests/unit/test_red_lines.py` (K1: `adb|logcat|uiautomator|androguard`
  bu klasörlerde geçemez) ve `.importlinter` (`engine` yalnızca `drivers.base`'i görebilir).

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Platform başına motor alt sınıfı | Kod tekrarı; davranış farkları zamanla ayrışır |
| Platform dalları + sonradan temizlik | Temizlik hiç yapılmaz; tam proje Faz 15 bunun bedelini öder |

## Sonuçlar

- Rapor şablonu Android'e özgü bölümleri platform adına göre değil, **verinin varlığına**
  göre gösterir (ör. `coverage.declared_screens` boşsa bölüm gizlenir).
- Yeni bir platform yeteneği önce Fake sürücüde bir senaryoyla test edilir (K10).
