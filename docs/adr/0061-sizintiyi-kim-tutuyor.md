# 0061 — Activity sızıntısı bellek dökümüyle doğrulanır

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-25 |
| **Faz** | 22d |
| **İlgili** | ADR 0023 (GC), ADR 0038 ve 0039 (`PERF-MEM-002`), ADR 0010 (gizlilik) |

## Bağlam

`PERF-MEM-002`, temizlikten sonra bellekte kalan kapatılmış Activity'leri sayar. Kör oyun turunda (koşu 51681437425) dört
uygulamada uyarı verdi. Aynı uygulamaların bellek dökümü LeakCanary'nin çözücüsüyle incelendi (koşu 51685091135):

| Uygulama | Tutan | Sonuç |
|---|---|---|
| Tangram | uygulamanın statik dinleyici listesi | gerçek |
| McSweepy | uygulamadaki statik yaşam döngüsü nesnesi | gerçek |
| Wortmühle | `android.app.UiModeManager` (Android 14'ün bilinen hatası) | yanlış |
| Calculate | hiçbir şey; tam temizlikte silindi | yanlış |

Sayı tek başına bu ayrımı yapamaz. Eşiği yükseltmek, yavaş biriken gerçek sızıntıları da gizlerdi.

## Karar

1. Yığında olmayan en az 2 Activity iki ölçüm üst üste görülürse ve uygulama öndeyse `am dumpheap -g` ile döküm alınır.
   `-g`, dökümden önce tam temizlik yaptırır.
2. Dökümü araç kendisi çözer (`drivers/android/heap.py`); Java ya da ek paket gerekmez. Kökten kapatılmış Activity'ye giden
   güçlü başvurular izlenir. Zayıf, yumuşak ve sonlandırma başvuruları sayılmaz.
3. Yolda Android ve Java sınıfları dışında bir nesne varsa sızıntı uygulamanındır (içindeki kütüphaneler dahil). Kapatılmış
   ekranın kendi görünümleri bunun dışındadır: sistemin tuttuğu bir görünüm uygulamayı suçlu yapmaz.
4. Uygulama tutuyorsa bulgu CONFIRMED olur ve tutan yol yazılır. Tutan yoksa ya da yalnız Android ise bulgu üretilmez. Döküm
   alınamadıysa bulgu POSSIBLE kalır ve bunu söyler.
5. Döküm uygulamanın bütün belleğidir. Bilgisayarın diskine yazılmaz, cihazdaki kopyası hemen silinir; olay kaydına yalnız
   sınıf ve alan adları girer.
6. Koşu başına en çok 4 döküm alınır. Aynı süreçte yeniden sormak için fazlalığın en az 2 artması gerekir.
   `platform.android.telemetry.activity_holders: false` kapatır.

## Sonuçlar

- Döküm sırasında uygulama birkaç saniye durur.
- Kodu küçültülmüş uygulamada sınıf adları da kısadır (`d.a.f`); yol yine de geliştiricinin eşleme dosyasıyla çözülebilir.
- Android'in tuttuğu ekranın yanında uygulamanın da kısa süreli tuttuğu bir ekran varsa bulgu üretilebilir.
