# Yapılanlar

AegisLocal'da bugüne kadar tamamlanan işler. Faz ayrıntıları Android sürümünü (A0–A17) anlatır. Plan: [Doküman 4 — Android yol haritası](tdd/4_AegisLocal_Yol_Haritasi_Android.md).
Her faz tek bir PR olarak `main`'e birleşiyor. Ayrıntılı değişiklik listesi için [CHANGELOG](../CHANGELOG.md).

Son güncelleme: 2 Ocak 2027. Son sürüm **v1.6.0** (26–40); W13, 19a–19b, 21, 22 ve A18–A26 v1.3.0 ile çıktı.

## Durum özeti

| Faz | Konu | PR | Durum |
|---|---|---|---|
| A0 | Ortam, depo iskeleti, ADR'ler | #1 | birleşti |
| A1 | Çekirdek sözleşmeler (modeller, olay günlüğü, yapılandırma, kapsam, maskeleme) | #2 | birleşti |
| A2 | Motor iskeleti ve sahte (fake) sürücü | #3 | birleşti |
| A3 | ADB katmanı, emülatör, cihaz ayarı guard'ı, APK kurulumu, `doctor` | #4 | birleşti |
| A4 | UI ağacı, girdi, sistem diyalogları, `AndroidDriver`, AegisTarget v1 | #5 | birleşti |
| A5 | Çökme/ANR olayları, bellek ve CPU, ilgili oracle'lar, AegisTarget v2 | #7 | birleşti |
| A6 | Keşif, ekran soyutlama, kurtarma, setup flow'lar, AegisTarget v3 | #9 | birleşti |
| A7 | Fuzzing, payload kütüphanesi, canary, depolama taraması, AegisTarget v4 | #10 | birleşti |
| A8 | Stres modu, süreç ölümü + son görevden geri yükleme, AegisTarget v5 | #11 | birleşti |
| A9 | Kanıt deposu, HTML rapor, `aegis report`, kullanıcı belgeleri → v0.1.0 | #12 | birleşti |
| A10 | Replay, minimizasyon (ddmin), `aegis diff` | #13 | birleşti |
| A11 | APK statik analizi, `aegis static`, SARIF, AegisTarget 0.0.5 → v0.2.0 | #14 | birleşti |
| A12.1 | Bileşen fazı altyapısı, dışa açık Activity fuzz'ı (T10) | #17 | birleşti |
| A12.2 | Deep link fuzz'ı (T11, `DL-REDIR-001`), bulgu birleştirme | #18 | birleşti |
| A12.3 | Servis, receiver ve provider fuzz'ı (`CMP-PROV-001`), bağlı bulgular, rapor özeti, tüm A12 kabulü | #19 | birleşti |
| A13.1 | Ağ yakalama çekirdeği (cihazsız), `aegis net record`, OpenAPI çıkarımı, test backend'i | #20 | birleşti |
| A13.2 | Cihazın proxy'ye bağlanması, `aegis run --enable-proxy`, `aegis cert export`, `NET-TLS-001` | #21 | birleşti |
| A13.3 | Ağ oracle'ları (`NET-CLEAR`, `NET-DUP`, `NET-5XX`, `NET-REFL`, `PRIV-3P`), UI–ağ korelasyonu, A13 ana kabulü | #22 | birleşti |
| A13.4 | Release build'in HTTPS'i (`system_store_root`), proxy ayarını yok sayan uygulamalar (`wireguard`) | #23 | birleşti |
| A14 | Ağ kaosu (`NET-CHAOS-001/002`), kayıttan çevrimdışı oynatma, AegisTarget T12 ve X13 | #24 | birleşti |
| A15 | Yetkilendirme testi (`AUTHZ-IDOR-001/002`, `AUTHZ-NOAUTH-001`), kapsam korumalı istemci, `aegis authz`, AegisTarget 0.0.10 (T17, T18) | #25 | birleşti |
| A16.1 | Fuzz sözlüğü (uygulamanın kodundaki sabitler) ve adı tanınmayan gönder düğmesi; T04 artık bulunuyor | #26 | birleşti |
| A16.2 | CI çıktıları: JUnit, gerekçeli bastırma, çıkış kodları | #27 | birleşti |
| A16.3 | Docker imajı, örnek GitHub Actions iş akışı | #28 | birleşti |
| A16.4 | Süre ve bellek ölçümü, uzun koşu, `doctor` ipuçları, üretilen ayar referansı | #29 | birleşti |
| A16.5 | v1.0 belgeleri, sürüm matrisi (T01–T18) → v1.0.0 | #30 | birleşti |
| A17 | Gerçek uygulama turu: F-Droid uygulamaları, yanlış pozitif düzeltmeleri (ADR 0038, 0039) → v1.0.1 | #33, #34, #36 | birleşti |
| W1–W3 | Sürücü RPC protokolü, platform bağımsızlığı, Windows test uygulamaları | #35, #37, #38 | birleşti |
| W4–W10 | Windows sürücüsü, çökme ve donma, gizlilik, statik analiz, saldırı yüzeyi, gerçek uygulama turu → v1.1.0 | #39, #40, #42–#47 | birleşti |
| W11 | MSI/MSIX kurulumu, Windows ajan paketi → v1.2.0 | #48, #50 | birleşti |
| W13 | Windows'ta ağ yakalama ve ağ kaosu | #51 | birleşti |
| 19a, 19b | iOS statik analizi ve simülatör sürücüsü | #52, #53, #55, #56, #58, #59 | birleşti |
| 21 | Kısa ve uzun koşularda kaçan hatalar: form sırası, çökme nedeni, sızıntı, keşfin takılması | #49, #57, #60, #61, #63, #65, #67–#69, #72, #73, #75, #78, #81, #82, #84, #85, #90 | birleşti |
| A18 | Parçalı paketler (`.apks`, `.xapk`, `.apkm`, `.aab`) | #62 | birleşti |
| A19 | Android 11, 12, 13, 15 ve 16'da deneme | #66 | birleşti |
| A20 | Yanıt vermeyen dokunuş koşuyu durdurmaz | #64 | birleşti |
| A21 | Kaydırma ve ekran görüntüsü hızı | #70 | birleşti |
| A22 | Sistemin dosya seçicisi | #71 | birleşti |
| A23 | Hızlı dokunma ve art arda geri cihazın içinde | #74 | birleşti |
| A24 | Simgesini değiştiren uygulama ve donan cihaz koşuyu bitirmez | #77 | birleşti |
| A25 | Kopan cihaz bağlantısı uygulama çökmesi sayılmaz | #79 | birleşti |
| A26 | Ekran ağacı ve ön plan sorgusu aynı anda okunur | #80 | birleşti |
| 22 | Oyunlar: düğmeleri görüntüden bulma, siyah kalan ve donan ekran, farklı motorlar, bozulan kayıt dosyası | #83, #86, #88, #89, #91–#94 | birleşti |
| 22 | Kör uygulama turları: kopan cihaz, ağ kaosunun sırası, yanlış uyarılar, öldürmeden önce sızıntı kanıtı, yalnız okuma kipi, Windows'ta yeniden başlayan uygulamanın çökmesi → v1.3.0 | #95–#99, #101 | birleşti |
| 22 | Düzeltmeler: pencere açamadan çöken Windows uygulaması, yatay oyunlarda dokunma alanı, reddedilen disk kaydı, ajanın port dosyası; iki parmak ölçümü → v1.3.1 | #102–#108 | birleşti |
| 23 | İnternetsiz uygulamada reklam teklifi, yavaş cihazda donma, az eylemli koşunun raporu, dördüncü kör tur, uygulamayı kapatan geri tuşu, yeniden başlatılan Windows uygulamasının log satırları → v1.4.0 | #110–#114 | birleşti |
| 24 | Çıkışı olmayan ekran, açılmayan uygulama, VPN izin penceresi, Windows'ta Flutter ve kör ekran, iOS'ta depolama taramasının süresi → v1.5.0 | #116–#120 | birleşti |
| 25 | Kullanılmayan kodun temizliği, Windows'ta Flutter çökmesi, beşinci kör tur, uygulamadan çıkaran düğmeler → v1.5.1 | #122–#124 | birleşti |
| 26–28 | Altıncı kör tur, takılan ve boş ekranda keşif, sistem pencereleri, kilitlenen cihaz, önce denenmemiş öğe, basılı tutma, kendi çizen uygulamalar, okunur rapor → v1.6.0 | #126–#160 | birleşti |
| 29 | 16 KB bellek sayfası, kaybolan form metni, tema ve yazı boyutu değişimi → v1.6.0 | #161–#165 | birleşti |
| 30–33 | Adsız düğmeler, iOS gizlilik bildirimi, yavaş açılış, küçük dokunma alanları → v1.6.0 | #166–#169 | birleşti |
| 34–36 | Test uygulamasına yeni hatalar, Themis'te Monkey ile karşılaştırma, donanım tuşları ve ACRA çökmeleri → v1.6.0 | #170–#172 | birleşti |
| 37–40 | Hazır GitHub eylemi, OWASP MASWE numaraları, değiştirilebilir `PendingIntent`, kayıtlı veriye bağlı hatanın yeniden oynatılması → v1.6.0 | #173–#177 | birleşti |

## Şu an çalışanlar

```bash
aegis doctor --platform android          # ortam tanısı: adb, hızlandırma, AVD'ler, cihaz, API
aegis devices                            # bağlı cihazlar ve AVD'ler
aegis run --platform fake --artifact tests/fixtures/fake_apps/notes.yaml --duration 60
aegis run --platform android --artifact <apk> --duration 120 --mode quick --avd aegis34
aegis run --platform android --artifact <apk> --duration 600 --config <setup_flows.yaml>  # girişli uygulama
aegis run ... --strategy random_walk|unvisited_first|weighted_novelty|coordinate_grid
aegis payloads list|validate             # fuzz payload kütüphanesi
aegis doctor --check-clean <koşu_dizini>  # cihaz ayarları koşu öncesiyle aynı mı?
aegis doctor --restore <koşu_dizini>      # yarım kalan koşunun cihaz ayarlarını geri al
aegis schema export --check              # report/events/config şemaları güncel mi?
aegis report <koşu_dizini>                # raporu olaylardan yeniden üret
aegis run ... --format json,html,junit,sarif --suppressions suppressions.yaml   # CI çıktıları (A16.2)
aegis replay <koşu_dizini> --until F-0003 --attempts 5   # bulguyu yeniden oynat (A10)
aegis minimize <koşu_dizini> --finding F-0003            # repro zincirini küçült (A10)
aegis diff <koşu_a> <koşu_b>              # yeni / kapanan / süren bulgular (A10)
aegis static --artifact app.apk --depth full -f json,html,sarif   # yalnızca statik analiz (A11)
aegis run --platform android --artifact app.apk --enable-proxy   # ağ yakalamalı koşu (A13.2)
aegis cert export --format android-res --out app/src/debug/res   # HTTPS için CA'yı debug build'e ekle (A13.2)
aegis net record --duration 60            # ağ trafiği kaydı, uç nokta haritası, OpenAPI (A13.1)
aegis net wireguard --app app.apk        # proxy ayarını yok sayan uygulamalar için tünel (A13.4)
aegis run --platform android --artifact app.apk --enable-proxy-chaos   # sunucu yanıtlarını bozarak dene (A14)
aegis run --platform android --artifact app.apk --offline-mock <koşu>/network/flows.mitm   # sunucusuz (A14)
aegis authz --run <koşu_dizini> --dry-run   # yetkilendirme testinin planı; --dry-run olmadan gerçek istek gönderir (A15)
```

Bir koşu `reports/<paket>_<zaman>/` altına `run.json`, `events.jsonl`, `report.json`, `findings.json`
`screen_graph.json` ve gerekiyorsa `device_state_guard.json` yazar.

## Faz faz

### A0 — Ortam ve kararlar
- Python 3.12+, uv, ruff, mypy (strict), pytest, import-linter (13 sözleşme) ve CI (Ubuntu + Windows).
- Mimari kırmızı çizgiler için grep tabanlı test: motor ve oracle'larda platform kodu, duvar saati ya da rastgelelik kaynağı yok; `adb` yalnızca `adb.py`'de çalıştırılıyor; `settings put` yalnızca `device_state.py`'de.
- ADR'ler (`docs/adr/`), geliştirici kurulumu (`docs/dev-setup-android.md`).
- Geliştirme makinesi: `C:\android-sdk`, AVD'ler `aegis34` (API 34) ve `aegis30` (API 30), WHPX hızlandırma.

### A1 — Çekirdek sözleşmeler
- Pydantic v2 modelleri: ekran, öğe, aksiyon, sonuç (`achieved`), cihaz olayı, bulgu.
- Olay günlüğü: yazıcı katı, okuyucu hoşgörülü (yarım son satırı ve bilinmeyen alanları atlar).
- Katmanlı yapılandırma (varsayılan < profil < dosya < ortam değişkeni < CLI), `${env:VAR}` sırları, `config_sha256`.
- Kapsam koruyucu (`ScopeGuard`), idempotent maskeleme (`Redactor`), sürümlü parmak izi.
- Şema dışa aktarımı; CI şema değişince bir ADR'nin de değişmesini şart koşuyor. `core` kapsamı ≥ %90.

### A2 — Motor iskeleti
- Durum makinesi, faz planı ve bütçe, orkestratör (tek thread, kurtarma, Ctrl+C 1/2/3), bulgu yöneticisi (parmak izi → tekilleştirme → şiddet).
- YAML modelli sahte uygulama ve deterministik `FakeDriver` (sanal saat).
- `random_walk` stratejisi, `CrashOracle`, JSON rapor.
- Kabul: 60 sn'lik sahte koşu yaklaşık 0,5 sn'de bitiyor; aynı tohumla `events.jsonl` bayt bayt aynı; 10 tekrarlanan çökme tek bulgu (`occurrences=10`).

### A3 — Cihaza dokunan temel katman
- `adb.py`: cihaz tarafındaki her argüman `shlex.quote` ile tırnaklanıyor; 21 zararlı girdi (`'; rm -rf`, `$()`, backtick…) gerçek cihaz kabuğunda aynen kaldı. Hatalar sınıflandırılıyor: cihaz yok, zaman aşımı, kurulum hatası (kodla).
- `emulator.py`: açık AVD'ye bağlanır, gerekirse başlatır; yalnızca kendi başlattığını kapatır. Açılış 4 koşulla bekleniyor; snapshot kaydet/yükle.
- `device_state.py`: her ayar değişmeden önce eski değer diske yazılıyor (fsync). Teardown ve `doctor --restore` ters sırayla geri yüklüyor. Çökme benzetiminden sonra `doctor --restore` cihazı temizledi.
- `install.py`: APK meta verisi (androguard), uyumluluk kontrolü, `-t`/`-d` ile yeniden deneme. Farklı imzalı kurulu paket, izin verilmedikçe kaldırılmıyor.

### A4 — Android sürücüsü
- `ui.py`: ekran ağacını öğe listesine çeviriyor. Görünmez öğeleri ve çerçeve kaplarını atıyor; Compose test etiketlerini kimlik olarak kullanıyor; Flutter gibi ağaçsız ekranları tanıyor. Okuma takılırsa `uiautomator dump` yedeği devreye giriyor.
- `input.py`: tüm aksiyon tipleri, her biri için bir yedek yol. Metin klavye açılmadan doğrudan alana yazılıyor ve geri okunuyor. Hızlı art arda dokunmada gerçekleşen aralıklar kaydediliyor.
- `system_dialogs.py`: çökme, ANR ve izin diyalogları tanınıyor; izin diyaloğunda tohumlu seçim (%80 izin ver / %20 reddet) olaya yazılıyor.
- `AndroidDriver`: yalnızca gerçekten yapabildiği yetenekleri bildiriyor. Çökme olayları ve bellek/CPU henüz yok, bu yüzden motor `CrashOracle`'ı kapatıp bunu olay günlüğüne yazıyor.
- AegisTarget v1: Login → not listesi (Compose) → not düzenleyici → Ayarlar. Eklenen hatalar: T01 (başlık > 5000 karakter) ve T03 (kaydederken döndürme).
- Kabul (aegis34, 120 sn):
  - 144 aksiyon, hata yok; hedefte 10 farklı ekran.
  - İzin diyaloğu politikası olaya yazıldı.
  - Koşu sonrası `--check-clean` temiz; 9 cihaz ayarı koşu öncesiyle birebir aynı.
  - Ağaç okuma p95 0,20 sn; dokunma + bekleme 0,48 sn.

### A5 — Olaylar, telemetri ve kararlılık oracle'ları
- `logcat.py`: üç logcat akışı ayrı thread'lerde okunuyor (`crash`, `events`, `main,system`). Akış koparsa üstel geri çekilmeyle ve kaldığı zamandan (`-T`) yeniden bağlanıyor; bu durum rapora sınırlama olarak yazılıyor. Java çökmesi, native tombstone ve `ANR in` blokları `am_crash`/`am_anr` kayıtlarıyla **tek olaya** birleştiriliyor. Başka uygulamaların çökmeleri (ör. açılışta systemui) eleniyor.
- PID takibi: aracın kendi durdurduğu süreçler (force-stop, `pm clear`, yeniden kurulum) işaretleniyor ve ölüm bulgusu üretmiyor. Çökmeden sonra sistem uygulamayı yeniden başlatırken `pidof` iki PID döndürebiliyor; takip bu yüzden PID kümesiyle yapılıyor.
- `exit_info.py`: Android 11+ resmi çıkış sebebi. Logcat bir çökmeyi kaçırırsa ölüm olayı exit-info ile doğru türe çevriliyor; düşük bellek → OOM; beklenen sebepler (kullanıcı durdurdu vb.) düşüyor.
- `telemetry.py`: PSS, Java/Native heap, Activity ve View sayısı, CPU (süreç ve ana thread), thread ve dosya tanıtıcı sayısı.
- Oracle'lar: ANR, süreç ölümü / OOM, bellek trendi (doğrusal regresyon + R²), Activity sızıntısı (aynı ekrana dönüldükçe artan Activity sayısı), CPU kilidi. Korelasyon penceresi olayın kendi zamanına göre; ANR'de 10 sn geriye genişliyor.
- Saat: cihaz ile host arasındaki fark açılışta ölçülüyor (3 örneğin medyanı); logcat zamanları host saatine çevriliyor.
- Parmak izi sürüm 2 (ADR 0019): APK içinden yüklenen native kütüphane frame'leri ve D8'in `$r8$lambda$<karma>` köprü frame'leri artık derlemeden bağımsız.
- AegisTarget v2: "Ağır" (T02 ANR), "Native" (T04 JNI `abort()`), "Galeri" (T05 Activity sızıntısı). NDK 28.2 ile derleniyor.
- Kabul (aegis34 API 34 ve aegis30 API 30): T01–T05 hedefli tetiklemede doğru kuralla yakalandı; her çökme tek olay; araç force-stop'ı bulgu üretmedi, `kill -9` STAB-DEATH-001 oldu; koşu ortasında `adb kill-server` sonrası okuyucular yeniden bağlandı ve sonraki çökme yakalandı.
- Uçtan uca (aegis34, 150 sn, `random_walk`): keşif kendi başına T03 çökmesini, T02 ANR'sini, T05 Activity sızıntısını ve bellek artış trendini buldu; koşu sonrası `--check-clean` temiz, logcat tampon boyutları özgün değerine döndü.

### A6 — Keşif, ekran soyutlama, kurtarma ve setup flow'lar
- Ekran kimliği artık motorda (ADR 0020): L0 pencere, L1 etkileşimli öğeler, L2 normalize metinler, L3 işaretli/etkin durumlar. Varsayılan `auto`: L1 ile başlar; aynı L1 altında çok farklı L2 görülürse o ekran L2'ye inceltilir ve karar olaya yazılır.
- Ekran grafiği: düğüm, kenar, deneme ve hatalı aksiyon kayıtları; BFS ile en kısa yol. Yol planında yalnızca güvenilir kenarlar kullanılıyor (cihazda aynı dokunuş 113/115 klavyeye, 2/115 listeye gitti; nadir sonucu yol saymak keşfi döngüye sokuyordu).
- Stratejiler: `unvisited_first` (varsayılan), `weighted_novelty`, `coordinate_grid` (ağaçsız ekranlar için ızgara + 8×8 algısal hash). Tehlikeli desenler ("çıkış", "hesabı sil") düşük olasılıkla seçiliyor, ardından giriş akışı yeniden çalışıyor; yasak desenler hiç seçilmiyor.
- Kurtarma merdiveni: uygulama dışı → BACK ×2 → öne getir; süreç ölü → başlat; ekran değişmiyor → BACK → yeniden başlat; aynı açılış çökmesi tekrarlanırsa → veriyi sil (+ setup flow) → yeniden kur → koşuyu bitir. Her basamak olay günlüğünde.
- Setup flow'lar: deklaratif giriş adımları, `${env:}` değerleri ve `secret: true` ile olaylarda maskeleniyor; veri silindikten sonra otomatik yeniden giriş.
- Veri silmeden sonra kurulumda verilmiş çalışma zamanı izinleri geri veriliyor. Snapshot isteğe bağlı (WHPX'te yükleme emülatörü çökertti).
- Yeni oracle'lar: takılan ekran (UX-STUCK-001), hata diyaloğu/Snackbar/Toast (UX-ERRDLG-001, TR+EN), çökme döngüsü (STAB-CRASH-003).
- Rapor: kapsam bölümü (ziyaret edilen/edilmeyen Activity'ler, soyutlama seviyeleri, grafik özeti).
- AegisTarget v3: giriş zorunlu; Ayarlar'da "Deneysel senkron" açıkken "Şimdi senkronize et" → gizli çökme (X01).
- Kabul (aegis34, 10 dk'lık koşular, seed 11/12/13, setup flow'lu):

  | Ölçüt | `unvisited_first` | `random_walk` |
  |---|---|---|
  | Ekran (seed 11 / 12 / 13) | 14 / 15 / 11 | 10 / 10 / 10 |
  | Ortalama ekran | 13,3 (**+%33**, eşik %30) | 10 |
  | Ortalama kenar | 93 | 52 |
  | Activity kapsamı | 5/5, 5/5, 5/5 | 5/5, 4/5, 5/5 |

  - Gizli çökme X01 setup flow'lu altı koşunun altısında bulundu; flow'suz koşular (seed 7 ve 11) giriş ekranını geçemedi ve bulamadı.
  - Uygulama dışına 161 çıkışın hepsinden en fazla 3 aksiyonda dönüldü; art arda en fazla 1 yeniden başlatma, hiçbir koşu kilitlenmedi. T02 (ağır ekran) artık keşfi kilitlemiyor.

### A7 — Fuzzing, payload kütüphanesi ve canary
- Payload kütüphanesi (`payloads/`): fuzz için 33 payload (uzunluk sınırları, Unicode, Türkçe İ/ı/ğ dönüşümleri, tip uyuşmazlığı, biçim dizesi, enjeksiyon, canary) ve yalnızca sohbet alanlarında seçilen 4 prompt injection şablonu. Üreteçler deterministik: aynı payload + tohum → aynı bayt. `ui_injectable: false` olanlar (ör. NUL baytı) UI'a hiç gönderilmiyor.
- Alan tipi çıkarımı: parola bayrağı → giriş tipi → ipucu/kimlik/açıklama → yakındaki etiket (TR+EN, kelime düzeyinde, "ŞİFRE" = "şifre" = "sifre").
- Fuzzer: her alana payload yazar, diğer alanları geçerli değerlerle doldurur (parola alanına parola canary'si) ve gönder düğmesine basar. Form bitmeden ekran değişirse forma geri döner; keşifte yeni bir form görünce de hemen birkaç vaka dener.
- Canary: `AGC-<ad alanı>-<sıra>-<crc>` (parola için `Agc!…`). Ad alanı tohumdan türüyor, böylece aynı tohumla olay günlüğü bayt bayt aynı kalıyor. Arama ek bağımlılıksız Aho-Corasick ile. Setup flow'daki `secret: true` değerler de izleniyor; olaylara ve rapora maskeli yazılıyor.
- Depolama taraması (`run-as`, yalnızca debuggable APK): SharedPreferences (anahtar adıyla), SQLite (tüm metin sütunları + WAL) ve dosyalar. Dosya içeriği motora taşınmıyor, yalnızca maskeli eşleşme dönüyor. Tarama 2 dakikada bir, parola girilen bir gönderimden sonra ve koşu sonunda.
- Yeni bulgular: parola loga (PRIV-LOG-001), diğer girdi loga (PRIV-LOG-002), başka sürecin logunda (PRIV-LOG-003), parola düz depoda (PRIV-STORE-001), diğer girdi depoda (PRIV-STORE-002), alan 10.000 karakteri kesmeden kabul etti (INP-LEN-001).
- AegisTarget v4 (0.0.3): T07 (giriş denemesi parolayla `Log.d`'ye), T08 (parola düz `login_draft.xml`'e), negatif kontrol (parola ayrıca şifreli `secure_prefs`'e).
- A6 hatası düzeltildi: keşif, "Çıkış" düğmesini giriş ekranına giden bir yol sanıp setup flow'dan sonra tekrar tekrar basıyordu; tehlikeli aksiyonlar artık yol planına girmiyor.
- Kabul (aegis34, standard mod 5 dk, setup flow'lu):

  | | seed 11 | seed 12 | seed 13 |
  |---|---|---|---|
  | T01 başlık > 5000 → çökme (fuzz gönderimiyle) | ✓ | ✓ | ✓ |
  | T07 parola loga (PRIV-LOG-001) | ✓ | ✓ | ✓ |
  | T08 parola düz prefs'e (PRIV-STORE-001) | ✓ | ✓ | ✓ |
  | Şifreli `secure_prefs`'te bulgu (negatif kontrol) | yok | yok | yok |
  | UI'a gönderilen `ui_injectable: false` payload | 0 | 0 | 0 |

  - Giriş parolası üç koşunun hiçbirinin olay günlüğünde düz geçmiyor.
  - Hedefli cihaz testleri: T07/T08 hem setup flow sırrıyla hem fuzz canary'siyle bulunuyor; T01 fuzz gönderimiyle tetikleniyor ve 10.000 karakterlik girdi INP-LEN-001 veriyor.

### A8 — Stres modu ve süreç ölümü senaryosu
- Stres fazını artık kendi motoru (`engine/stress.py`) yürütüyor. Önce her senaryo tohumlu bir sırayla birer kez deneniyor, sonra ağırlıklı seçime geçiliyor (A9 kabulünde eklendi: kısa koşuda %10 ağırlıklı süreç ölümü yoksa hiç seçilmeyebiliyordu). Senaryolar:
  - hızlı dokunma (rapid tap);
  - işlem sırasında döndürme: Kaydet'e basıldıktan 100–500 ms sonra;
  - arka plan → ön plan;
  - art arda BACK;
  - bellek baskısı (`send-trim-memory`);
  - süreç ölümü + son görevlerden geri dönüş.

  Gönderim düğmesi olan ekranlar önce seçiliyor; motor gerekirse oraya kendisi gidiyor.
- Süreç ölümü senaryosu:
  1. Forma işaret değeri (canary) yazılır.
  2. HOME'a basılır.
  3. Uygulama arka planda öldürülür (`am kill`).
  4. Son görevler ekranından geri dönülür.
  5. Geri yüklenen ekran ve alan karşılaştırılır.
- Senaryonun güvenceleri:
  - `am kill` uygulama öndeyken hiç çağrılmıyor.
  - Aracın kendi öldürmesi "süreç beklenmedik öldü" bulgusu üretmiyor.
  - Uygulama bilerek arka plandayken kurtarma devreye girmiyor.
- Rapor (`report.stress`) hedeflenen değil, gerçekleşen zamanlamaları gösteriyor:
  - rapid tap aralığının ortalaması, p95'i ve en büyüğü;
  - dokunuştan döndürmeye gecikme;
  - süreç ölümü ve geri yükleme sonuçları.

  Aynı özet CLI çıktısında da var. Hedef aralık tutturulamazsa rapora sınırlama olarak yazılıyor.
- AegisTarget v5 (0.0.4): **T16**. Düzenleyici taslağı ViewModel'de `lateinit` tutuluyor. Süreç ölümünden sonra geri yüklemede taslak atanmamış oluyor ve uygulama `UninitializedPropertyAccessException` ile çöküyor.
- Kabul (aegis34, aggressive mod 5 dk, setup flow'lu):

  | | seed 21 | seed 22 | seed 23 |
  |---|---|---|---|
  | T03 Kaydet sırasında döndürme → `Fragment not attached` | ✓ | ✓ | ✓ |
  | T16 süreç ölümünden sonra geri yükleme → `lateinit` çökmesi | ✓ | ✓ | ✓ |
  | Süreç ölümü: öldürme / son görevden dönüş | 2/2 | 2/2 | 2/2 |
  | Aracın kendi öldürmesinden STAB-DEATH-001 | yok | yok | yok |
  | Rapid tap gerçekleşen aralık (ort / maks, hedef 30 ms) | 164 / 198 ms | 165 / 216 ms | 169 / 216 ms |
  | Dokunuştan döndürmeye (en az–en çok) | 159–190 ms | 163–414 ms | 193–488 ms |

  - Her öldürmede ön plandaki uygulama başlatıcıydı.
  - Geri dönüşte başlatılan bileşen `MainActivity` oldu (giriş noktası `LoginActivity` değil); yani uygulama kayıtlı durumdan geri yüklendi.

### A9 — Kanıt deposu, HTML rapor → v0.1.0
- Kanıt deposu (`evidence/`): her kanıt içeriğinin sha256'sıyla bir kez yazılıyor. Ekran görüntüleri son 10'luk bir halka tamponda tutuluyor; bir bulgu çıkınca o anın ve önceki 3 ekranın görüntüsü kalıcı oluyor. Disk kotası (varsayılan 500 MB) dolarsa en eski kalıcı olmayan silinir; yine de sığmazsa rapora sınırlama yazılır.
- Ekran görüntüsü politikası: yeni ekranda, her 10 aksiyonda bir ve bulgu anında. `FLAG_SECURE` pencerelerde siyah görüntü notu düşülüyor.
- Log penceresi: hedef uygulamanın süreçlerine ait `main/system` satırları maskelenerek son 5 dakikalık bir tamponda tutuluyor. Bulgu olduğunda olaydan 5 sn önce – 2 sn sonrası kesiliyor.
- Oracle'ların kanıt istekleri (`screenshot_now`, `ui_tree_now`, `log_window:-5s:+2s`, ham çökme bloğu, depolama alıntısı) `engine/evidence_collector.py` ile karşılanıyor; her bağlama `evidence` olayı olarak günlüğe giriyor.
- `report.html`: tek dosya, çevrimdışı açılıyor (CSP ile dış istek yok), bütün metin autoescape'li. İçinde:
  - yönetici özeti ve sınırlamalar;
  - filtrelenip gruplanabilen bulgu kartları: kanıt galerisi, katlanır stack trace/log, aksiyon zinciri;
  - stres özeti, keşif haritası, bellek/CPU zaman çizelgesi (SVG);
  - koyu/açık tema ve yazdırma görünümü.
- `aegis report <koşu dizini> [--format html,json]` raporu olay günlüğünden yeniden üretiyor.
- Otomatik sınırlamalar: ağ kapalı, depolama okunamadı, UI ağacı okunamayan ekranlar, kanıt kotası aşıldı, rapid tap zamanlama sapması.
- `scripts/detection_matrix.py`: raporları `expected_findings.yaml` ile karşılaştırıyor (beklenen bulgulara `match` metni eklendi; aynı kuraldaki farklı çökmeler ayırt ediliyor).
- Kullanıcı belgeleri: [docs/kullanim/](kullanim/README.md) — kurulum, ilk koşu, raporu okumak, sık sorunlar.
- Sürüm `0.1.0`; sürüm notu CHANGELOG'da. `v0.1.0` etiketi A9 birleştirme commit'inde (`8aa6871`).
- Activity sızıntısı ölçümünden önce zorunlu GC (ADR 0023): debuggable uygulamada telemetri her bellek örneğinden önce `run-as <paket> kill -10 <pid>` gönderiyor (ART'ta SIGUSR1 → GC). "Activities" sayısı artık yalnızca gerçekten tutulanları gösteriyor. PERF-MEM-002 bu örneklerde "sayı düşmeden en az 2 artış" kuralını kullanıyor.
- Kabul sırasında bulunan hatalar:
  - Halka tampondan silinmiş bir ekran görüntüsü aynı içerikle yeniden yazılınca motor `list.remove` hatasıyla duruyordu (30 dk'lık koşu 9. dakikada kesildi).
  - A8'in stres seçimi süreç ölümünü kısa koşularda atlayabiliyordu (%10 ağırlık, stres fazında ~10 senaryo). İlk tur eklendi; ilk turdaki senaryo, hedef ekrana giderken kurtarma araya girince kayboluyordu, o da düzeltildi. Düzeltmeler A8 dalında.
  - Çökmenin log penceresinde istisna satırı yoktu: Android `FATAL EXCEPTION` ve stack'i yalnızca crash tamponuna yazıyor, pencere ise yalnızca `main/system` satırlarını topluyordu. Cihaz testi yakaladı; artık crash akışı da pencereye giriyor.
  - T05 aynı tohumla bir turda bulunup öbüründe kaçıyordu: kapatılmış ama toplanmamış Activity'ler sayıyı oynatıyordu (3 → 6 → 5). Zorunlu GC bunun için.
- Kabul (aegis34, aggressive mod, setup flow'lu; son kodla):

  | | uzun (30 dk, seed 31) | seed 41 | seed 42 | seed 43 |
  |---|---|---|---|---|
  | v0.1 tespit matrisi (8 hata) | %88 | %88 | %88 | %75 |
  | Kaçırılan | T04 | T04 | T04 | T04, T05 |
  | Yanlış pozitif (`secure_prefs`) | yok | yok | yok | yok |
  | Aksiyon | 1076 | 158 | 146 | 143 |
  | Kanıt dizini (kota 500 MB) | 4 MB | 4 MB | 4 MB | 5 MB |

  - Matris kriteri (≥ %85, 3 tohumun 2'si) sağlandı. T04 hiçbir koşuda bulunmuyor: native çökme yalnızca `boom` girdisiyle tetikleniyor, keşif ve fuzz bu girdiyi üretmiyor (hedefli cihaz testi buluyor). Bu yüzden kalan 7 hatanın hepsi bulunmalı; pay yok.
  - Seed 43'te T05 kaçtı: keşif sızıntılı ekrana aynı süreç ömrü içinde yalnızca bir kez girdi. GC'li sayı 1 → 2'de kaldı; tek ziyaret sızıntı sayılmıyor.
  - Aracın RSS'i 4 koşu boyunca en çok 95,7 MB (sınır 600 MB).
  - 30 dk'lık koşuda rapid tap ortalaması 1,4 sn çıktı. Bunun nedeni ağır ekrandaki düğmeye yapılan tek bir rapid tap: uygulama her dokunuşta ana thread'i 10 sn kilitliyor (T02). Diğer koşularda ortalama ~190 ms.
  - Önceki turlar (`reports/a9-accept/`, düzeltmeler sırayla eklendikçe): ilk tur %88/%88/%75; ilk tur düzeltmesinden sonra %75/%75/%75 (T05 iki kez, T03 bir kez); GC eklenince %88/%75 (seed 43, Windows uyku moduna geçtiği için geçersiz).
  - "Yeni kullanıcı belgelerle 30 dakikada ilk raporu alabiliyor" kriteri bir başkasıyla denenmedi; açık.

### A10 — Replay, minimizasyon ve diff
- `aegis replay <koşu> --until F-xxxx`: uygulamayı sıfırlar (varsayılan `clear_data`), giriş akışını çalıştırır ve bulguya giden kayıtlı aksiyonları yeniden oynatır. Orkestratörde ayrı bir `REPLAY` fazı; oracle'lar, kurtarma ve kanıt aynen çalışıyor, sonuç yeni bir koşu dizini ve raporu.
  - Setup flow ve kurtarma aksiyonları oynatılmıyor; gerektiğinde yeniden tetikleniyor (sırlar `--config`'ten).
  - Olay günlüğünde kısaltılmış uzun payload'lar `payload_id` + tohumdan aynen yeniden üretiliyor; canary'ler aynı değerleriyle izleniyor.
  - Her adımda ekran kayıttakiyle karşılaştırılıyor: `strict` sapmada duruyor, `tolerant` devam edip sapmayı yazıyor.
  - `--attempts N` ile yeniden üretme oranı.
- `aegis minimize <koşu> --finding F-xxxx`: her denemesi bir replay olan delta debugging (en çok 30 deneme). Önce kayıttaki ekran geçişlerinden adaylar deneniyor: başlangıçtan son ekran girişine en kısa yol + o girişten sonrası. Sonuç özgün koşuya eklenip rapor yeniden üretiliyor; kartta "Minimal adımlar".
- `aegis diff <a> <b>`: bulgular parmak iziyle yeni / kapanan / süren.
- AegisTarget: `-PaegisFixT01=true` derlemesi T01'i düzeltiyor (diff kabulü için).
- Kabul (aegis34; kaynak: A9 kabul koşuları, aynı APK):

  | Ölçüt | Sonuç | Kriter |
  |---|---|---|
  | T01 replay (seed 41, 54 adım) | 5/5 | ≥ 4/5 |
  | T03 replay (seed 43, 8 adım) | 5/5 | ≥ 4/5 |
  | T03 replay (seed 41, 57 adım) | 5/5 | ≥ 4/5 |
  | T01 minimizasyonu | 54 → 3 adım (%94), 13 deneme, 8,5 dk | ≥ %70, ≤ 30 deneme |
  | `diff`, T01 düzeltilmiş sürüm (seed 41) | T01 "kapanan" | kapanan |

  - Minimal adımlar: var olan nota dokun → 5001 karakterlik başlık → Kaydet.
  - Düzeltilmiş sürümle koşu 5001 karakterlik başlığı 3 kez denedi, çökme olmadı: T01 gerçekten kapandı, keşif kaçırmadı.
  - Fake sürücüde 605 adımlık bir T01 zinciri 13 denemede 3 adıma iniyor; ekran adayları olmadan aynı bütçeyle ancak %38 kısalıyordu.
  - A10 kaynak koşuları (seed 41/42, A10 koduyla) T03'ü bulmadı: döndürme senaryosu bu kez Kaydet'i değil başka düğmeleri hedefledi (keşfin gezdiği ekranlar cihaz zamanlamasına bağlı). Replay kabulü bu yüzden T03'ü içeren A9 koşularıyla yapıldı.

### A11 — APK statik analizi
- `aegis static --artifact app.apk`: uygulamayı çalıştırmadan APK'yı inceler. Cihaz gerekmez. Çıktı sıradan bir koşu dizini; rapor, HTML, SARIF ve `aegis diff` aynen çalışıyor.
  - **`manifest` derinliği** (saniyeler):
    - manifest kuralları (debuggable, allowBackup, cleartext, dışa açık bileşenler, provider izinleri, FileProvider yolları, task hijacking, deep link'ler, hassas izinler, düşük targetSdk);
    - ağ güvenlik yapılandırması (kullanıcı CA güveni, cleartext domainler, sertifika sabitleme ve süresi);
    - imza (yalnızca v1, release'te debug sertifikası) ve native kütüphaneler;
    - kaynak dizelerinde ve `assets/` dosyalarında sır taraması.
  - **`full` derinliği:** DEX kodu ayrı bir süreçte okunur. Kontroller:
    - TrustManager/HostnameVerifier her şeyi kabul ediyor mu;
    - WebView JS köprüsü ve file:// erişimi; TLS hatası yok sayma;
    - ECB, MD5/SHA-1, sabit IV; herkese açık dosya modu; `Runtime.exec`;
    - SQL string birleştirme; log'a hassas değer.

    Zaman sınırı dolarsa o ana kadar incelenen DEX'lerin sonucuyla devam ediliyor (kısmi sonuç + sınırlama).
  - Bulgunun konumu kartta "Konum (APK)" olarak görünüyor (manifest öğesi ya da `sınıf->metot`). Gömülü sırların değeri maskeli.
  - `--suggest-scope`: koddaki hostlardan `scope.yaml` taslağı. SARIF 2.1.0 (`-f sarif`): GitHub code scanning için.
- `aegis run` (Android) statik analizi kurulumdan önce otomatik yapıyor (STATIC fazı); bulgular aynı rapora giriyor.
  - Dinamik fazlara ipuçları `static/hints.json`'a yazılıyor: dışa açık bileşenler ve koddaki extra anahtarları (ör. `user_id`), deep link desenleri, hostlar.
  - `--no-static` ile kapanıyor.
- AegisTarget 0.0.5:
  - T13 `allowBackup="true"`;
  - T14 `ExportedDebugActivity` (girişi atlayıp notları gösteriyor);
  - T15 `strings.xml`'de sahte AWS anahtarı;
  - izin korumasız `NotesProvider` (notları döndürüyor);
  - A12'de doğrulanacak T10 (`user_id` yoksa NPE) ve T11 (`notes://open/abc` → NumberFormatException).
- Kabul:

  | Ölçüt | Sonuç | Kriter |
  |---|---|---|
  | T13, T14, T15 (AegisTarget 0.0.5) | üçü de bulundu | bulunmalı |
  | AegisTarget yanlış pozitif | 1 | ≤ 3 |
  | Element 1.6.62 (F-Droid, 70 MB, 8 DEX), `manifest` | 2,1 sn | < 15 sn |
  | Element, `full` (sınır 300 sn) | 85 sn, tam | sınıra uyuyor |
  | Element, `full --timeout 30` | 30,6 sn, 3/8 DEX, kısmi sonuç + sınırlama | kısmi sonuç + sınırlama |

  - AegisTarget'taki tek yanlış pozitif: `STATIC-AND-004` özetindeki androidx `PreviewActivity`. Compose araç Activity'si yalnızca debug derlemelerinde var.
  - Diğer bulgular kasıtlı:
    - `STATIC-AND-004` (`DeepLinkActivity`), `-007` (NotesProvider), `-016` (`notes://`);
    - `-011` (targetSdk 34 bilinçli seçim);
    - `-CODE-012` (T07: log'a parola);
    - `NATIVE-001` (T04 native kütüphanesi).
  - Element'te bulunan iki yanlış pozitif sınıfı düzeltildi:
    - `RSA/ECB/…` artık ECB sayılmıyor;
    - FileProvider alt sınıflarının zorunlu `grantUriPermissions` ayarı STATIC-AND-008 üretmiyor; yolları STATIC-AND-009 denetliyor.
  - Element'te kalan bulgular gerçek: ör. `<external-path path=".">` (009), WebView'da file:// erişimi (CODE-004).
  - Cihazda 90 sn'lik `aegis run`: faz sırası PREFLIGHT → STATIC → SETUP → LAUNCH; statik (8) ve dinamik (3) bulgular aynı raporda.

### A12.1 — Bileşen fuzzing: altyapı ve dışa açık Activity'ler
- `aegis run` (Android) keşiften önce `COMPONENTS` fazını çalıştırıyor: statik analizin bulduğu dışa açık, izin korumasız Activity'ler doğrudan ve bozuk girdilerle başlatılıyor.
  - Sıra: boş başlatma → intent-filter'a uyan başlatma → extra mutasyonları (boş, 10.000 karakter, negatif, maks int, yanlış tip, bozuk URI, kabuk karakterleri…).
  - Bütçe toplam sürenin en çok %10'u, sondaki yeniden başlatma dahil. Kullanılmayan süre diğer fazlara kalıyor.
  - Çökme `CMP-CRASH-001` bulgusu oluyor; açıklamada hangi girdiyle çöktüğü yazıyor, repro tek aksiyon.
- Zararlı extra'lar araçta ya da cihaz kabuğunda çalışmıyor: 32 değer (kabuk komutları, satır sonları, `am` bayrağı gibi görünen metinler) denendi, uygulama hepsini aynen gösterdi. Aynı metinler extra anahtarı olarak da gönderildi; cihazda hiçbir komut çalışmadı.
- Kabul (aegis34, aggressive, 5 dk, 3 seed):

  | Ölçüt | seed 51 | seed 52 | seed 53 | Kriter |
  |---|---|---|---|---|
  | T10 (`CMP-CRASH-001`) | bulundu | bulundu | bulundu | bulunmalı |
  | Bileşen fazı süresi | 29,4 sn | 27,1 sn | 26,9 sn | ≤ 30 sn (%10) |
  | 12 hatalık matris (v0.1 kümesi + T10, T13–T15) | %92 | %92 | %92 | ≥ %85 |

  - T10 replay: `aegis replay` ile 5/5 denemede, 0 sapma.
  - Her koşuda kaçan tek hata T04 (sihirli girdi, bilinen sınırlama). Bileşen fazının eklenmesi eski tespitleri düşürmedi.

### A12.2 — Deep link fuzz'ı ve bulgu birleştirme
- Bileşen fazı uygulamanın deep link'lerini de deniyor: intent-filter'dan kurulan geçerli adres, bozuk kimlikler ve dış adres taşıyan parametreler. Adres gerçek bir bağlantı gibi, ama yalnızca hedef uygulamaya gönderiliyor.
- `DL-REDIR-001` (açık yönlendirme): uygulama, parametredeki adresi doğrulamadan tarayıcıda ya da kendi WebView'inde açıyor. Denemede gerçekte var olmayan `aegis-redirect.invalid` adresi kullanılıyor.
- Aynı çökme hem arayüzden hem dışarıdan görülürse tek bulgu oluyor; yüksek olan şiddet geçerli, `diff` de ikisini eşleştiriyor. AegisTarget'ta iki yoldan da ulaşılan bir çökme olmadığı için bu davranış yalnızca sahte sürücüyle sınandı.
- Replay artık son adımdan sonra ekrana da bakıyor; ekrandan anlaşılan bulgular önceden yeniden üretilemiyordu.
- Kabul (aegis34, aggressive, 5 dk, 3 seed):

  | Ölçüt | seed 61 | seed 62 | seed 63 | Kriter |
  |---|---|---|---|---|
  | T10, T11 (`CMP-CRASH-001`) | bulundu | bulundu | bulundu | bulunmalı |
  | X02, X03 (`DL-REDIR-001`) | bulundu | bulundu | bulundu | bulunmalı |
  | Bileşen fazı süresi | 28,0 sn | 29,0 sn | 27,0 sn | ≤ 30 sn (%10) |
  | 14 hatalık matris | %93 | %93 | %93 | ≥ %85 |

  - İlk turda seed 61 X03'ü kaçırdı (WebView sayfayı geç çizdi). Bekleme eklendikten sonra üç koşu baştan yapıldı; tablo ikinci turun sonucudur. İkinci turda sayfa her seferinde zamanında çizildi, bekleme devreye girmedi; geç çizilen sayfa durumunu birim test doğruluyor.
  - T11, X02 ve X03 replay: her biri 5/5 denemede, 0 sapma.
  - Kaçan tek hata yine T04.

### A12.3 — Servis, receiver ve provider
- Bileşen fazı ekranı olmayan bileşenleri de deniyor: servis ve receiver bozuk girdilerle çağrılıyor, provider'dan yalnızca okuma yapılıyor (ekleme, silme, güncelleme yok).
- `CMP-PROV-001`: provider izinsiz veri döndürüyor, SQL enjeksiyonuna açık ya da klasörü dışındaki dosyayı açıyor. Üçü ayrı bulgu. Rapora veri değil, satır sayısı ve sütun adları yazılıyor.
- Statik bulgu ("bileşen korumasız dışa açık") ile onu kanıtlayan dinamik bulgu birbirine bağlanıyor. Raporda "Bileşen fazı" tablosu var.
- Arka planda servis başlatma kısıtından doğan çökme bulgu sayılmıyor, sınırlama olarak yazılıyor.
- A12.2'den kalan üç açık kapandı: sayfayı 2 sn geç yükleyen WebView (X03) ve aynı çökmenin arayüzden de görülüp tek bulguda birleşmesi (X04) artık cihazda sınanıyor; tam cihaz takımı çalıştırıldı.
- Kabul (aegis34, aggressive, 5 dk, 5 seed):

  | Ölçüt | seed 71 | seed 72 | seed 73 | seed 74 | seed 75 | Kriter |
  |---|---|---|---|---|---|---|
  | T10, T11, X02–X09 | hepsi | hepsi | hepsi | hepsi | hepsi | bulunmalı |
  | Bileşen fazı süresi | 28,5 sn | 29,1 sn | 28,2 sn | 27,9 sn | 27,8 sn | ≤ 30 sn (%10) |
  | 20 hatalık matris | %95 | %95 | %90 | %95 | %95 | ≥ %85 |

  - T04 her koşuda, T05 seed 73'te kaçtı (ikisi de bilinen sınırlama). Negatif kontrol `RefreshReceiver` hiçbir koşuda çökme bulgusu üretmedi.
  - Bu tablo son turun sonucudur; önceki turlar kabul edilmedi. Giderilen nedenler:
    - Faz bütçeyi aşıyordu (en çok 37,8 sn): sondaki yeniden başlatmaya az süre ayrılıyordu, takılan bir `pidof` da 10 sn yiyordu.
    - Üst üste çökmede sistemin açtığı diyalog çöken süreci donuk tutuyor, sonraki yayın 15 sn bekliyordu.
    - X06 bazı koşularda kaçıyordu: çöken servisin yeniden başlaması yayınla yarışıyor, receiver'lar da en sona kaldığı için süreye sığmıyordu. Artık önce her bileşen bir kez deneniyor.
  - Beş seed'den sonra iki küçük düzeltme yapıldı (takılan okuma komutları bir kez yineleniyor; cihaz hatasıyla yarım kalan replay denemesi orana katılmıyor). Son kodla bir koşu daha yapıldı (seed 76): aynı hataların hepsi bulundu, faz 28,6 sn, matris %90 (T04 ve T05 kaçtı).
  - Replay (seed 76): 9 dinamik bulgunun her biri 5/5 denemede yeniden üretildi.

### A13.1 — Ağ yakalama çekirdeği
- mitmproxy ayrı süreçte çalışıyor. Akışlar maskelenip `flows.jsonl`'a yazılıyor; kayıttan uç nokta haritası ve OpenAPI 3.1 belgesi çıkıyor. `aegis net record` bunu cihazsız kullanıma açıyor.
- Test backend'i yazıldı: çift kayıt (T06), düz HTTP giriş (T09), sahiplik kontrolü olmayan not (T17), kimliksiz yönetici sayfası (T18), SQL hatasını sızdıran arama.
- Kabul (cihazsız, gerçek proxy süreci ve gerçek backend ile):
  - 11 istek doğru sıra, durum ve zamanla kayda geçti; `openapi.json` kullanılan 8 işlemin hepsini içeriyor.
  - Gerçek token ve parola yalnızca ham kayıtta (`flows.mitm`) var, diğer dosyaların hiçbirinde yok.
  - Proxy süreci öldürülünce kayıt kullanılabilir kalıyor ve ölüm bir kez bildiriliyor. Ana süreç öldürülünce proxy de kapanıyor. Gerçek Ctrl+C ile kapanış 0,8 sn.
  - HTTPS: CA'ya güvenen istemcinin trafiği çözülüyor; güvenmeyen istemci ve sertifikası geçersiz sunucu ayrı ayrı bildiriliyor.
- Yol haritasındaki "aynı konumda 5+ farklı değer" kuralı daraltıldı: olduğu gibi uygulansaydı `/login`, `/notes`, `/search`… tek uç nokta sayılırdı.
- Yol üstünde bulunan iki eski hata düzeltildi: çıktı bir dosyaya/boruya yönlendirilince Türkçe Windows'ta `→` karakteri komutu düşürüyordu; statik koşunun raporu "Koşu erken bitti: static_complete" diyordu.
- Android sürücüsü değişmedi; cihaz takımı bu parçada yeniden çalıştırılmadı.

### A13.2 — Cihazın proxy'ye bağlanması
- `aegis run --enable-proxy` cihazı proxy'ye kendisi bağlıyor ve koşu sonunda ayarları geri alıyor. HTTPS yakalamanın çalışıp çalışmadığını koşu sırasında denetleyip rapora yazıyor.
- `aegis cert export`, proxy CA'sını debug build'e eklemek için gereken dosyaları üretiyor.
- AegisTarget artık backend'iyle konuşuyor: giriş düz HTTP'den (T09), notlar HTTPS'ten.
- Emülatörde ölçülüp tasarımı değiştiren üç şey:
  - Android'in proxy ayarı küresel: Google servisleri de proxy'den geçiyor ve CA'yı reddediyor. Her akışa bir sahip atanıyor; yalnızca uygulamanınki bulguya ve haritaya giriyor.
  - Bir kabul koşusunda başka bir süreç `ad.doubleclick.net`'i reddetti ve yanlış `NET-TLS-001` çıktı. Uygulama CA'ya güvendiğini gösterdiyse, APK'da geçmeyen adresin reddi artık bulgu değil, raporda "sahibi belirlenemedi" notu.
  - CA'ya güvenmeyen release build'in bütün HTTPS istekleri düşüyordu. Reddeden adresler artık çözülmeden geçiriliyor, uygulamanın ağı çalışmaya devam ediyor.
- Kabul (aegis34, gerçek backend):
  - Debug build'de HTTPS akışları görülüyor ve `NET-TLS-001` yok; release build'de `NET-TLS-001` ve sınırlama var.
  - Koşu sürerken proxy öldürülünce cihaz doğrudan ağa dönüyor, koşu tamamlanıyor, rapor bunu yazıyor.
  - Koşu sonunda `http_proxy` ve `adb reverse` özgün durumda.
  - Araç zorla öldürülünce proxy kendini kapatıyor; cihaz `aegis doctor --restore` ile düzeliyor.
  - Son kodla 5 dakikalık üç koşuda negatif kontrol temiz; matris %88, %88, %75 (T04 her zamanki gibi, T16 seed 85'te kaçtı). Aynı tohumlarla proxy açık ve kapalı koşular eşit sonuç verdi (%88).
  - Ağ yakalamalı koşunun bulgusu `aegis replay` ile yine ağ yakalamayla yeniden üretildi.

### A13.3 — Ağ oracle'ları ve A13 ana kabulü
- Yakalanan trafikte yedi yeni kural çalışıyor: şifresiz HTTP (`NET-CLEAR-001/002`), çift gönderim (`NET-DUP-001`), sunucu hataları (`NET-5XX-001/002`), HTML'e kodlanmadan dönen girdi (`NET-REFL-001`) ve üçüncü tarafa giden kullanıcı verisi (`PRIV-3P-001`).
- Her istek onu başlatan aksiyona bağlanıyor. Bulgu kartında isteğin maskeli özeti, raporda uç nokta tablosu var.
- AegisTarget 0.0.9: Kaydet'in çift gönderimi (T06) ve sunucusu hatalı bir arama ekranı (X11, X12).
- Kabul koşuları ve cihaz takımı beş kusur ortaya çıkardı; hepsi düzeltildi, testleri yazıldı:
  - İçeriği değişen formda (arama sonuçları) fuzz planı her seferinde baştan başlıyordu; bir koşuda fuzz süresinin tamamı o ekranda geçti.
  - Ulaşılamayan stres hedefinde (oturum açıkken giriş ekranı) senaryo rastgele bir düğmede harcanıyordu.
  - Stres sayacı yalnızca formu sayıyordu; bir formda yapılan senaryo öteki senaryoları o formdan uzaklaştırıyordu.
  - Hızlı dokunmadan sonraki tekil dokunuşun isteği hızlı dokunmaya yazılabiliyordu (yanlış `NET-DUP-001` riski).
  - Yatayda çöken uygulamayı Android yatay başlatıyordu; koşu bir öncekinin nasıl bittiğine bağlı kalıyordu.
- Kabul (aegis34, gerçek backend, 5 dakikalık koşular, proxy açık). Düzeltmeler turlar arasında eklendi:

  | Tur | Tohumlar | v0.1 matrisi | T06 | T09 | Sonuç |
  |---|---|---|---|---|---|
  | 1 | 82, 84, 85 | %88, %88, %75 | 2/3 | 3/3 | geçti |
  | 2 | 82, 84, 85, 86 | %75, %75, %75, %88 | 3/4 | 4/4 | kaldı (sayaç kusuru) |
  | 3 | 82, 84, 85, 86, 87, 88 | %88, %75, %88, %88, %88, %88 | 5/6 | 6/6 | geçti |
  | Onay (yön düzeltmesinden sonra) | 82, 84, 85 | %75, %88, %88 | 3/3 | 3/3 | geçti |

  - 3. turun ölçütü (en az üçte ikisi ≥ %85) koşudan önce belirlendi; 87 ve 88 daha önce denenmemişti. Hızlı dokunma penceresi 3. turdan sonra düzeltildi; kayıtlardaki `NET-DUP-001` bulgularının hepsi dokunma sürerken gönderilmiş isteklere dayanıyor, sonuç değişmiyor.
  - T06 seed 85'te kaçtı: alanda kalan 5001 karakterlik başlık ilk dokunuşta T01 çökmesini tetikledi. 3. turda X11 6 koşunun 5'inde, X12 3'ünde bulundu.
  - Negatif kontrol 16 koşunun hepsinde temiz: debug build'de `NET-TLS-001` yok. 3. turda `openapi.json` kullanılan bütün uç noktaları içeriyor.
  - `NET-DUP-001` ve `NET-REFL-001` `aegis replay` ile 2/2 denemede yeniden üretildi.

### A13.4 — İleri yakalama
- **Release build'in HTTPS'i:** root'lu emülatörde `network.ca_strategy: system_store_root` ile uygulamaya dokunmadan görülüyor. CA yalnızca hedef uygulamanın süreçlerine bağlanıyor; zygote, init ve sistem bölümü değişmiyor (ADR 0031).
  - Planlanan iki yöntemin (`-writable-system` + yeniden başlatma, deneysel `apex_inject`) yerine tek yöntem var. Bütün cihaza yapılan bağlama denendi ve bırakıldı: Google servislerinin 18 akışı hedef uygulamanın sayıldı.
- **Proxy ayarını yok sayan uygulamalar:** `network.mode: wireguard` trafiği tünelden alıyor; `aegis net wireguard` yapılandırmayı ve kurulum adımlarını veriyor (ADR 0032). Aynı uygulamada `system_proxy` 0 akış, tünel 23 akış gördü.
- İki yöntem de API 30, 34 ve 36'da cihaz testiyle doğrulandı. API 36 için geçici bir AVD kullanıldı, sonra silindi.
- Yolda bulunup düzeltilenler:
  - **A13.2'den kalan kusur:** proxy açıkken `10.0.2.2` kullanan uygulamanın istekleri zaman aşımına düşüyordu. AegisTarget `127.0.0.1` kullandığı için testler görmemişti.
  - Bu düzeltmenin ilk hâli akışların zamanını kaydırdı; istekler bir önceki aksiyona bağlandı. Cihaz testi yakaladı, cihazsız bir test de eklendi.
  - CA izleyicisi, süreç numarası hedefin uid'sine eşit olan başka bir uygulamayı da seçebiliyordu.
  - Stres, listesi henüz çizilmemiş ana ekranda başlarsa düzenleyiciye giden yolu bulamayıp onu eliyordu (T03 ve T16 kaçıyordu).
  - "Kaydet"in kapattığı düzenleyiciye yazmaya çalışan giriş 25 sn'ye kadar sürüyor, metni yeni ekranda başka bir yere yazıyor ve başarılı görünüyordu.
  - Yavaş cihazda giriş ekranı henüz boşken bakılınca giriş atlanıyor, koşu girişsiz sürüyordu. Artık ilk öğeler için 5 sn'ye kadar bekleniyor.
- Yavaşlama sorusu: eski (A13.3) ve yeni kod dönüşümlü koşuldu (tohum 82, 84, 85). Aksiyon sayısı eski 194, 239, 231; yeni 239, 235, 236. A13.4 koşuyu yavaşlatmıyor.

Kabul turları (v0.1 matrisi, 300 sn; ölçüt: grupta en az 2 koşu ≥ %85, negatif yok):

| Tur | Ortam | 82 / 84 / 85 | 91 / 92 / 93 | Sonuç |
|---|---|---|---|---|
| 1 | yerel, uzun süredir açık emülatör | %50, %62, %62 | — | **kaldı** |
| 2 | yerel, dönüşümlü ölçümün yeni kodu | %88, %75, %62 | — | **kaldı** (stres gezinme kusuru) |
| 3 | yerel, tam cihaz takımından hemen sonra | yarıda kesildi | — | emülatör 1,6–3,3 kat yavaştı |
| 4 | GitHub Actions | %88, %88, %75 | %88, %62, %75 | **kaldı** (kapanan alana yazma kusuru) |
| 5 | GitHub Actions, iki düzeltmeyle | %62, %88, %88 | %62, %88, %88 | **geçti** |

5. turda T06 5/6, T09 6/6 koşuda bulundu; negatif kontrol bütün turlarda temiz.

### Cihaz testleri GitHub Actions'ta
- `.github/workflows/device.yml`: AegisTarget'ı derler, tam cihaz takımını ve altı kabul tohumunu koşar. Elle ya da PR'a `cihaz` etiketi konunca çalışır; ~25 dk sürer.
- Her tohum kendi makinesinde, yeni açılmış emülatörde koşar. Koşudan önce ve sonra emülatörün hızı ölçülüp günlüğe yazılır.
- WireGuard testi orada atlanıyor: VPN izni cihazda elle veriliyor. Yerelde geçti.

### A14 — Ağ kaosu ve çevrimdışı oynatma
- **Ağ kaosu:** koşunun son bölümünde sunucu yanıtları bilerek bozuluyor (alan silme, tip değiştirme, 500/429, kesik gövde, gecikme, kopan bağlantı). Çökme, ona yol açan yanıta ve alana bağlanıyor (ADR 0033).
- **Çevrimdışı oynatma:** `--offline-mock` ile istekler önceki koşunun kaydından yanıtlanıyor. Cihaz testinde sunucu kapalıyken aynı ekranlara ve aynı yanıtlara ulaşıldı.
- Yolda bulunup düzeltilenler:
  - Kısa koşuda kaos bölümü ~25 sn sürüyor, uygulama bir kez yeniden açılıyordu. Bölüm artık en az 60 sn (koşunun en çok beşte biri); iki denemeden biri yeniden açma.
  - Girişten sonra giden istekler açılışın sayılmıyordu; uygulama hiç yeniden açılmıyordu.
  - **A13'ten kalan kusur:** yarıda kopan TLS bağlantısı sertifika reddi sanılıyor, yanlış `NET-TLS-001` çıkabiliyordu.
  - **A8'den kalan kusur:** stres, düzenleyicinin düğmesi ekrandayken bilinen dolambaçlı yola sapıyordu. Pencerenin yeni bir hâlinde "geri" yolunu da bilmiyordu; aynı ekranda dönüyordu.

Kabul turları (GitHub Actions, 300 sn). Ölçüt, iki tohum grubunun her birinde: v0.1 matrisi ≥ %85 ve T12, en az 2/3 koşuda; negatif yok:

| Tur | v0.1 82 / 84 / 85 | v0.1 91 / 92 / 93 | T12 | Sonuç |
|---|---|---|---|---|
| 1 | %88, %88, %75 | %88, %88, %75 | 0/3 | **kaldı** (kaos bölümü çok kısa) |
| 2 | %62, %88, %75 | %88, %88, %88 | 6/6 | **kaldı** (gezinme kusuru; bir koşuda yanlış `NET-TLS-001`) |
| 3 | %62, %88, %88 | %88, %88, %88 | 6/6 | geçti |
| 4 | %88, %88, %75 | %88, %88, %88 | 6/6 | geçti (son hâl) |

- 1. turda T12 yalnızca ilk grupta denendi. X13 2. turda 3/6, 3. turda 2/6, 4. turda 1/6 koşuda bulundu; cihaz testinde her seferinde bulunuyor.
- Kaos bölümü dışında bozulan yanıt yok (3. ve 4. tur, 12'şer koşu).
- Stresteki "geri" düzeltmesi 3. turdan sonra eklendi; 4. tur onu da içeriyor.

### A15 — Yetkilendirme testi ve kapsam koruması
- **Yetki testi:** yakalanan istekler ikinci bir kullanıcıyla ve kimliksiz olarak gerçek sunucuya yeniden gönderiliyor (ADR 0008). Varsayılan olarak kapalı; doldurulmuş kapsam dosyası ister.
- **Tek kapı:** aracın gönderdiği her istek adres, yöntem, sayı ve hız denetiminden geçiyor. Zorunlu negatif testler CI'da.
- **`aegis authz`:** bitmiş bir koşunun kaydından, cihazsız. `--dry-run` istek göndermez.
- Yolda bulunup düzeltilen: A'nın arada yenilenen token'ı ikinci kullanıcı sanılıp yanlış kritik bulgu çıkabilirdi. İkinci kullanıcının kimliği artık yalnızca tamamlanan girişten sonra kabul ediliyor.

Kabul turları (GitHub Actions, 300 sn). Ölçüt, iki tohum grubunun her birinde: T17 ve T18 birlikte ve v0.1 matrisi ≥ %85, en az 2/3 koşuda; negatif yok:

| Tur | v0.1 82 / 84 / 85 | v0.1 91 / 92 / 93 | T17 + T18 | T12 | Sonuç |
|---|---|---|---|---|---|
| 1 | %88, %88, %88 | %88, %75, %88 | 6/6 | 5/5 | A15 ölçütü geçti; tohum 84'ün kaos koşusu hiç başlamadı (emülatör imajı inerken bağlantı koptu) |
| 2 (son hâl, `3ef1638`) | %88, %88, %88 | %75, %88, %88 | 6/6 | 6/6 | geçti |

- On iki kabul koşusunda da `GET /notes` (token ister) "korunuyor" çıktı; maskeli dosyalarda ikinci kullanıcının parolası ya da açık Bearer token'ı bulunmadı.
- T04 (native çökme) iki turun on iki koşusunda da bulunmadı; A16.1'de çözüldü.

### A16.1 — Fuzz sözlüğü ve tanınmayan gönder düğmesi
- **Sözlük:** uygulamanın DEX karşılaştırmalarındaki ve native kütüphanelerindeki sabitler formlarda deneniyor (ADR 0034).
- **A7'den kalan kusur:** adı listede olmayan düğmeli formda ("Çalıştır") payload'lar yazılıyor ama gönderilmiyordu. Artık alanın altındaki en yakın düğmeye basılıyor.
- **A15'ten kalan kusur:** stresten kalan tek bir çökme kaydı ikinci kullanıcının girişini sessizce iptal ediyordu. Giriş bir kez daha deneniyor; yapılamazsa rapor nedenini yazıyor.

Kabul turları (GitHub Actions, 300 sn). Ölçüt, iki tohum grubunun her birinde en az 2/3 koşuda: T04, v0.1 matrisi ≥ %85, T17 + T18; negatif yok:

| Tur | T04 | v0.1 82 / 84 / 85 | v0.1 91 / 92 / 93 | T17 + T18 | T12 | Sonuç |
|---|---|---|---|---|---|---|
| 1 | 0/6 | %88, %88, %88 | %88, %88, %75 | 5/6 | 6/6 | **kaldı** (girdi yazıldı, gönderilmedi) |
| 2 (son hâl, `9f3fd43`) | 6/6 | %100, %88, %88 | %100, %100, %100 | 6/6 | 5/6 | geçti |

- T04 ilk kez kabul koşularında bulundu; v0.1 matrisi dört koşuda %100.
- T05 2. turda iki koşuda (84, 85), T12 bir koşuda (93) kaçtı; ikisi de 1. turda altı koşuda bulunmuştu. Nedenleri araştırılmadı.

### A16.3 — Docker
- Temiz GitHub makinesinden ilk rapora 406 sn (hedef 30 dk). `docker stop` sonrası rapor yazılıyor, çıkış kodu 130.
- Tam cihaz turu (49367109365): cihaz testleri 117 geçti, 2 atlandı; v0.1 matrisi %88, %88, %100 ve %100, %100, %100; T04, T12 ve T17 + T18 6/6; negatif yok.
- T05 iki koşuda (82, 84) kaçtı: 5 dakikada sızıntılı ekrana 1–3 kez gidildi, artış görülemedi. 15 dakikalık sürüm turunda üç koşuda da bulundu.

### A16.4 — Uzun koşu
Ölçüt (koşudan önce): en yüksek bellek < 1 GB; son yarıda büyüme saatte < 30 MB; kanıt kotası devreye giriyor ve aşılmıyor; ham ağ kaydı bölünüyor ve parça sınırı aşmıyor; günlükler < 20 MB. 2 saat, ağ kaosu açık (GitHub Actions):

| Tur | En yüksek bellek | Son yarıda büyüme | Kanıt (kota 10 MB) | Ham kayıt (sınır 15 MB) | Sonuç |
|---|---|---|---|---|---|
| 1 (49370073194) | 288 MB | 6,5 MB/saat | 7,3 MB, kota dolmadı | en büyük parça 11,9 MB (o turun sınırı 5 MB) | **kaldı** |
| 2 (son hâl, 49406795872) | 280,9 MB | 26,1 MB/saat | 9,8 MB, kota devreye girdi | 3 parça, en büyüğü 9,8 MB | geçti |

- 1. turdaki parça aşımı ürün hatasıydı (düzeltildi); kotanın dolmaması işin ayarından kaynaklanıyordu (ADR 0037).
- 2. turda son yarıdaki büyüme sınıra yakın ve 1. turun dört katı; kaynağı incelenmedi.

### A16.5 — Sürüm kabulü
Ölçüt (koşudan önce): T01–T18'in en az %85'i, 3 koşunun 2'sinde; negatif yok. 15 dk standard mod, ağ kaosu ve yetkilendirme birlikte (GitHub Actions):

| Tur | Tohum | T01–T18 | Aksiyon | Keşif hızı | En yüksek bellek (araç + proxy) |
|---|---|---|---|---|---|
| 1 (49370629484) | 1 | %100 | 676 | 0,79/sn | 227 MB |
| | 2 | %100 | 666 | 0,82/sn | 227 MB |
| | 3 | %94 (T17 yok) | 529 | 0,61/sn | 237 MB |
| 2 (son hâl, 49406801058) | 1 | %100 | 696 | 0,85/sn | 228 MB |
| | 2 | %100 | 569 | 0,69/sn | 236 MB |
| | 3 | %100 | 590 | 0,69/sn | 241 MB |

- **Sonuç: iki turda da geçti.** Negatif yok.
- 1. turda tohum 3'te T17 şu yüzden kaçtı: ikinci kullanıcının girişinde `am start -W` 60 sn yanıt vermedi ve giriş bir kez daha denenmedi. Çökmede yapılan ikinci deneme adb zaman aşımında yapılmıyordu. Düzeltme A16.4'te (`7af34ef`); 2. turda üç koşuda da T17 bulundu.
- Tam cihaz turu (49424413264, A16.4 birleştikten sonra): cihaz testleri 117 geçti, 2 atlandı; v0.1 matrisi %100, %100, %100 ve %88, %100, %100 (tohum 91: T01 yok); T04, T12 ve T17 + T18 6/6; Docker işi geçti; negatif yok.
- TDD-2 §17 bütçesinde tek aşım keşif hızı: hedef ≥ 1 aksiyon/sn, ölçülen 0,61–0,85. Ekran okuma, dokunma, ekran görüntüsü ve telemetri hedefin içinde.

### A17 — Gerçek uygulama turu
Ölçütler 1. turdan önce Doküman 4'te yazıldı. Her uygulama iki biçimde 600 sn koştu: `cevrimdisi` (ağ kapalı, bütün
fuzz açık) ve `cevrimici` (ağ açık, proxy yalnızca kaydeder, fuzz kapalı). 10 uygulamalık liste farklı arayüz
teknolojilerini kapsıyor; geniş tur aynı ölçütle 50 başka uygulamada koştu (GitHub Actions).

Yanlış pozitif oranı = yanlış / (gerçek + yanlış), `info` hariç; "örnek" her bulgu kaydını, "tekil" uygulama + kural
+ başlık birleşimini sayar. Belirsizler (uygulamanın niyeti bilinmeden karar verilemeyenler) orana girmez.

| Tur | Koşu | Kod | Koşu sayısı | Raporla biten | Gerçek / yanlış / belirsiz (örnek) | Yanlış pozitif (örnek / tekil) |
|---|---|---|---|---|---|---|
| 1 | 49440086442 | A16 sonrası | 10 × 2 | 20/20 | — | %40 |
| 2 | 49445832415 | ADR 0038 | 10 × 2 | 20/20 | — | %12 |
| Geniş | 49449872554 | ADR 0038 | 50 × 2 | 100/100 | 402 / 84 / 66 | %17 / %23 |
| 3 | 49552071719 | ADR 0039 (`415f62e`) | 10 × 2 | 20/20 | 116 / 3 / 42 | %2,5 / %3,0 |
| Geniş tekrar | 49552065159 | ADR 0039 (`415f62e`) | 50 × 2 | 100/100 | 405 / 1 / 71 | %0,2 / %0,4 |
| 4 | 49563201497 | ADR 0039 (`3997e6e`) | 10 × 2 | 20/20 | 117 / 1 / 44 | %0,8 / %1,5 |
| **Körlemesine** | 49579162499 | v1.0.1 adayı (`d947df7`) | 50 × 2 | 98/100 | 294 / 15 / 81 | **%4,9 / %5,6** |

25 Aralık 2026'da görülmemiş uygulamalarla iki, 26 Aralık'ta bir kör tur daha yapıldı. Oranlar tekil uygulama + kural üzerindendir, `info` hariç:

| Tur | Uygulama | Uyarı | Yanlış | Kesinleşmeyen | Yanlış oranı |
|---|---|---|---|---|---|
| 51706888674 | 49 | 46 | 7 | 6 | %15 |
| 51721076505 | 43 (3'ü denenemedi) | 28 | 2 | 0 | %7 |
| 51891151545 (yalnız uçak modu) | 47 (2'si denenemedi) | 22 | 2 | 1 | %9 |
| 52169180771 (yalnız uçak modu) | 46 (1'i denenemedi, 1'i yarıda kaldı) | 31 | 3 | 1 | %10 |
| 52187704734 (yalnız uçak modu) | 49 (1'i denenemedi) | 20 | 0 | 1 | %0–5 |

Son üç turda sayılan uyarılar koşu sırasında bulunanlardır; statik uyarılar sayılmadı. Dördüncü turdaki iki yanlış: yedeği geri yükledikten sonra
kendini bilerek yeniden başlatan uygulama (STAB-DEATH-001) ve nedenini açıkça yazan bir hata iletisi (UX-ERRDLG-001).
Denenemeyenlerin birinin başlatıcı simgesi yok, birinde emülatör koptu.

Beşinci tur 28 Aralık 2026'da bitti. Üç yanlış: uygulamanın kendi çökme ekranı (UX-ERRDLG-001, 2) ve sonradan duran bellek
artışı (PERF-MEM-001). Oran düzeltmelerden (ADR 0070) önce ölçüldü. Liste yalnız x86_64'te çalışan uygulamalardan seçildi, bu yüzden
önceki turlarla birebir karşılaştırılamaz.

Altıncı tur aynı ölçütlerle v1.5.1'de yapıldı. Tartışmalı tek uyarı, nedenini söylemeyen ama "yeniden dene" düğmesi olan bir hata
ekranı (UX-ERRDLG-001). Düşen oran ADR 0070'in kanıtı değildir: v1.5.0'ın hata ekranı ve bellek kuralları bu kayıtlarda aynı
uyarıları veriyor. İkinci çıkıştan sonra uygulamadan çıkışlar 418'den (beşinci tur) 4'e indi, ama uygulamalar farklı. Yedi
uygulamada beşten az ekran görüldü.

Yedi uygulamanın dördü ya az ekranlı ya da emülatörde olmayan donanımı istiyordu, üçünde neden araçtaydı (ADR 0071). Düzeltmeden
önceki ve sonraki kod aynı 12 uygulamada tohum 1 ile birer kez koştu (52193471641, 52201395494; Pitcher'ın son hâli 52205333854).
Görülen ekran: YtAlarm 2 → 53, Study Tracker 2 → 26, Pitcher 2 → 34, Etar 34 → 58, Exodus 28 → 23. Metni silen "×" düğmesine giden
gönderim 71'den 0'a indi. Önceki kodun görmediği dört gerçek çökme bulundu (Hex Viewer, Standard'da iki, Study Tracker). Uygulama
başına tek koşu olduğu için küçük farklar rastlantı olabilir. AnDraw'da seçiciden hâlâ dosya seçilemiyor, nedeni incelenmedi.

- **Sonuç: 3. turdan itibaren bütün ölçütler geçti.** Sağlamlık 20/20 (geniş turda 100/100), etik denetim temiz
  (çevrimiçi koşularda fuzz yükü ve bileşen vakası yok, çevrimdışı koşularda ağ akışı yok), ağaç veren her uygulamada
  ≥ 5 ekran.
- Son turlarda kalan üç yanlışın üçü de düzeltildi: başlatıcının ANR diyaloğu (3. tur), androguard'ın alan biçimi
  yüzünden tanınmayan Cordova debug kapısı (geniş tekrar), etkisi bilinen aksiyonu tekrar seçmeyen keşfin ürettiği
  donukluk (3. ve 4. tur). Son ikisi bu turlardan sonra yazıldı; 4 turun kayıtları üzerinde simüle edildi, yeni bir
  cihaz turuyla ölçülmedi.
- Belirsizlerin çoğu statik kurallardan: SQL birleştirme (CODE-011), dışa açık provider (STATIC-AND-007/008),
  WebView dosya erişimi (CODE-004/007). Kodun kullanıcı girdisine açık olup olmadığı uygulamayı bilmeden
  anlaşılamıyor.
- Geniş tekrarda gerçek sayılan bulgular arasında 23 uygulamada kalıcı Activity sızıntısı (kapatılan Activity GC'den
  sonra süreç bitene kadar bellekte; tanım gereği sızıntı, yığın dökümüyle doğrulanmadı), 8 uygulamada çökme, 9
  uygulamada dışarıdan tetiklenen bileşen çökmesi var. Üçüncü taraf uygulamaların bulguları burada yalnızca sayı olarak
  yazılıyor.
- **Körlemesine tur:** önceki iki listede olmayan, mekanik seçilmiş 50 uygulama (`scripts/ci/gercek/kor.yaml`).
  Koşudan önce incelenmedi ve sonuçlar düzeltme yapılmadan ölçüldü; aracın görmediği uygulamalardaki gerçek oranı
  budur. Önceki turlar düzeltmelerin yapıldığı uygulamalarda ölçülmüştü; ilk geniş tur (%17) karşılaştırma için
  aynı türden bir ölçümdü.
  - Yanlış pozitif %4,9 (tekil %5,6): ölçüt geçti. Yanlışların kaynağı: sistemin açtığı canlı duvar kâğıdı ayar
    ekranı (STATIC-AND-004-SENSITIVE, 6), sistemin bağlandığı hesap ve senkronizasyon servisleri (STATIC-AND-005, 4),
    tarayıcının adres açması (DL-REDIR-001, 2), sistemin boştaki süreçleri öldürmesi (STAB-DEATH-001, 1), keşfin
    tarayıcıya yazdığı adres (NET-CLEAR-001, 1), uygulamanın kendi log ekranı (UX-ERRDLG-001, 1).
  - Sağlamlık 98/100, ölçüt geçmedi: başlatıcı simgesi olmayan bir uygulamada (yalnızca hızlı ayar kutucuğu) araç
    keşfi başlatamayınca motor hatasıyla (çıkış 2) bitti; "keşfedilemez" olarak raporlanması gerekirdi.
  - Belirsiz oranı yüksek: bilgi dışı bulguların %21'i. Çoğu statik kurallar (provider, SQL, WebView, kriptografi).
  - Kapsam: ağaç veren 5 uygulama 5 ekranın altında kaldı (canlı duvar kâğıtları, tek ekranlı araçlar).
  - Ölçümden sonra 15 yanlışın kaynağı ve başlatıcısız uygulama düzeltildi (ADR 0039 karar 11). Kayıtlar üzerinde
    simülasyon: dinamik yanlışların hepsi düşüyor, önceki turlarda gerçek sayılan bulgu düşmüyor. Bu uygulamalarda
    yeniden ölçmek örneklem içi olur; sıradaki bağımsız ölçüm yeni bir körlemesine liste ister.
- Keşif hızı (bilgi): 4. turda medyan 0,81 aksiyon/sn (0,48–1,04), geniş tekrarda 0,73 (0,23–1,12), körlemesine
  turda 0,72 (0,18–0,97). Hedef ≥ 1.
- Değişiklikten sonra sürüm matrisi (49552078004, T01–T18, 3 tohum): %94, %100, %100, negatif yok; Activity sızıntısı
  (T05) yeni kuralla üç tohumda da bulundu. Cihaz takımı (49552083681): 117 geçti, 2 atlandı; kabul matrisi geçti.

## Test durumu

| Takım | Sonuç |
|---|---|
| Birim + entegrasyon (`pytest -m "not device and not e2e"`) | 1462 geçti, 1 atlandı — A17 (kapsam son olarak A16.2'de ölçüldü: %94) |
| Cihaz (`pytest -m device`) | A16.5 tam takım, GitHub Actions (API 34), 49424413264: 117 geçti, 2 atlandı (aynı ikisi).<br>A16.3 tam takım, GitHub Actions (API 34): 117 geçti, 2 atlandı (aynı ikisi).<br>A16.1 tam takım, GitHub Actions (API 34), iki turda da: 117 geçti, 2 atlandı (aynı ikisi).<br>A15 tam takım, GitHub Actions (API 34), iki turda da: 117 geçti, 2 atlandı (snapshot, ADR 0020; WireGuard).<br>A14 tam takım, GitHub Actions (API 34), 3. kabul turu: 116 geçti, 2 atlandı (snapshot, ADR 0020; WireGuard).<br>A13.4 tam takım, GitHub Actions (API 34): 114 geçti, 2 atlandı (snapshot, ADR 0020; WireGuard). `test_crash_and_password_log_get_real_evidence` iki GitHub turunda düştü: giriş ekranı çizilmeden bakılınca giriş atlanıyordu, düzeltildi.<br>A13.4 tam takım, yerel, soğuk başlatılmış emülatörde: 114 geçti, 1 atlandı (snapshot), 1 düştü. Düşen test performans bütçesi (0,506 sn, sınır 0,5 sn); GitHub'daki iki turda geçti.<br>A13.3 tam takım, soğuk başlatılmış emülatörde: 113 geçti, 1 atlandı (snapshot, ADR 0020) — aegis34 (API 34), AegisTarget 0.0.9.<br>A13.2 tam takım: 111 geçti, 1 atlandı (snapshot, ADR 0020), 1 düştü — aegis34 (API 34), AegisTarget 0.0.8. Düşen test performans bütçesi (0,545 sn, sınır 0,5 sn); emülatör uzun süredir açıktı, soğuk başlatınca geçti.<br>A12.3 sonrası tam takım, soğuk başlatılmış emülatörde: 104 geçti, 1 atlandı (snapshot, ADR 0020) — aegis34 (API 34), AegisTarget 0.0.7.<br>A11 sonrası tam takım, yeni açılmış emülatörde: 45 geçti, 1 atlandı (snapshot, ADR 0020) — aegis34 (API 34), AegisTarget 0.0.5. Uzun süre açık emülatörde koşulan ilk turda iki test düştü:<br>• Performans bütçesi: 0,511 sn, sınır 0,5 sn (bilinen sınır durumu).<br>• T16 geri yükleme testi: son görevlerden dönüşte yeni süreç, am_proc_start satırları sayılarak aranıyordu; dolu events tamponunda sayı değişmiyordu. PID ile tanıyacak şekilde düzeltildi, birim testi eklendi. |
| Sözleşme testleri | fake ve Android sürücüsü aynı testleri geçiyor |

## Cihazda öğrenilenler

- EditText metni varsayılan olarak 5000 karakterde kesiyor (API 34). AegisTarget'ta ilgili alanlara açıkça `maxLength="20000"` verildi; araç kesilmeyi raporda gösteriyor.
- Yatay modda klavye tam ekran açılınca "odaklı alan" uygulamanın değil klavyenin alanı oluyor. Metin bu yüzden doğrudan hedef alana yazılıyor.
- Döndürme ayarları araç dışında da değişebiliyor. Guard bu anahtarları her koşunun başında kaydediyor.
- İlk çökmede diyalog çıkmıyor, uygulama doğrudan kapanıyor; diyalog tekrarlayan çökmelerde görünüyor.
- Native `am_crash` kaydında PID alanı uygulamanın değil `system_server`'ın PID'i; eşleştirme süreç adıyla yapılıyor.
- API 30'da `am_crash` 8 alanlı (API 34'te 9), exit-info her alanı ayrı satıra yazıyor ve `subreason` içermiyor.
- API 30'da klavye kapandıktan sonra da `mIsInputViewShown=true` kalıyor; klavye durumu `mInputShown`'dan okunuyor.
- Cihaz ya da uygulama yataydayken UI dökümündeki koordinatlar döndürülmüş ekrana göre; boyut her dökümde `rotation` değerine göre çevriliyor.
- Yatayda çöken uygulama yeniden başlatılınca Android `user_rotation` ayarını kendisi yataya çeviriyor (API 34; düz `adb` ile de oluyor). Sürücü her başlatmadan sonra yönü denetliyor.
- CA deposunun yeri sürüme göre değişiyor: API 34'te `/apex/com.android.conscrypt/cacerts`, API 30'da `/system/etc/security/cacerts`. `am_proc_start` olayı uygulamanın ilk kodundan ~60 ms önce geliyor; CA bu arada bağlanıyor.
- Cihazda başlatılan kabuk betiği, onu başlatan adb bağlantısı kapanınca ölmüyor; süreç kimliğiyle kapatılıyor.
- Yeniden kurulan uygulamanın uid'si değişiyor, açık VPN eski uid'yi kapsamayı sürdürüyor.
- WireGuard istemcisi açıkken durdurulduysa sonraki açılışta tüneli kendisi açıyor. VPN izin penceresi geri tuşunu yok sayıyor ve istemci durdurulunca kapanmıyor.
- Uzun süre açık kalan emülatör yavaşlıyor (dokunma + bekleme 0,55 sn'ye çıktı); temiz açılışta bütçe içinde. Geliştirme bilgisayarında (Windows, WHPX) tam cihaz takımından sonra 1,6–3,3 kat yavaşlama ölçüldü; GitHub'ın Linux makinelerinde (KVM) aynı takımdan sonra görülmedi. Nedeni bulunamadı.
- uiautomator2'nin kendi süreci her metin girişinde `UiObject2: Setting text to '<değer>'` logluyor. Bu aracın kendi logu; sızıntı sayılmıyor (aksi halde her girdi PRIV-LOG-003 olurdu).
- Son görevler ekranı başlatıcının (launcher) içinde, bu yüzden ön plandaki pencereye bakarak geri dönüşün olup olmadığı anlaşılamıyor. Geri yüklenen süreç de ~1,4 sn içinde çökebiliyor. Bu nedenle dönüşün başarısı `am_proc_start` kaydıyla doğrulanıyor.
- u2 ile bir dokunuş emülatörde ~150–170 ms sürüyor. Rapid tap'te 30 ms hedef tutturulamıyor; gerçekleşen ortalama ~165 ms. Rapor bunu sınırlama olarak gösteriyor.
- Fuzz döngüsü aynı forma art arda gönderim yaptığında uygulamanın diske yazdığı değer bir sonraki denemede eziliyor; bu yüzden bekleyen depolama taraması bir sonraki dokunuştan önce yapılıyor.

- `am start` ile başlatılan Activity zaten en üstteyse yeni örnek açılmıyor, intent çalışan örneğe iletiliyor; deneme hiçbir şeyi sınamıyor. Bileşenler bu yüzden `MULTIPLE_TASK` bayrağıyla başlatılıyor.
- `am start -W` art arda çökmelerden sonra 10 sn bekleyebiliyor; bileşen fazında kullanılmıyor.

- Uygulama dış bir adres açtığında sistem bunu `ActivityTaskManager: START … dat=https://<host>/... from uid N` diye yazıyor; adresin yolu gizli, host açık. Açan uygulama `uid` ile ayırt ediliyor (tarayıcı aynı adresi kendi içinde bir kez daha başlatıyor).
- WebView yüklenemeyen sayfada adresi ve `net::ERR_…` kodunu UI ağacında gösteriyor (çoğunlukla 0,6 sn içinde; süreçteki ilk WebView'de 1,7 sn'de hâlâ boş olabiliyor). Uygulama içi yönlendirme bu metinle kanıtlanıyor; web görünümü ekrandayken 3 sn'ye kadar yeniden bakılıyor.

- Uygulama arka plandayken `am startservice` reddediliyor; 10 sn'lik geçici izin (`cmd deviceidle tempwhitelist`) ön plandaki bir çağıranı taklit ediyor. `am start-foreground-service` kullanılmıyor: `startForeground()` çağırmayan her servisi sistem öldürüyor, çökmeyi araç üretmiş oluyor.
- Çöken servisi sistem 1 sn sonra yeniden başlatıyor. `am stopservice` bu yarışı bazen kaybediyor, `am force-stop` kaybetmiyor.
- Provider'ın istisnası çağırana dönüyor, uygulama çökmüyor. `content` komutu ~1 sn sürüyor.
- Emülatörde arada bir tek bir adb komutu takılıyor (`pidof`, `settings get`, `dumpsys input_method`); ikinci deneme hemen dönüyor. Salt okunur sorgular bu yüzden bir kez yineleniyor.
- Uzun süren bir test oturumundan sonra yalnızca cihazı yeniden başlatmak yetmeyebiliyor; emülatör sürecini kapatıp açmak yavaşlamayı gideriyor.

## Bilinen sınırlamalar

- `DL-REDIR-001`, kendi hata sayfasını gösteren WebView'leri ve arka plandaki istekleri göremez (ağ yakalama, A13).
- Bileşen fazı 5 dakikalık koşuda 16–17 vaka deneyebiliyor (AegisTarget'ta planlanan 220). Daha fazlası için süreyi ya da `platform.android.components.budget_ratio`'yu artırın; denenmeyen vaka sayısı raporda yazıyor.
- Servise bağlanma (`bindService`), Parcelable extra'lar, provider'a yazma ve izinle korunan bileşenler denenmiyor.
- ANR ana thread stack'i okunmuyor (root gerektiriyor); ANR parmak izi sebep + Activity adıyla kuruluyor.
- `unvisited_first`'ün üstünlüğü tohuma bağlı: seed 13'te fark yalnızca +%10 (11'e 10). Ortalama eşiği geçiyor ama payı küçük.
- Anahtarların açık/kapalı durumu L1 ekran kimliğine girmiyor (tasarım gereği L3'te). Bu yüzden anahtarın konumu yeni bir ekran sayılmıyor; X01 gibi sıra bağımlı hatalar rastlantıyla bulunuyor (240 sn'lik seed 7 koşusu kaçırdı).
- Snapshot ile sıfırlama varsayılan olarak kapalı (WHPX'te yükleme emülatörü çökertti, ADR 0020).
- `.xapk` içindeki OBB verisi kurulmuyor; `.aab` için bundletool'u kullanıcı kuruyor (ADR 0053).
- 5 dakikalık standard koşuda fuzz fazı (~105 sn) form başına payload planının ancak bir kısmını bitiriyor (seed 11'de 38 vaka yapıldı, 22 kaldı); 10.000 karakterlik girdi her koşuda denenmiyor.
- Fuzzer giriş ekranını setup flow yüzünden nadiren görüyor; T07/T08 standard koşuda setup flow sırrıyla bulunuyor (fuzz canary'siyle yolu cihaz testi doğruluyor).
- Prompt injection şablonları yüklü, ama yanıtta canary arayan oracle ağ katmanıyla (A13+) gelecek.
- Hızlı dokunmanın aralığı Android 12 ve sonrasında yaklaşık 0,1 sn, Android 11'de daha uzun (hedef 30 ms); daha dar
  zamanlama gerektiren yarış hataları kaçabilir.
- Son görevlerden dönüş, görev kartının ekranın ortasında durduğu başlatıcılarda çalışıyor; diğerlerinde başlatıcı yoluyla açılıyor ve bu rapora `launcher_fallback` olarak yazılıyor.
- Activity sızıntısı (PERF-MEM-002) ancak keşif sızıntılı ekrana aynı süreç ömrü içinde en az iki kez girerse bulunuyor. Çökmesi bol uygulamada süreç sık yeniden başladığı için bu tohuma bağlı (A9 kabulünde 4 koşunun 3'ünde bulundu). Zorunlu GC yalnızca debuggable APK'da; release APK'da sayı gürültülü kalıyor.
- Aynı ekran kimliğini taşıyan sayfalı ekranlarda (ör. tanıtım sihirbazı) keşif, ekran sınırı (40 eylem) dolana kadar
  aynı sayfalarda dolaşabiliyor; sınır dolunca ilerleten düğmeyi seçip çıkıyor (ADR 0039 eki).
- Donuk ekran (`UX-STUCK-001`) yalnızca koşu boyunca hiçbir aksiyona tepki vermemiş ekranda aranıyor: önce çalışıp
  sonra UI ağacı değişmeden donan ekran bulunmuyor.
- Kalıcı Activity sızıntısı sayıyla gösteriliyor; hangi referansın tuttuğu (yığın dökümü) raporda yok.
- Belirli bir girdiyle tetiklenen hata, girdi uygulama paketinde düz metin durmuyorsa (şifreli, parçalı, sunucudan gelen) bulunmuyor (ADR 0034).
- "Yeni kullanıcı belgelerle 30 dakikada ilk raporu alabiliyor" kriteri henüz bir başkasıyla denenmedi.
- Replay en iyi çabadır: zamanlamaya bağlı hatalar her denemede çıkmayabilir (`--attempts` oranı gösterir). `clear_data` ile silinmeyen durum (harici depolama, sunucu) özgün koşudan farklı olabilir.
- `diff`'te "kapanan", yalnızca "yeni koşuda görülmedi" demek; hedefli bir replay'le tam koşu karşılaştırılırsa replay'in denemediği bulgular da kapanan görünür. Activity sızıntısının parmak izi pencere adını içeriyor: aynı sızıntı başka pencerede yakalanırsa "kapanan + yeni" görünür.
- Statik kod kuralları sabit argümanı aynı metotta geriye doğru izliyor, dallanmayı izlemiyor: `setJavaScriptEnabled(flag)` gibi değişkenle verilen değerler kaçar. `static.ignore_packages` listesinde olmayan kütüphanelerin kodu da bulgu üretebilir (çoğu POSSIBLE güvende).
- `PRIV-3P-001`, kapsam dosyası yoksa yalnızca bilinen analitik ve reklam adreslerinde aranıyor. WebSocket iletileri ve ham TCP kaydedilmiyor.
- mitmproxy'nin istediği tornado sürümünde bilinen açıklar var. Depodaki kilit yamalı sürümü zorluyor, ama `pip` ile kuranlarda zorlama geçerli değil (araç tornado'yu çalıştırmıyor).
