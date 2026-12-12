# 0025 — APK statik analizi: sonuç sözleşmesi, ara gösterim ve zaman sınırı

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-12 |
| **Faz** | A-Faz 11 |
| **İlgili** | TDD-1 §13; TDD-2 §8; ADR 0003, ADR 0006, ADR 0015 |

## Bağlam

A11'de APK statik analizi, STATIC fazı ve `aegis static` geliyor. Sözleşmeye dokunan sorular:

1. Statik sonucu (bulgular + `DynamicHints`) motor tüketiyor; ama `engine → static` bağımlılığı yasak (K9).
2. Kod kuralları için androguard `AnalyzeAPK` (xref grafiği) AegisTarget'ta 39 sn sürüyor, büyük
   uygulamalarda dakikalar ve GB'larca bellek. Kuralların birim testleri de gerçek DEX gerektiriyor.
3. `static.timeout_s` nasıl uygulanacak? Python iş parçacıkları durdurulamıyor.
4. Statik bulgunun "konumu" nereye yazılacak? `Finding`'de konum alanı yok; SARIF konum istiyor.
5. Yalnızca statik koşu (`aegis static`) rapor/diff/SARIF altyapısını nasıl kullanacak?

## Karar

- **Sonuç modelleri core'da:** `StaticResult`, `StaticFinding`, `StaticLocation` (`core/hints.py`,
  `DynamicHints`'in yanında; ADR 0015 ile aynı gerekçe). `static/base.py` yeniden dışa aktarır.
  Orkestratöre analizör değil, sonucu üreten bir çağrılabilir (`static: StaticRunner`) verilir;
  kompozisyon CLI'dadır.
- **Kurallar ayrıştırılmış ağaçta:** manifest/NSC kuralları `xml.etree` arayüzüyle çalışır (androguard'ın
  lxml ağacı aynı arayüzü sunar); testler sentetik XML metinleriyle yazılır. Exported mantığı TDD-2 §8.2
  sözde koduyla birebir, tablo testli. Bu APK'nın tanımlamadığı izinler (sistem `BIND_*`, başka uygulama)
  koruyucu sayılır; `normal` düzeyli kendi izni korumaz (`STATIC-AND-010`).
- **Kod kuralları ara gösterimde (`MethodIR`):** sınıf, metot, Dalvik komutları metin olarak. DEX xref
  grafiği kurulmadan tek geçişte okunur (AegisTarget'ta 39 → ~10 sn). Sabit argüman, aynı metotta argüman
  yazmacına son yazan komuttan bulunur (dallanma izlenmez → bu kurallar LIKELY/POSSIBLE).
  `static.ignore_packages` sınıfları IR'ye alınmaz.
- **Zaman sınırı ayrı süreçte:** `full` derinlikte DEX okuması `multiprocessing` (spawn) sürecinde,
  DEX dosyası başına sonuç gönderilerek yapılır. Sınır dolunca süreç sonlandırılır; biten DEX'lerin
  bulguları korunur, `complete=False` + sınırlama ("3/8 DEX dosyası incelendi"). Manifest kısmı her zaman
  tamdır.
- **Konum = kanıt:** her yeni statik bulguya `static_location` türünde bir kanıt (JSON: dosya, öğe, kısa
  alıntı) bağlanır. HTML "Konum (APK)" olarak gösterir; SARIF `physicalLocation` (APK içi yol) +
  `logicalLocation` (öğe/metot) olarak yazar. Parmak izi anahtarı varsayılan olarak `dosya|öğe`; kod
  kurallarında DEX adı dışarıda (yalnızca metot), sırlarda değerin sha256'sı (aynı sır birden çok yerde =
  tek bulgu).
- **Olaylar:** her aday bir `static_finding` olayı (aday + konum), ardından bulgu yöneticisinin `finding`'i
  (statik bulguda `repro: null`). Özet `technical/static_summary`; rapor bunu `report.static`'e koyar,
  sınırlamaları "Statik analiz: …" önekiyle rapor sınırlamalarına ekler. Olaylara süre yazılmaz (ADR 0003).
  Analizör hata verirse `technical/static_failed` yazılır ve dinamik koşu sürer.
- **Yalnızca statik koşu** (`run_static_only`): aynı olay sözleşmesi, `mode: static`, faz akışı
  PREFLIGHT → STATIC → TEARDOWN → REPORT; uygulama bilgisi STATIC geçişinde. Böylece rapor, HTML, SARIF ve
  `aegis diff` değişmeden çalışır.
- **Sır tarayıcı:** desenler `payloads/secret_patterns.yaml`; kural kimliği `STATIC-SECRET-<id>`, şiddet
  `severity_rules.yaml`'da (Google API anahtarı low, Firebase URL info, JWT/genel medium, diğerleri high).
  Yanlış pozitif azaltma: desen başına entropi eşiği, placeholder listesi, test dizinleri, aynı değer
  20+ yerde. Değerin tamamı hiçbir yere yazılmaz (`mask`).
- **Güvenli ZIP:** açmadan önce merkezi dizin denetlenir: ≤ 20.000 üye, açılmış toplam ≤ 2 GB, yol geçişi
  yok. Üyeler diske yazılmaz.
- **Yapılandırma:** `static.enabled` (varsayılan açık; `aegis run --no-static`).

## Sonuçlar

- AegisTarget: T13 (`STATIC-AND-002`), T14 (`STATIC-AND-004-SENSITIVE`), T15 (`STATIC-SECRET-AWS`) ve
  exported provider (`STATIC-AND-007`) bulunuyor. Yanlış pozitif: 1 (androidx `PreviewActivity`, yalnızca
  debug derlemelerde bulunan Compose araç Activity'si).
- Element 1.6.62 (F-Droid, 70 MB, 8 DEX): manifest 2,1 sn; `full` 85 sn (sınır 300 sn); `--timeout 30`
  → 30,6 sn, 3/8 DEX, kısmi sonuç + sınırlama.
- Element'te iki yanlış pozitif sınıfı düzeltildi:
  - `RSA/ECB/…` artık ECB sayılmıyor;
  - FileProvider alt sınıflarının zorunlu `grantUriPermissions` ayarı STATIC-AND-008 üretmiyor; yolları
    STATIC-AND-009 denetliyor.
- Dallanmasız sabit izleme yanlış negatif verebilir (ör. `setJavaScriptEnabled(flag)`); kütüphane
  paketleri listede yoksa kütüphane kodu bulgu üretir (POSSIBLE güvenli kurallar).
- Şema: `config.static.enabled`. Olay türleri değişmedi (`static_finding` A1'den beri kayıtlı); `report.static`
  A1'den beri vardı, artık doluyor.
