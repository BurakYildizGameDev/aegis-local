# Değişiklik günlüğü

Biçim [Keep a Changelog](https://keepachangelog.com/tr/1.1.0/) ve
[Semantic Versioning](https://semver.org/lang/tr/) izler. Sürüm notu şablonu: Doküman 3, Ek B.

## [Unreleased]

### Eklendi
- **A-Faz 3 — ADB Katmanı, Emülatör, Cihaz Hazırlığı (Guard) ve Kurulum**
  - `drivers/android/adb.py`: argüman listesiyle çalışan `AdbClient` (`run`/`shell`/`exec_out`/
    `popen_stream`); cihaz tarafındaki her argüman `shlex.quote` ile tırnaklanır; hatalar
    `DeviceUnavailable` / `DriverTimeout` / `InstallFailed(code)` olarak sınıflandırılır; `reconnect()`,
    `list_devices()`, `adb version` ayrıştırma.
  - `drivers/android/sdk.py`: SDK arama sırası `ANDROID_HOME` → `ANDROID_SDK_ROOT` → `C:ndroid-sdk` →
    `~/Android/Sdk` → `%LOCALAPPDATA%\Android\Sdk` → `PATH`.
  - `drivers/android/emulator.py`: `start_avd` (aynı AVD açıksa ona bağlanır, `owned=False`; boş port
    seçer; `-no-snapshot-save` ile AVD'nin açılış durumu kirlenmez), 4 koşullu `wait_boot`, snapshot
    kaydet/yükle/listele, yalnızca aracın başlattığı emülatörü kapatan `kill`, `-accel-check`.
  - `drivers/android/device_state.py`: `DeviceStateGuard` (girdi değişiklikten önce diske yazılır + fsync;
    ters sırayla geri yükleme, hata olsa da devam; `http_proxy` için `:0`; `is_clean`), `prepare_device`.
  - `drivers/android/install.py`: girdi tipi tespiti, androguard ile APK meta verisi (ABI'ler dâhil),
    `check_compat` (minSdk blocker, ABI uyarı, debuggable bilgi), `-t`/`-d` ile yeniden denemeli kurulum,
    farklı imzalı kurulu paket yalnızca `allow_uninstall_existing: true` ise kaldırılır; `verify_installed`
    (`pm path` + `versionCode`), `uninstall`.
  - `aegis devices`; `aegis doctor --platform android` (adb sürümü, hızlandırma, AVD'ler, cihaz durumu,
    API seviyesi, geri yüklenmemiş guard'lar — her biri için düzeltme ipucu), `--restore <run_dir>`,
    `--check-clean <run_dir>`.
  - Cihaz testleri (`-m device`): zararlı payload listesi gerçek cihaz kabuğunda literal kalıyor; guard
    ile ayar değiştir → geri yükle → temiz; çökme simülasyonu sonrası `aegis doctor --restore`;
    AegisTarget kurulumu + doğrulama.
- **A-Faz 2 — Motor İskeleti ve Fake Sürücü**
  - `drivers/fake`: YAML sahte uygulama modeli (ekranlar, geçişler, `tap`/`input`/`rapid_tap`/`rotate`/
    `background`/`visit_count_gt`/`launch` tetikleyicili enjekte hatalar, bellek eğrisi, sızıntı) ve
    deterministik `FakeDriver` (sanal saat, sıralı PID, modelden türetilen stack trace'ler).
  - `tests/fixtures/fake_apps/notes.yaml`: AegisTarget'ın sahte ikizi (T01, T02, T03, T05, T06 benzeri).
  - Motor: durum makinesi (izinsiz geçiş hata verir), faz planı + bütçe, orkestratör (tek thread döngü,
    oracle dağıtımı, yeniden başlatma/ön plana getirme kurtarması, Ctrl+C 1/2/3 davranışı, her koşulda
    teardown), bulgu yöneticisi (parmak izi → tekilleştirme → şiddet tablosu), `random_walk` stratejisi.
  - `oracles/crash.py`: STAB-CRASH-001/002/003.
  - `reporting`: `events.jsonl`'dan `report.json` + `findings.json` (sınırlamalar listesiyle).
  - `aegis run --platform fake` (`--duration`, `--seed`, `--mode`, `--config`, `--out`, `--strategy`,
    `--fail-on`); sürücü sözleşme testleri (`tests/contract`).
  - Kabul: 60 sn'lik koşu < 0,5 sn'de bitiyor ve döndürme çökmesini buluyor; aynı tohumla `events.jsonl`
    bayt bayt aynı; 10 tekrarlanan çökme → 1 bulgu, `occurrences=10`.
- **A-Faz 1 — Çekirdek Sözleşmeler**
  - `core/`: modeller (`ActionResult.achieved`), bulgular (+ `FindingCandidate`), ipuçları, canary
    modelleri, `report.json` şeması; olay günlüğü (`EVENT_KINDS`, katı yazıcı / hoşgörülü okuyucu);
    hata hiyerarşisi + çıkış kodları; `Clock`/`FakeClock`; tohum türetme (`RunContext.rng`).
  - Katmanlı yapılandırma (`default_profile` < profil < `--config` < `AEGIS_<BÖLÜM>__<ANAHTAR>` < CLI),
    `${env:VAR}` çözümleme (değerler maskelenecek sır olarak işaretlenir), `config_sha256`,
    alan yolunu gösteren hata mesajları; LLM adresi yalnızca loopback.
  - `ScopeGuard` (joker, IP/CIDR, port, yasak liste önceliği, boş yetki beyanında aktif test yok),
    `Redactor` (idempotent), parmak izi normalizasyonu (`FINGERPRINT_VERSION = 1`), koşu dizini,
    ad → sınıf kaydı, şiddet tablosu yükleyici.
  - Arayüzler: `BaseDriver` (+ `watch_strings`), `Oracle` / `OracleContext` / `CanaryLookup`,
    `ExplorationStrategy`.
  - `config/`: `default_profile.yaml`, `profiles/{quick,standard,aggressive}.yaml`,
    `severity_rules.yaml`, `scope.example.yaml` (pakete gömülü).
  - `aegis schema export [--check]` → `docs/schemas/{report,events,config}.schema.json`; CI şemaların
    güncel olduğunu ve şema değiştiğinde bir ADR'nin de değiştiğini denetler; `core` kapsamı ≥ %90 kapısı.
  - ADR 0006, 0013, 0015, 0016, 0017.
  - A0/A1 gözden geçirmesi düzeltmeleri: maskeleme var olan maskelere dokunmuyor (idempotentlik),
    `run.phase_ratios` ve `permission_dialog_policy` katmanlar arasında bütün olarak değişiyor,
    ortam değişkenleri YAML 1.1 ile yorumlanmıyor (`no`, `0123` metin kalır), skaler bölüm
    `ConfigError` veriyor, joker desende sondaki nokta, olay okuyucu akışlı ve satır numaralı hata
    veriyor, parmak izinde `Suppressed:` blokları yok sayılıyor; K3/K6 kırmızı çizgileri genişledi.
- **A-Faz 0 — Ortam, Depo ve Kararlar**
  - Python proje iskeleti (`src/aegis`, TDD-2 §4.1 paket yapısı), `aegis --version`.
  - Kalite kapıları: ruff, mypy `--strict`, pytest (+ timeout, coverage), import-linter
    (13 sözleşme: §5 katman sınırları, K8 HTTP istemcileri, K9 dış kütüphane adaptörleri),
    pre-commit, pip-audit.
  - `tests/unit/test_red_lines.py`: Doküman 4 Ek B kırmızı çizgilerinin otomatik denetimi.
  - CI: Ubuntu × Python 3.12/3.13 + Windows × 3.12.
  - ADR 0001–0005 ve 0014; ADR şablonu ve dizini.
  - `docs/dev-setup-android.md` ve `scripts/setup-android-sdk.ps1` (Windows SDK/AVD kurulumu).
  - AegisTarget (Android) ve backend (FastAPI) iskeletleri; `expected_findings.yaml` (T01–T18, `planned`).
  - `LICENSE` (MIT).
  - Kurulum betiği mevcut SDK'yı bulur, yalnızca eksik paketleri kurar ve diskte doğrular; yeni Android CLI
    (`android sdk`, `--no-metrics`) ve klasik sdkmanager ile çalışır; `-AcceptLicenses`.

### Değişti (cihaz doğrulamasından)
- AegisTarget `compileSdk` 36 → **37.2**: Compose BOM 2026.12.00 kütüphaneleri 37.1+ şart koşuyor
  (`checkDebugAarMetadata`). `targetSdk 34` ve `minSdk 26` değişmedi.
- Belgeler: cmdline-tools 17093898+ ile `sdkmanager` kullanımdan kalktı (Android CLI'ye yönlendiriyor,
  Windows'ta `;` içeren paket adlarını bölüyor ve yine 0 dönüyor; CLI metrikleri varsayılan açık).

### Değişti
- Tasarım dokümanları `docs/tdd/` altına taşındı ve **v2.1 araştırma revizyonu** uygulandı:
  Python ≥ 3.12, paylaşılan modeller `core`'da, `EVENT_KINDS` + `technical` olay türü,
  `ActionResult.achieved`, `BaseDriver.watch_strings`, uiautomator2 3.x farkları,
  opsiyonel `aegis36` AVD, Windows host notları.

### Şema
- SCHEMA_VERSION: 1.0 · FINGERPRINT_VERSION: 1 · olay biçimi v1 · yapılandırma şeması 1
- Statik kurallarda alt kimlikler: `STATIC-AND-004-SENSITIVE`, `STATIC-AND-NSC-004-EXPIRED` (ADR 0006).

### Tespit matrisi
- Android: 0/18 (henüz hata enjekte edilmedi)
