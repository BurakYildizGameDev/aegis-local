# Yapılanlar

AegisLocal'ın Android sürümünde bugüne kadar tamamlanan işler. Plan: [Doküman 4 — Android yol haritası](tdd/4_AegisLocal_Yol_Haritasi_Android.md).
Her faz tek bir PR olarak `main`'e birleşti. Ayrıntılı değişiklik listesi için [CHANGELOG](../CHANGELOG.md).

Son güncelleme: 9 Aralık 2026 (A-Faz 4 sonrası).

## Durum özeti

| Faz | Konu | PR | Durum |
|---|---|---|---|
| A0 | Ortam, depo iskeleti, ADR'ler | #1 | birleşti |
| A1 | Çekirdek sözleşmeler (modeller, olay günlüğü, yapılandırma, kapsam, maskeleme) | #2 | birleşti |
| A2 | Motor iskeleti ve sahte (fake) sürücü | #3 | birleşti |
| A3 | ADB katmanı, emülatör, cihaz ayarı guard'ı, APK kurulumu, `doctor` | #4 | birleşti |
| A4 | UI ağacı, girdi, sistem diyalogları, `AndroidDriver`, AegisTarget v1 | #5 | birleşti |
| A5 | Çökme/ANR olayları, bellek ve CPU, ilgili oracle'lar | — | sırada |

## Şu an çalışanlar

```bash
aegis doctor --platform android          # ortam tanısı: adb, hızlandırma, AVD'ler, cihaz, API
aegis devices                            # bağlı cihazlar ve AVD'ler
aegis run --platform fake --artifact tests/fixtures/fake_apps/notes.yaml --duration 60
aegis run --platform android --artifact <apk> --duration 120 --mode quick --avd aegis34
aegis doctor --check-clean <koşu_dizini>  # cihaz ayarları koşu öncesiyle aynı mı?
aegis doctor --restore <koşu_dizini>      # yarım kalan koşunun cihaz ayarlarını geri al
aegis schema export --check              # report/events/config şemaları güncel mi?
```

Bir koşu `reports/<paket>_<zaman>/` altına `run.json`, `events.jsonl`, `report.json`, `findings.json`
ve gerekiyorsa `device_state_guard.json` yazar.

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

## Test durumu

| Takım | Sonuç |
|---|---|
| Birim + entegrasyon (`pytest -m "not device and not e2e"`) | 446 geçti, kapsam %96 |
| Cihaz (`pytest -m device`, aegis34) | 33 geçti |
| Sözleşme testleri | fake ve Android sürücüsü aynı testleri geçiyor |

## Cihazda öğrenilenler

- EditText metni varsayılan olarak 5000 karakterde kesiyor (API 34). AegisTarget'ta ilgili alanlara açıkça `maxLength="20000"` verildi; araç kesilmeyi raporda gösteriyor.
- Yatay modda klavye tam ekran açılınca "odaklı alan" uygulamanın değil klavyenin alanı oluyor. Metin bu yüzden doğrudan hedef alana yazılıyor.
- Döndürme ayarları araç dışında da değişebiliyor. Guard bu anahtarları her koşunun başında kaydediyor.
- İlk çökmede diyalog çıkmıyor, uygulama doğrudan kapanıyor; diyalog tekrarlayan çökmelerde görünüyor.

## Bilinen sınırlamalar

- Çökme/ANR olayları, bellek ve CPU ölçümü A5'te gelecek. O zamana kadar Android koşuları çökme bulgusu üretmiyor; rastgele keşfin tetiklediği T03 yalnızca logcat'te görünüyor.
- Varsayılan keşif stratejisi `unvisited_first` A6'da gelecek; şimdilik `random_walk` kullanılıyor (uyarıyla).
- Ekran kimliği şimdilik basit (L1); uyarlamalı soyutlama A6'da.
- `.apks`/`.aab` tanınıyor ama kurulmuyor.
- Fuzz (A7), stres (A8) ve ağ yakalama (A13) henüz yok.
