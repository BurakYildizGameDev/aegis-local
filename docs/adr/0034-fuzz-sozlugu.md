# 0034 — Fuzz sözlüğü ve adı tanınmayan gönder düğmesi

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-14 |
| **Faz** | A-Faz 16 (A16.1) |
| **İlgili** | TDD-1 §8.2, §8.3; ADR 0015, ADR 0025 |

## Bağlam

T04 (native `abort()`) yalnızca `boom` girdisiyle oluşur ve A9'dan beri hiçbir kabul koşusunda bulunmadı. Ölçüm (A15 son
turu, altı koşu): fuzzer her koşuda o forma ulaştı ve çoğunda 10–16 farklı girdi yazdı. İki ayrı eksik vardı:

1. **Değer bilinmiyordu.** Aynı durum gizli komutlar, promosyon kodları ve hata ayıklama parolaları için de geçerlidir.
2. **Yazılan girdi gönderilmiyordu.** Düğmenin adı "Çalıştır"; fuzzer yalnızca bildiği sözcükleri (Kaydet, Gönder, Ara…)
   taşıyan düğmeye basıyordu. Bu, sözlük eklendikten sonraki ilk kabul turunda görüldü: `boom` altı koşunun altısında da
   alana yazıldı, hiçbirinde gönderilmedi. Adı listede olmayan her formda bütün payload'lar boşa gidiyordu.

`boom`'u payload dosyasına yazmak yalnızca bu hedefi "geçirirdi". Değer uygulama paketinde düz metin olarak duruyor;
fuzz araçlarındaki otomatik sözlük (AFL, libFuzzer) bu bilgiyi kullanır.

## Karar

- Statik analiz `DynamicHints.input_constants` üretir (`static/android_rules/constants.py`):
  - **DEX** (`depth: full`): `String.equals` ve benzerlerine (`equalsIgnoreCase`, `contentEquals`, `TextUtils.equals`, Kotlin
    `==`) verilen sabitler. `static.ignore_packages` sınıfları alınmaz.
  - **Native** (her derinlikte): uygulamanın `.so` dosyalarındaki ELF `.rodata` metinleri. Karşılaştırılıp
    karşılaştırılmadıkları bilinmediği için tek sözcükler öne alınır. Bilinen kütüphaneler ve 300'den çok metni olanlar
    (oyun ve tarayıcı motorları) atlanır; JNI imzaları, sınıf yolları ve printf kalıpları elenir.
- **Sır kalıbına uyan değerler sözlüğe girmez**: denenen girdiler olay günlüğüne açık yazılır.
- Fuzzer alan başına en çok `fuzz.max_dictionary_per_field` (4) sabit dener. Her üçüncü vaka sözlüktendir; genel
  payload'ların seçimi ve sırası değişmez. Sayı yalnızca sayı ve telefon, `@` içeren değer ayrıca e-posta, adres ayrıca URL
  alanında denenir.
- **Gönder düğmesi:** adı tanınan düğme yoksa son alanın altındaki en yakın düğmeye basılır. İşaret kutuları ve tehlikeli
  düğmeler ("Hesabı sil") seçilmez; alanların üstündeki düğmeler (menü, geri) gönderim sayılmaz.
- ELF güvenilmeyen girdidir: bozuk dosya boş sonuç verir, analiz sürer.

AegisTarget'ta ölçülen: native 2 (`boom`, `boom: aborting`), DEX'te ondan az sabit; manifest derinliğinde toplam analiz
süresi 0,1 sn'nin altında.

## Ek (2026-12-24): fuzz süresi formlar arasında paylaşılır

Kabul koşusu (#68, tohum 92) T04'ü kaçırdı. Sözlük ve gönder düğmesi doğruydu; fuzz evresinin 100 saniyesi tek forma gitti.
Not kaydedilince ana ekrana dönülüyor, fuzzer vakası kalan en yakın formu seçiyor, o da yine not formu oluyordu. `boom`'u
bekleyen forma hiç sıra gelmedi.

Artık gidilecek form önce denenmiş vaka sayısına göre seçilir (`FORM_SLICE` = 8'lik dilimlerle), eşitlikte yakınlığa göre.
Kendi ekranında kalan form da her 8 vakada bir, daha az denenmiş ve ulaşılabilen bir form varsa sırayı ona verir. Yol
tutmazsa (`MAX_GOAL_FAILURES`) formun kendi vakaları sürer.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| `boom`'u payload listesine eklemek | Aracı değil ölçümü iyileştirir |
| Gönder sözcüklerine "Çalıştır"ı eklemek | Sıradaki bilinmeyen adda aynı hata yinelenir |
| Bütün DEX metinlerini denemek | Binlerce etiket ve log metni; bütçe gerçek adaylara kalmaz |
| Kapsam güdümlü fuzz ya da sembolik yürütme | Uygulamayı yeniden derlemeyi ya da root'u gerektirir |

## Sonuçlar

- Şifrelenmiş, parçalı ya da çalışma anında üretilen değerler bulunmaz. Değerin hangi alana yazılacağı bilinmediği için
  sabitler bütün formlarda denenir; alan başına sınır bu yüzden küçüktür.
- Alanın altındaki düğme gönderim değil gezinme olabilir; o zaman vaka başka ekranda biter ve fuzzer forma geri döner.
- Gömülü bir hesapla giriş yapılabilir. Araç bunu ayrıca bulgu olarak yazmaz.
- Şema: `input_constants` ipucu ve `fuzz.max_dictionary_per_field` eklendi; `SCHEMA_VERSION` değişmez.
