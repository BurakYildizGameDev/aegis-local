# 0071 — Yazınca açılan düğme, örnek dosyalar, özel izinler

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-28 |
| **Faz** | 26b |
| **İlgili** | ADR 0034 (gönder düğmesi tahmini), ADR 0054 (dosya seçici) |

## Bağlam

Altıncı kör turda yedi uygulamada beşten az ekran görüldü. Dördü ya az ekranlı ya da emülatörde olmayan donanımı
istiyor. Üçünde neden araçtaydı; 425 kayıtta sayıldı:

- **Study Tracker.** "Oluştur" düğmesi metin yazılınca açılıyor. Düğme yazmadan önceki ekrandan seçildiği için her vakada
  "İptal"e basıldı. Kayıtlardaki 6186 gönderimin en az 509'u adı "iptal", "kapat" gibi olan bir düğmeye gitmiş.
- **Pitcher.** Şarkı seçilmesi gerekiyor, cihazda dosya yok. Seçici 1226 kez iptal edilmiş, 62 kez dosya seçilmiş.
- **YtAlarm.** Kesin alarm, tam ekran bildirim ve üstte gösterme izinleri verilmeden ilk ekrandan ilerlenmiyor.

## Karar

1. **Gönder düğmesi metin yazıldıktan sonraki ekrandan seçilir.** Sıra: adı gönderime benzeyen; yazmadan önce kapalı olup
   yazınca açılan; konumdan tahmin edilen. "İptal", "Kapat", "Temizle" gibi düğmeler tahminle seçilmez; başka düğme
   yoksa form gönderilmez. Compose düğmesinin yazısı içindeki tek metin öğesinden okunur. Klavyenin örttüğü düğme
   yazmadan önceki ekrandan alınır.
2. **Emülatöre dört örnek dosya konur** (ses, resim, PDF, metin; `Download/aegis-ornek.*`). Koşu bitince guard siler.
   Fiziksel cihaza konmaz. Seçici, uygulamanın kabul ettiği dosyaları sırayla seçer; soluk duranlara dokunmaz.
3. **Üç özel izin baştan verilir:** `SCHEDULE_EXACT_ALARM`, `USE_FULL_SCREEN_INTENT`, `SYSTEM_ALERT_WINDOW`. Yalnız
   manifestinde isteyen uygulamaya ve `grant_runtime_permissions` açıkken. Veri silme ve yeniden kurmadan sonra yinelenir.

## Sonuçlar

- İznin reddedildiği yol bu izinlerde denenmez; `grant_runtime_permissions: false` eski davranışı verir.
- Diğer özel izinler (kullanım verisi, bildirim erişimi, pil) verilmez: uygulamaya başka uygulamaların verisini açar ya
  da ölçümü etkiler.
