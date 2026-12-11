# 0010 — Canary tabanlı gizlilik oracle'ları, fuzzer ve depolama taraması

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-10 |
| **Faz** | A-Faz 7 |
| **İlgili** | TDD-1 §8 (fuzzing, payload, canary), §10 (PRIV-LOG/PRIV-STORE/INP-LEN); TDD-2 §6.7, §6.11; ADR 0002, ADR 0003, ADR 0005, ADR 0017, ADR 0020 |

## Bağlam

A7 girdi fuzzing'ini ve gizlilik oracle'larını getirir: alana girilen bir değerin sistem loguna ya da
uygulama depolamasına düz metin olarak düşüp düşmediği. Bunun güvenilir tek yolu, dünyada başka
hiçbir yerde olmayan işaretli değerler (canary) girip onları aramaktır. Sözleşmeye dokunan sorular:

1. Canary'nin "koşuya özgü" kısmı nereden gelir? TDD-1 §8.4 `CanaryFactory(run_id)` der, ama A2
   sözleşmesi aynı tohumla `events.jsonl`'ın bayt bayt aynı olmasını ister ve koşu kimliği olaylara
   yazılmaz. Canary'ler aksiyon payload'larında olaylara girer.
2. Çok sayıda değeri log satırlarında ve dosyalarda verimli aramak için ek bağımlılık
   (`pyahocorasick`) mı, kendi uygulamamız mı?
3. Depolama taraması sürücüde yapılır (`run-as`), ama ne zaman yapılacağını motor bilir. Arayüz
   nasıl olmalı ve sonuç hangi olayla kaydedilmeli?
4. AegisTarget'ta giriş zorunlu ve yalnızca demo hesabı kabul ediliyor. Fuzzer'ın parola canary'si
   girişi hiç geçemez; setup flow ise gerçek parolayı girer. T07 (parola loga) ve T08 (parola düz
   prefs'e) setup flow'la mı bulunmalı?
5. Cihaz ölçümü (API 34): uiautomator2'nin kendi süreci her `set_text`'te
   `D UiObject2: Setting text to '<değer>'` yazar. Hedef dışı süreç eşleşmesini PRIV-LOG-003 sayan
   bir oracle, aracın her girdisini sızıntı sanar.

## Karar

- **Canary biçimi:** `AGC-<ad alanı 6 hex>-<sıra ≥4 hane>-<crc 2 base36>`. Parola alanları için
  `Agc!…`: büyük/küçük harf, rakam ve sembol içerdiğinden parola kurallarını geçer. Biçim
  `core/canary.CANARY_RE`'de; CRC kesilmiş/bozuk değeri eler.
- **Ad alanı tohumdan türetilir:** `sha256("aegis-canary:<master_seed>")[:6]`. Aynı tohum → aynı canary
  dizisi → aynı `events.jsonl` (A2 sözleşmesi korunur) ve replay aynı değerleri üretir. Önceki bir
  koşudan cihazda kalmış veriyle karışma riski koşu başında temizlenen loglar ve setup'taki veri
  sıfırlamasıyla sınırlanır; farklı tohumların ad alanları farklıdır.
- **Aho-Corasick saf Python** (`core/textsearch.py`, ek bağımlılık yok). Hem sürücüler (log satırları,
  depolama dosyaları) hem motor (kayıt defteri) kullandığı için `core`'dadır. Logcat `main` okuyucusu
  kuyruğa almadan önce de aynı otomatonla süzer.
- **`CanaryRegistry`** (`engine/canary.py`) `oracles.base.CanaryLookup`'ı karşılar: her canary'nin türü,
  kaynağı (`fuzzer | explorer | valid_value | setup_flow`), alanı ve onu giren aksiyon. Tam liste
  her değişiklikte `watch_strings` ile sürücüye bildirilir (ADR 0017), girdi aksiyonundan ÖNCE.
- **Setup flow sırları da izlenir** (`privacy.watch_setup_secrets`, varsayılan açık): `secret: true`
  değerler (en az `min_secret_length` = 6 karakter) parola türünde kaydedilir. Kayıtta değerin kendisi
  yerine maske belirteci (`***REDACTED:…***`) tutulur; bulgu metnine sır sızmaz. Böylece test
  hesabının parolasının loga/diske düşmesi de bulgu olur (T07/T08 setup flow ile her tohumda bulunur);
  fuzzer giriş ekranına ulaşırsa aynı hatalar parola canary'siyle de bulunur.
- **Sırlar her yerde maskelenir:** `${env:}` ile çözülen değerler + flow'da `secret: true` değerler.
  Aksiyon payload'ı/`text_after`, cihaz olaylarının tamamı (ör. sırrı içeren log satırı) ve depolama
  tarama sonucu olaya yazılmadan önce maskelenir; kayıt defteri belirteci de tanır.
- **Depolama taraması:** `BaseDriver.scan_storage(values) -> StorageScan` (varsayılan:
  `supported=False`), yalnızca `APP_STORAGE_READ` yeteneği varsa çağrılır. Android'de debuggable APK +
  `platform.android.storage.scan` (`auto`) ile açılır. Sürücü dosya içeriğini motora taşımaz;
  eşleşmeleri (dosya, depo türü, prefs anahtarı / `tablo.sütun`, değeri `«…»` ile maskelenmiş alıntı)
  döndürür. SQLite dosyaları `-wal`/`-journal` eşleriyle host'ta geçici dizine kopyalanıp tüm TEXT/BLOB
  sütunlarında taranır; açılamazsa (SQLCipher) ham bayt araması yapılır. Boyut sınırları
  `max_file_kb` (1 MB) / `max_db_kb` (50 MB).
- **Zamanlama** (`privacy` bölümü, motor): her `storage_scan_interval_s` (120 sn), parola canary'si ya
  da sır girilen bir gönderimden `storage_scan_after_submit_s` (5 sn) sonra — ya da fuzz döngüsünde
  yeni bir dokunuş depodaki değerin üzerine yazmadan hemen önce, hangisi önce gelirse — ve koşu
  sonunda. Sonuç yeni `storage_scan` olayıdır (`data.trigger`, `data.scan` = `StorageScan`).
- **Oracle'lar:** `canary_leak` (`LOG_MATCH` → PRIV-LOG-001 parola, -002 diğer, -003 hedef dışı süreç),
  `storage_plaintext` (`storage_scan` → PRIV-STORE-001 parola, -002 diğer; aynı dosya+değer bir kez),
  `input_length` (≥ 10.000 karakter kesilmeden kabul → INP-LEN-001). Parmak izi: kural + kanal + canary
  türü (TDD-1 §6.6).
- **Aracın kendi logu sızıntı değildir:** UiAutomator etiketleri (`UiObject2`, `UiDevice`,
  `QueryController`, `InteractionController`, `UiAutomation`) hedef dışı eşleşmede yok sayılır.
- **Olay günlüğünde uzun metin kısaltılır:** 1000 karakteri aşan payload `params.payload_len` +
  `payload_truncated` ile, `text_after` ise `achieved.text_after_length` ile kısaltılarak yazılır; tam
  değer `payload_id` + tohumdan yeniden üretilir.
- **Fuzzer** (`engine/fuzzer.py`): fuzz fazında aksiyonları seçer; iş kalmazsa keşif stratejisine
  düşülür. Keşifte yeni form ekranında `inline_cases_per_screen` vaka hemen çalışır. Vaka:
  `INPUT_TEXT(alan, payload)` → diğer alanlara geçerli değer (`valid_values`; `{canary}`; parola alanı
  için parola canary'si) → gönderim adayı `TAP` (`params.submit`). Bitmemiş forma `path_to` ile dönülür.
  `ui_injectable: false` payload UI'a hiç seçilmez.
- **Yol planına tehlikeli kenar girmez** (A6 düzeltmesi): `dangerous` işaretli aksiyon (çıkış, hesabı
  sil) `ScreenGraph` şablonu olmaz. Fake'te `unvisited_first` giriş ekranına "çıkış" üzerinden giden
  planı her setup flow'dan sonra yineliyordu (300 sn'de 230 çıkış).

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Ad alanı = `run_id` (TDD-1 §8.4) | Aynı tohumla olay günlüğü bayt bayt aynı olmaz (A2 sözleşmesi); replay canary'yi yeniden üretemez |
| `pyahocorasick` | Windows'ta derleme/teker bağımlılığı; değer sayısı yüzlerle sınırlı, saf Python yeterince hızlı |
| Depolama içeriğini motora taşıyıp orada aramak | Büyük dosyalar olaylara/RPC'ye taşınır (ADR 0002); sürücüde arayıp yalnızca eşleşmeyi döndürmek yeter |
| Taramayı yalnızca 5 sn sonra yapmak (TDD-2 §6.11) | Cihazda fuzz döngüsü bir sonraki denemede `pwd` anahtarının üzerine yazdı; flow'suz fake koşusunda PRIV-STORE-001 kaçtı |
| Setup flow sırlarını izlememek | AegisTarget'ta fuzzer girişi geçemez: T07/T08 yalnızca rastlantıyla (çıkış sonrası) bulunurdu |
| Hedef dışı süreç eşleşmesini hiç raporlamamak | TDD-2 §6.7 sistem süreci sızıntısını (IME vb.) bilgi olarak istiyor; yalnızca aracın kendi etiketleri elenir |

## Sonuçlar

- Şema değişiklikleri: `EVENT_KINDS`'e `storage_scan`; yapılandırmaya `privacy` bölümü,
  `fuzz.prompt_injection_file`, `fuzz.inline_cases_per_screen`, yeni `valid_values` anahtarları
  (`password`, `search`, `url`, `chat`); `platform.android.storage.scan_interval_s` kaldırıldı (motorun
  `privacy.storage_scan_interval_s`'ine taşındı), `max_file_kb`/`max_db_kb` eklendi. `CanaryInfo`'ya
  `origin` ve `payload_id`; yeni `StorageHit`/`StorageScan` modelleri. `SCHEMA_VERSION` ve
  `FINGERPRINT_VERSION` değişmez (yeni alanlar isteğe bağlı, eski olay dosyaları okunur).
- `BaseDriver`'a varsayılanlı yeni metot (`scan_storage`): mevcut sürücüler bozulmaz; fake sürücü
  modeldeki `stores_inputs` dosyalarında arar.
- Canary'ler tohuma bağlı olduğundan iki farklı koşu aynı tohumla aynı canary'leri üretir; cihaz
  verisi koşular arasında silinmezse eski bir koşunun değeri yeni koşuda "bulunabilir" (yine gerçek bir
  sızıntıdır, yalnızca aksiyon eşlemesi yanlış olabilir). Kabul koşuları her koşudan önce `pm clear`
  yapar.
- Prompt injection şablonları yüklü ama yalnızca `chat` tipli alanlarda seçilir; yanıt metninde canary
  arayan oracle ağ katmanıyla (A13+) gelir.
