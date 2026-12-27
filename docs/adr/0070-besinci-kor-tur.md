# 0070 — Uygulamadan çıkaran düğme bırakılır, çökme ekranı ve duran bellek bildirilmez

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-28 |
| **Faz** | 25c |
| **İlgili** | ADR 0039, 0061 (`PERF-MEM-001`), ADR 0064 (`UX-ERRDLG-001`, BACK) |

## Bağlam

Beşinci kör turda (koşu 52169180771, uçak modunda 46 yeni uygulama) koşu sırasında bulunan 31 uyarının 27'si gerçek, 3'ü
yanlış, 1'i kanıtlanamadı. Yanlışlar:

- **LibreFit, `UX-ERRDLG-001` (2):** uygulama çökünce kendi hata ekranını açıyor; ekranda "yeniden başlat" ve "bildir" var.
  Çökme zaten ayrı bir bulguydu.
- **GrooveForge, `PERF-MEM-001` (1):** bellek 114'ten 191 MB'a çıkıp son iki dakikada durdu; yeniden açılan süreç de 45 saniyede
  191 MB'a ulaştı.

Ayrıca keşif bazı uygulamalarda aynı aksiyonla tekrar tekrar uygulama dışına çıktı: volumex'te "View Source" 94 kez
tarayıcıyı açtı, share-to-inputstick'te ekranı döndürmek 113 kez Bluetooth izin penceresini getirdi. Önceki turlarla birlikte 378
kayıtta ikinci çıkıştan sonra 1232 çıkış daha var.

## Karar

1. Bir aksiyon aynı ekranda en az 2 kez ve denemelerinin yarısından çoğunda uygulamadan çıkardıysa, başka aday varken
   seçilmez. Tek aday oysa yine kullanılır. Kural ağaçlı keşifte, ızgarada ve ekran sınırındaki çıkışta geçerlidir.
2. Pencere bir çökmenin hemen ardından ilk kez görüldüyse ve hata metni taşıyorsa uygulamanın çökme ekranıdır;
   `UX-ERRDLG-001` üretmez. Çökmeden önce hiç ekran görülmediyse kural işlemez: sıradaki ekran olağan ekran olabilir.
3. `PERF-MEM-001` kararı süreç bitince verilir. Artış sürecin son 120 saniyesinde durduysa ya da sonraki bir süreç ilk 120
   saniyesinde aynı düzeye çıktıysa bulgu üretilmez.

## Ölçüm

Eski ve yeni kurallar 378 kayıtta yeniden çalıştırıldı:

| Kural | Önce | Sonra | Kalkan |
|---|---|---|---|
| `UX-ERRDLG-001` | 9 | 7 | LibreFit (2) |
| `PERF-MEM-001` | 17 | 15 | GrooveForge, Sehat |

Sehat'te artış son iki dakikada durmuştu; kaynağına bakılmadı. Belleği 55'ten 2196 MB'a çıkan Track & Graph ve sızıntısı
dökümle gösterilen Tangram bildirilmeyi sürdürür.

Düzeltmelerle dokuz uygulama emülatörde yeniden koşuldu (52175611800, uygulama başına bir koşu). LibreFit ve GrooveForge'un yanlış
uyarıları çıkmadı; LibreFit'in çökmeleri yine bildirildi. İkinci çıkıştan sonraki çıkışlar ve uygulama dışında geçen süre:

| Uygulama | Çıkış | Dışarıda (sn) | Görülen ekran |
|---|---|---|---|
| ocr-tesseract | 113 → 5 | 239 → 109 | 2 → 9 |
| volumex | 91 → 0 | 129 → 31 | 2 → 2 |
| passchain | 118 → 0 | 186 → 104 | 1 → 1 |
| pulsar | 95 → 0 | 187 → 71 | 1 → 1 |
| mj-gallery | 88 → 0 | 165 → 76 | 5 → 5 |
| quoteunquote | 81 → 0 | 179 → 72 | 3 → 4 |
| share-to-inputstick | 112 → 115 | 299 → 295 | 3 → 3 |

share-to-inputstick'te Bluetooth penceresi reddedilince kalan ekranın tek adayı döndürmektir, bu yüzden değişmedi.

## Sonuçlar

- `PERF-MEM-001` artık koşu sonunda raporlanır; koşu sürerken görünmez.
- Son iki dakikasında sızıntılı ekrana hiç girilmeyen süreçteki gerçek bir sızıntı kaçabilir.
- Tek adayı uygulamadan çıkaran ekranda döngü sürer.
