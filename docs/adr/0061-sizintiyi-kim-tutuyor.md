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
4. Uygulama tutuyorsa en az 12 sn sonra yeniden bakılır; aynı tutan sürüyorsa bulgu CONFIRMED olur ve yol yazılır. Tek
   dökümde kaldıysa POSSIBLE'dır: 5 sn'lik bir zamanlayıcı da ekranı tutar (ölçüldü: No Thanks). Tutan yoksa ya da yalnız Android ise bulgu üretilmez. Döküm
   alınamadıysa bulgu POSSIBLE kalır ve bunu söyler.
5. Döküm uygulamanın bütün belleğidir. Bilgisayarın diskine yazılmaz, cihazdaki kopyası hemen silinir; olay kaydına yalnız
   sınıf ve alan adları girer.
6. Koşu başına en çok 6 döküm alınır. Aynı süreçte yeniden sormak için fazlalığın en az 2 artması gerekir.
   `platform.android.telemetry.activity_holders: false` kapatır.

7. `PERF-MEM-001`, artış pencerenin her üçte birinde sürüyorsa bildirilir; bir kez sıçrayıp duran bellek sızıntı değildir
   (ölçüldü: Word Tracer, Kakuro).
8. İkinci bakış aynı süreçte yapılır: her açılışta yeniden kurulan sayaç kalıcı sayılmaz. Dökümü alınamayan süreçte, aynı
   koşunun önceki dökümlerinde ekranları yalnız Android tutuyorsa uyarı verilmez.
9. Tutulan ekranların hepsi aynı süreçte sonradan bırakıldıysa, o ekran kısa süreçlerin son örneğine dayanarak bildirilmez
   (ölçüldü: Letterbox).
10. Bulguda ekranın adı dökümden alınır; döküm yoksa sayının en çok arttığı ekran yazılır.
11. `PERF-MEM-001` için pencerenin her üçte biri hem eşikten hem genel eğimin dörtte birinden hızlı artmalıdır (ölçüldü:
    AuraOrbit, artıp durmuş). Eşik koşulu kaldırılınca 146 kayıtta gerçek uygulama uyarısı 3'ten 9'a çıktı; 10 dakikalık
    koşular fazladan altısının sızıntı olduğunu göstermeye yetmiyor. Döküm ekranları yalnız Android'in tuttuğunu
    gösterdiyse ve artış ekran başına 4 MB'ı aşmıyorsa bulgu üretilmez (ölçüldü: Moonlight 1,0 MB, SilentSuite 2,8 MB).
    Daha büyük artış yine bildirilir.
12. Araç "süreç ölümü" denemesinde süreci öldürmeden önce, sızıntı belirtisi varsa son bir kez döküm alır. Kör turda
    jmdict, Pocket Sense ve Blood Pressure Monitor'ün sızıntıları süreç 1-7 sn sonra öldürüldüğü için kanıtsız kalmıştı.
    Arka plandaki ölçümlerde sayı saklanır ama döküm alınmaz: Android oradaki süreci dondurabilir.
13. `PERF-MEM-001`, geri yığınındaki açık ekranların artışıyla açıklanıyorsa (ekran başına en çok 4 MB) bildirilmez
    (ölçüldü: kör tur, 9 dakikada 80'den çok açık ekran).

## Ölçüm

İkinci kör turda (koşu 51688933918) dökümler alındı ama motor onları kurala iletmiyordu; uyarılar "doğrulanmadı" diye çıktı.
Dökümlere göre uyarı verilen uygulamaların çoğunda ekranı Android tutuyordu. Bağlantı motorun içinden geçen bir testle korunur.

Üçüncü kör turda (16 yeni oyun, koşu 51694157549) 12 uyarının 2'si yanlıştı (ilk turda 8/16, ikincide en az 7/15). Dökümle
kesinleşen iki sızıntı uyarısı da kaynak kodda doğrulandı. Yanlış olan ikisi 7. ve 9. kararla giderildi.

Sürümden önceki kör turda (49 uygulama, 98 koşu, koşu 51706888674) bilgi düzeyi dışındaki 46 uyarının 7'si kesin yanlıştı,
6'sı doğrulanamadı (beşi dökümü alınamayan ya da tek kez alınan sızıntı, biri yavaş açılışta ANR). Yanlışların üçü bellek
artışıydı (11. karar), ikisi Android'in kapattığı süreç, ikisi hata metni sanılan yazı. 239 koşuluk arşiv yeni kurallarla
yeniden oynatıldığında bellek ve hata metni uyarılarından yalnız bu yanlışlar kayboldu.

## Sonuçlar

- Döküm sırasında uygulama birkaç saniye durur.
- Kodu küçültülmüş uygulamada sınıf adları da kısadır (`d.a.f`); yol yine de geliştiricinin eşleme dosyasıyla çözülebilir.
- Android'in tuttuğu ekranın yanında uygulamanın da kısa süreli tuttuğu bir ekran varsa bulgu üretilebilir.
