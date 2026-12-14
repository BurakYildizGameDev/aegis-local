# 0034 — Fuzz sözlüğü: uygulamanın kendi kodundaki sabitler

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-14 |
| **Faz** | A-Faz 16 (A16.1) |
| **İlgili** | TDD-1 §8.2, §8.3; ADR 0015, ADR 0025 |

## Bağlam

T04 (native `abort()`) yalnızca `boom` girdisiyle oluşur ve A9'dan beri hiçbir kabul koşusunda bulunmadı. Ölçüm (A15 son
turu, altı koşu): fuzzer her koşuda o forma ulaştı ve 300 saniyede 10–16 farklı girdi denedi. Sorun ulaşmak değil,
doğru değeri bilmekti. Aynı durum gizli komutlar, promosyon kodları ve hata ayıklama parolaları için de geçerlidir.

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
- ELF güvenilmeyen girdidir: bozuk dosya boş sonuç verir, analiz sürer.

AegisTarget'ta ölçülen: native 2 (`boom`, `boom: aborting`), DEX'te ondan az sabit; manifest derinliğinde toplam analiz
süresi 0,1 sn'nin altında.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| `boom`'u payload listesine eklemek | Aracı değil ölçümü iyileştirir |
| Bütün DEX metinlerini denemek | Binlerce etiket ve log metni; bütçe gerçek adaylara kalmaz |
| Kapsam güdümlü fuzz ya da sembolik yürütme | Uygulamayı yeniden derlemeyi ya da root'u gerektirir |

## Sonuçlar

- Şifrelenmiş, parçalı ya da çalışma anında üretilen değerler bulunmaz. Değerin hangi alana yazılacağı bilinmediği için
  sabitler bütün formlarda denenir; alan başına sınır bu yüzden küçüktür.
- Gömülü bir hesapla giriş yapılabilir. Araç bunu ayrıca bulgu olarak yazmaz.
- Şema: `input_constants` ipucu ve `fuzz.max_dictionary_per_field` eklendi; `SCHEMA_VERSION` değişmez.
