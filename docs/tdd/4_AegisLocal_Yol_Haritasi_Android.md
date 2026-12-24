# AegisLocal — Faz Faz Geliştirme Planı (Android Sürümü)

| Alan | Değer |
|---|---|
| **Doküman** | 4 — Android yol haritası (Windows: Doküman 5) |
| **Sürüm** | 2.1 (araştırma revizyonu) |
| **Tarih** | 9 Aralık 2026 (v2.0: 8 Aralık 2026) |
| **Dayandığı tasarım** | Doküman 2: Android TDD (atıflar "TDD-2 §6.7" biçimindedir) |
| **Hedef** | Android v1.0: APK için statik + keşif + fuzz + stres + bileşen fuzz + ağ + kaos + IDOR + CI |
| **Teslim biçimi** | Her faz = bir PR (`phase/aN-...` dalı → `main`) |

> **Sürüm 2.1 (9 Aralık 2026) — araştırma revizyonu.** Bağımlılık ve platform varsayımları güncel sürümlerle karşılaştırıldı. Değişenler:
> 1. **Python alt sınırı 3.12.** mitmproxy 11.1'den beri `requires-python >=3.12`; 3.11'de `network` ekstrası kurulamıyordu. CI matrisi 3.12/3.13 (+ Windows).
> 2. **Katmanlar arası paylaşılan modeller `core`'a taşındı (ADR 0015):** `FindingCandidate` → `core/findings.py`, `RunEvent` → `core/events.py`, `DynamicHints`/`ComponentHint`/`IntentFilterHint` → `core/hints.py`. Eski yerleşim kendi import kurallarını çiğniyordu (`static → oracles`, `engine → static` yasak).
> 3. **Olay türleri (ADR 0016):** `RunEvent.kind` kapalı `Literal` yerine `EVENT_KINDS` kaydı; aracın kendi durum olayları için `technical` türü (`data.name`: `log_stream_restarted`, `ui_dump_failed`, `proxy_died`, `tls_failed_client`…) ve `finding_minimized` eklendi.
> 4. **`ActionResult.achieved`** alanı eklendi: RAPID_TAP'in gerçekleşen aralıkları sürücüden motora ancak bu yolla taşınabilir.
> 5. **`BaseDriver.watch_strings()`** eklendi (ADR 0017): canary eşlemesi sürücü içinde yapılır, sürücü motora bağımlı olmaz, RPC'ye uygundur.
> 6. **uiautomator2 3.x:** FastInputIME/`set_fastinput_ime` kullanımdan kalktı (`set_input_ime`), atx-agent kaldırıldı, `current_app` yerine `app_current`.
> 7. **Android API seviyeleri:** Google Play 31 Ağustos 2026'dan beri targetSdk 36 istiyor. Birincil test imajı API 34 olarak kalır; `aegis36` opsiyonel AVD eklendi; `STATIC-AND-011` eşiği yapılandırmadan okunur.
> 8. **Windows host:** WHPX (AEHD alternatif, Hyper-V kapalıyken), `gradlew.bat`, `multiprocessing` `spawn` notları.

---

## 0. Bu Planı Nasıl Kullanmalı

### 0.1 Genel bakış

**17 faz (A0 – A16), 4 kilometre taşı.** Bu plan yalnızca Android sürümünü kapsar; ama çekirdek (A1–A2) **platformdan bağımsız** kurulur, böylece Windows/iOS sonradan (Doküman 3, Faz 15+) motor değişmeden eklenir.

| Kilometre taşı | Fazlar | Sonuç | Tahmini süre* |
|---|---|---|---|
| **M0 — Temel** | A0–A2 | Cihazsız çalışan motor | 2–3 hafta |
| **M1 — Cihaza dokun** | A3–A5 | Emülatörde kurulum, UI, aksiyon, çökme yakalama | 3–4 hafta |
| **M2 — v0.1 MVP** | A6–A9 | Keşif, fuzz, canary, stres, HTML rapor | 4–5 hafta |
| **M3 — v1.0** | A10–A16 | Replay, statik, bileşen fuzz, ağ, kaos, IDOR, CI | 8–10 hafta |

\* Tek geliştirici + Claude, haftada ~20–25 saat; kaba tahmin, taahhüt değil.

### 0.2 Doküman 3 ile eşleme

| Android fazı (bu doküman) | Tam proje fazı (Doküman 3) |
|---|---|
| A0 | Faz 0 (+ Android SDK/AVD kurulumu) |
| A1 | Faz 1 |
| A2 | Faz 2 |
| A3, A4 | Faz 3 |
| A5 | Faz 4 |
| A6 | Faz 5 |
| A7 | Faz 6 |
| A8 | Faz 7 |
| A9 | Faz 8 → v0.1 |
| A10 | Faz 9 |
| A11, A12 | Faz 10 |
| A13 | Faz 11 |
| A14 | Faz 12 |
| A15 | Faz 13 |
| A16 | Faz 14 → v1.0 |

### 0.3 Bağımlılık grafiği

```text
A0 ─► A1 ─► A2 ─► A3 ─► A4 ─► A5 ─► A6 ─► A7 ─► A8 ─► A9 (v0.1)
                                                        │
                       ┌───────────────┬────────────────┼────────────────┐
                       ▼               ▼                ▼                │
                      A10            A11 ─► A12        A13 ─► A14        │
                     (replay)       (statik) (bileşen) (ağ)   (kaos)     │
                       │               │       │        │      │         │
                       │               │       │        └─► A15 (IDOR)   │
                       └───────────────┴───────┴────────────┴──► A16 (v1.0)
```

### 0.4 Ortak "Tamamlandı" tanımı

Her faz kendi kabul kriterlerine ek olarak:

1. `ruff`, `mypy` (core/engine/drivers.base strict), `import-linter` temiz.
2. Birim testleri yeşil; yeni ayrıştırıcıların fixture dosyaları `tests/fixtures/android/` altında.
3. Önceki fazların tespit testleri hâlâ geçiyor.
4. Sözleşme değişikliği varsa ADR + `SCHEMA_VERSION`.
5. `CHANGELOG.md` ve `default_profile.yaml` (yorumlu) güncel.
6. **Cihaz temizliği:** Fazın cihaz testi sonrası `aegis doctor --platform android --check-clean` guard'daki tüm ayarların orijinal olduğunu doğruluyor (A3'ten itibaren).

### 0.5 Altın kurallar

| # | Kural |
|---|---|
| K1 | Motor/oracle/rapor kodunda `android`, `adb`, `logcat`, `Activity` geçmez; farklılıklar yetenek bayrağı ve `metadata` ile |
| K2 | Sürücü yalnızca Pydantic modeli alır/verir |
| K3 | Global rastgelelik/zaman/bekleme yok (`time.sleep` dahil; `RunContext.rng`, `Clock.now`/`Clock.sleep`) |
| K4 | Her şey `events.jsonl`'a; rapor oradan türetilir |
| K5 | Cihaz ayarı değiştirmeden önce guard'a yaz (fsync) |
| K6 | Oracle ve statik kurallar şiddet belirlemez (ADR 0006) |
| K7 | `adb shell`'e giden her değer `shlex.quote`'lu; `shell=True` yasak |
| K8 | Aktif ağ isteği yalnızca ScopeGuard'dan |
| K9 | uiautomator2 yalnızca `ui.py`/`input.py`'den; androguard yalnızca `static/android_apk.py` ve `install.py`'den; mitmproxy yalnızca `network/`'ten |
| K10 | Her yeni davranış önce Fake sürücü senaryosuyla, sonra cihazda |

### 0.6 Claude ile çalışma şablonu

```text
Bağlam: AegisLocal Android sürümü. Ekli: Doküman 2 (Android TDD) ve Doküman 4 (bu plan).
Şu an: A-Faz <N> — <başlık>. Önceki fazlar tamam; ilgili mevcut dosyalar: <liste/içerik>.
Görev: Bu fazın "Görevler" listesini dosya dosya uygula.
Kısıtlar: TDD-2 §5 sözleşmelerini değiştirme (gerekirse önce gerekçe + ADR taslağı);
K1–K10'a uy; her ayrıştırıcı için fixture + test; cihaz gerektiren testleri @pytest.mark.device ile işaretle.
Bitirirken: kabul kriterlerinin her birini nasıl doğruladığını göster; bilinen eksikleri listele.
```

---

## M0 — TEMEL

### A-Faz 0 — Ortam, Depo ve Kararlar

**Amaç:** Geliştirme ortamını (Python + Android SDK + emülatör) ve proje iskeletini kurmak.

**Görevler:**
- [x] Depo ve TDD-2 §4.1 dizin yapısı (boş paketler); tasarım dokümanları `docs/tdd/` altında.
- [x] `pyproject.toml` (TDD-2 §3.3 bağımlılık aralıkları, **Python ≥ 3.12**), `uv` kilidi, `.python-version`, konsol betiği `aegis` (`aegis --version`).
- [x] Kalite: `ruff`, `mypy`, `pytest`, `pytest-timeout`, `import-linter` (modül sınırları + K9 dış kütüphane sınırları), `pre-commit`.
- [x] Ek B kırmızı çizgilerinin otomatik kontrolü (`tests/unit/test_red_lines.py`): boş depoda yeşil, ileride ihlali yakalar.
- [x] CI: lint + type + import + unit; Ubuntu × Python 3.12/3.13 ve Windows × 3.12. Cihaz testleri bu aşamada CI'da yok.
- [x] Android SDK kurulumu belgesi (`docs/dev-setup-android.md`) + Windows kurulum betiği (`scripts/setup-android-sdk.ps1`): mevcut SDK tespiti, cmdline-tools, eksik paketler (`android sdk` / klasik `sdkmanager`, `--no-metrics`), `avdmanager create avd -n aegis34 ...` (TDD-2 §3.2), KVM/WHPX/HVF kontrolü, `emulator -accel-check`.
- [x] AVD standardı: `aegis34` (API 34 google_apis x86_64/arm64, 4 GB RAM, pixel_6, dil İngilizce — birincil), `aegis30` (API 30 — en düşük destek), `aegis36` (API 36 — opsiyonel, Play'in güncel zorunlu seviyesi).
- [x] ADR 0001–0005 + **ADR 0014** (Android CA stratejisi: debug-overrides birincil).
- [x] `test-targets/android/AegisTarget/` boş Android projesi (Kotlin, Compose, `minSdk 26`, `targetSdk 34`, `compileSdk 37.2`, AGP 9.x yerleşik Kotlin, Gradle wrapper), `debug` source set'i ayrılmış; `test-targets/backend/` boş FastAPI projesi.
- [x] `expected_findings.yaml` iskeleti (TDD-2 §15.2, maddeler henüz "planned").

**Kabul kriterleri:**
- `uv sync --extra dev --extra android && uv run pytest` yeşil; `aegis --version` sürüm yazdırıyor.
- `import-linter` bilinçli bir ihlali yakalıyor (kuralların çalıştığının kanıtı).
- `emulator -avd aegis34` açılıyor; `adb devices` görüyor; `adb shell getprop ro.build.version.sdk` = 34.
- AegisTarget boş haliyle derleniyor ve emülatöre kurulabiliyor (`./gradlew installDebug`; Windows'ta `gradlew.bat installDebug`).

**Windows host notları (v2.1):** Hızlandırma için WHPX önerilir (Hyper-V ile birlikte çalışır); AEHD alternatiftir ama Hyper-V kapalı olmalıdır. `ANDROID_HOME` yoksa `%LOCALAPPDATA%\Android\Sdk` denenir. Gradle `JAVA_HOME`'daki JDK 17+'yı kullanır.

---

### A-Faz 1 — Çekirdek Sözleşmeler

**Amaç:** TDD-2 §5'in tamamı: modeller, arayüzler, olay günlüğü, yapılandırma, yardımcılar.

**Görevler (dosya bazında):**
- [x] `core/models.py` — tüm modeller; `Bounds.center/area/is_valid`; `PreflightReport.blocked`; `ActionResult.achieved` (v2.1).
- [x] `core/findings.py` — Severity, Confidence, FindingCategory, EvidenceKind, EvidenceRef, ReproInfo, Finding, **FindingCandidate** (v2.1, ADR 0015).
- [x] `core/events.py` — `RunEvent`, `EVENT_KINDS` (`technical`, `finding_minimized` dahil; ADR 0016); `EventWriter(path, fsync_every=50)` (bilinmeyen `kind` → `ValueError`): `write(kind, data) -> seq`; `EventReader(path)`: `iter() -> Iterator[RunEvent]`, yarım son satır toleransı, bilinmeyen `kind` → uyarı.
- [x] `core/errors.py` — hiyerarşi + `exit_code_for(exc) -> int`.
- [x] `core/seeds.py` — `derive_seed`, `RunContext(master_seed, clock)` + `rng(*labels)`.
- [x] `core/clock.py` — `Clock` protokolü (`now() -> float`, `sleep(s)`), `SystemClock` (`time.monotonic` tabanlı), `FakeClock(start=0.0)` + `advance(s)`.
- [x] `core/config.py` — `RunConfig` ve alt modeller (TDD-2 §14.1 + TDD-1 §18.1 alanları), `load_config(cli_overrides, config_file, mode) -> RunConfig`, ortam değişkeni eşlemesi `AEGIS_<BÖLÜM>__<ANAHTAR>`, `${env:VAR}` çözümleme, `config_sha256`.
- [x] `core/scope.py` — `ScopeConfig`, `ScopeGuard(scope).check(url) -> None | raise ScopeViolation`, joker eşleme (`*.example.com`), IP ve port, `denied_hosts` önceliği.
- [x] `core/redaction.py` — `Redactor(patterns, secrets)`: `redact(text) -> str`, `redact_obj(obj)`.
- [x] `core/fingerprint.py` — `normalize_java_stack`, `normalize_native_backtrace`, `normalize_anr`, `path_template`, `fingerprint(rule_id, key) -> str`; `FINGERPRINT_VERSION = 1`.
- [x] `core/rundir.py` — `create_run_dir(base, app_id, now) -> RunDir`; `RunDir.manifest_path/events_path/...`; `find_unfinished_runs(base)`.
- [x] `core/registry.py` — basit ad → sınıf kaydı.
- [x] `core/hints.py` — `DynamicHints`, `ComponentHint`, `IntentFilterHint` (v2.1, ADR 0015; statik üretir, motor tüketir).
- [x] `drivers/base.py` (+ `watch_strings`, varsayılan no-op — ADR 0017), `oracles/base.py` (`Oracle`, `OracleContext`, `CanaryLookup`), `engine/strategies/base.py` — arayüzler.
- [x] ADR 0006 (oracle şiddet belirlemez), 0013 (parmak izi), 0015 (paylaşılan modeller core'da), 0016 (olay türü kaydı), 0017 (`watch_strings`).
- [x] `aegis schema export` → `docs/schemas/{report,events,config}.schema.json`.
- [x] Yapılandırma dosyaları: `default_profile.yaml`, `profiles/{quick,standard,aggressive}.yaml`, `severity_rules.yaml` (TDD-1 §10 tablosu), `scope.example.yaml`.

**Testler (önemli olanlar):**
- `test_models_roundtrip.py` (her model), `test_models_forbid_extra.py`.
- `test_fingerprint.py`: Java stack (satır no, `$lambda$3`, `access$000`, `Caused by` kök neden), native (offset farkı), ANR.
- `test_config_layers.py`: 5 katman öncelik; geçersiz enum değerinde hata mesajı alan yolunu gösteriyor.
- `test_scope_guard.py`: izinli/izinsiz/joker/denied önceliği/boş yetki beyanı.
- `test_redaction.py`: idempotent; JSON gövdesinde parola alanı; bearer token.
- `test_event_reader.py`: yarım satır, boş dosya, ileri sürüm alanları, bilinmeyen `kind` (uyarı + atla); `test_event_writer.py`: bilinmeyen `kind` reddediliyor.

**Kabul kriterleri:** `core/` kapsamı ≥ %90; `mypy --strict` temiz; şema dosyaları üretilmiş ve CI'da "şema değişti → ADR dosyası da değişmeli" kontrolü.

**Sonrası için not:** Bu fazdan sonra sözleşmeler yalnızca **eklemeli** değişir.

---

### A-Faz 2 — Motor İskeleti ve Fake Sürücü

**Amaç:** Cihazsız uçtan uca döngü.

**Görevler:**
- [x] `drivers/fake/app_model.py` — YAML şeması: `screens{elements[], transitions}`, `bugs[{when, then, exception?, endpoint?}]`, `telemetry_curve` (sahte bellek eğrisi).
- [x] `drivers/fake/driver.py` — `FakeDriver(model, clock)`; tüm yetenekler; aksiyonları modele uygular; hata tetiklenince `DeviceEvent` kuyruğa.
- [x] `tests/fixtures/fake_apps/notes.yaml` — AegisTarget'ın sahte ikizi (T01, T03, T05, T06 benzeri hatalar).
- [x] `engine/state_machine.py` — durumlar (TDD-2 §10 faz sırası dahil `COMPONENTS`), izinli geçiş tablosu.
- [x] `engine/budget.py` — `Budget(config, clock)`: `phase_remaining()`, `allow_action(screen_hash)`, `record_recovery()`, faz planı.
- [x] `engine/orchestrator.py` — `Orchestrator(driver, oracles, strategy, evidence?, ctx, writer)`: `run() -> RunResult`; tick döngüsü; sinyal işleme; `try/finally` teardown.
- [x] `engine/findings_manager.py` — aday → parmak izi → tekilleştirme → severity eşleme → `finding` olayı.
- [x] `engine/strategies/random_walk.py`.
- [x] `oracles/crash.py` (olay tabanlı, temel).
- [x] `reporting/builder.py` + `reporting/json_report.py` (minimal).
- [x] `cli/app.py`, `cli/commands/run.py` (`--platform fake`).
- [x] `tests/contract/test_driver_contract.py` (Fake ile).

**Kabul kriterleri:**
- `aegis run --platform fake --artifact tests/fixtures/fake_apps/notes.yaml --duration 60 --seed 7` < 5 s'de rapor üretiyor ve "rotate → crash" bulgusunu buluyor.
- Aynı seed ile iki koşunun `events.jsonl` dosyaları bayt bayt aynı.
- 10 kez tekrarlanan çökme → 1 bulgu, `occurrences=10`.

---

## M1 — CİHAZA DOKUN

### A-Faz 3 — ADB Katmanı, Emülatör, Cihaz Hazırlığı (Guard) ve Kurulum

**Amaç:** Cihazla güvenli konuşan, emülatörü yöneten, ayarları geri alınabilir değiştiren ve APK kuran temel katman.

**Görevler:**
- [x] `drivers/android/adb.py` (TDD-2 §6.1):
  - `AdbClient.run/shell/exec_out/popen_stream`; `CompletedCommand(rc, stdout, stderr, duration)`.
  - `shell()` her argümanı `shlex.quote`; asla `shell=True`.
  - Hata sınıflandırma: `device offline|not found|no devices` → `DeviceUnavailable`; zaman aşımı → `DriverTimeout`; `INSTALL_FAILED_*` → `InstallFailed(code)`.
  - `reconnect()` (+ `wait-for-device`, 30 s).
  - `list_devices() -> list[DeviceSummary]` (`adb devices -l` ayrıştırma).
- [x] `drivers/android/emulator.py` (TDD-2 §6.2):
  - `start_avd(name, headless, writable_system=False) -> EmulatorHandle`; `wait_boot(timeout)` (4 koşul); `snapshot_save/load/list`; `kill()` yalnızca `owned=True` ise.
- [x] `drivers/android/device_state.py` (TDD-2 §6.3):
  - `DeviceStateGuard(adb, guard_path)`: `set_setting(ns, key, value)`, `add_reverse(spec)`, `restore_all()` (tersten), `is_clean() -> bool`.
  - Guard girdisi **değişiklikten önce** yazılır + fsync.
  - `prepare_device(guard, cfg)`: animasyonlar, ekran zaman aşımı, stay-on, döndürme kilidi.
- [x] `drivers/android/install.py` (TDD-2 §6.4):
  - `detect_artifact_kind(path)`; `read_apk_meta(path) -> ApkMeta` (androguard `APK`: paket, sürüm, min/target SDK, ABI'ler, debuggable, launcher).
  - `check_compat(meta, device) -> list[PreflightCheck]`.
  - `install(adb, paths, grant=True)`; `INSTALL_FAILED_TEST_ONLY` → `-t` ile tekrar; `VERSION_DOWNGRADE` → `-d`; `UPDATE_INCOMPATIBLE` → yapılandırmaya göre.
  - `verify_installed(adb, pkg, version_code)`; `uninstall(adb, pkg)`.
- [x] `cli/commands/devices.py` (`aegis devices`), `cli/commands/doctor.py` (`--platform android`, `--restore <run_dir>`, `--check-clean`).
- [x] Fixture'lar: `adb_devices_l.txt`, `install_failed_*.txt`, `getprop_*.txt`.

**Testler:**
- Birim: `test_adb_quoting.py` — zararlı payload listesi için üretilen komut satırı `shlex.split` ile geri ayrıştırıldığında payload aynen çıkıyor; `test_adb_errors.py` — hata sınıflandırması fixture'larla; `test_guard.py` — sahte AdbClient ile sıra/tersten geri yükleme/çökme simülasyonu (guard yazıldı, ayar uygulanmadan istisna → restore yine güvenli).
- Cihaz (`-m device`): `payload` round-trip gerçek cihazda (`adb shell printf %s <quoted>` == payload); guard ile ayar değiştir → restore → `is_clean()`.

**Kabul kriterleri:**
- `aegis doctor --platform android` eksik SDK/KVM/cihaz durumlarında anlaşılır ipucu veriyor (her durum için fixture/mocked test).
- Gerçek cihazda zararlı payload listesinin tamamı literal kalıyor.
- AegisTarget APK kurulup doğrulanıyor; `aegis doctor --restore` çökme simülasyonu sonrası cihazı temizliyor.

**Riskler:** Emülatör açılış süresi değişkenliği → zaman aşımları yapılandırılabilir; Windows host'ta `adb` yol sorunları → `ANDROID_HOME` / `ANDROID_SDK_ROOT` / `%LOCALAPPDATA%\Android\Sdk` çözümleme mantığı; hızlandırma kontrolü Windows'ta WHPX/AEHD.

---

### A-Faz 4 — UI Ağacı, Girdi ve Android Sürücü Cephesi

**Amaç:** Ekranı `ScreenState` olarak okumak, tüm aksiyonları uygulamak, sistem diyaloglarını tanımak; `AndroidDriver`'ı tamamlamak.

**Görevler:**
- [x] `drivers/android/ui.py` (TDD-2 §6.5):
  - `UiReader(device_u2, adb, cfg)`: `read() -> ScreenState`.
  - `parse_hierarchy(xml, target_pkg, allowed_foreign) -> list[UIElement]` — **saf fonksiyon**.
  - Öznitelik/tip eşleme tabloları; `structural_path`; `element_id`; görünmez öğe filtresi.
  - `current_app()`: `app_current()` + `dumpsys window` yedeği.
  - `tree_available` sezgisi; güvenli pencere (ekran görüntüsü varyansı).
  - Yedek dump: `uiautomator dump` + `exec-out cat`.
  - Watchdog: dump çağrısı `dump_timeout_s` aşarsa iptal + `DriverTimeout`.
- [x] `drivers/android/input.py` (TDD-2 §6.6):
  - `LocatorResolver.resolve(locator, screen) -> (Bounds, resolved_by)`.
  - Her `ActionType` için işleyici; `set_text` → `send_keys` yedeği (uiautomator2 3.x: `set_input_ime(True)`, FastInputIME kullanımdan kalktı); uzun metin parçalama; `text_after` geri okuma.
  - RAPID_TAP: cihaz kabuğunda sıralı `cmd input tap` (Android 11 ve yedek: u2 `click` döngüsü) + gerçek zaman damgaları → `ActionResult.achieved["intervals_ms"]` (bkz. not).
  - ROTATE (`set_orientation` + yedek `user_rotation` — yedek yol guard üzerinden `device_state.py`'yi çağırır), BACKGROUND (HOME), FOREGROUND (`monkey -p ... 1`), LAUNCH (`am start -W`, `TotalTime` ayrıştırma).
  - `hide_keyboard_after_input`.
- [x] `drivers/android/system_dialogs.py` (TDD-2 §6.10): `classify(screen) -> SystemDialog | None`; `handle(dialog, policy, rng) -> Action`.
- [x] `drivers/android/driver.py`: `AndroidDriver` — `capabilities()`, `preflight()` (TDD-2 §6.13 tablosu), `device_info()` (API, ABI, ekran boyutu, emülatör mü, root mu), `setup()`, `launch()`, `get_screen()`, `capture_screenshot()` (u2 → yedek `screencap`), `perform()`, `teardown()` (idempotent), `drain_events()` (bu fazda boş liste), `collect_telemetry()` (bu fazda yalnızca canlılık + PID).
- [x] `cli run --platform android` bağlantısı; `--device`, `--avd`.
- [x] **AegisTarget v1:** `LoginActivity` (View), `MainActivity` (Compose, `testTagsAsResourceId = true`), `EditorFragment` (View), `SettingsActivity`; T01 (uzun başlık → istisna), T03 (kaydetme sırasında rotate → fragment detached).
- [x] Fixture'lar: TDD-2 §16.1 UI XML listesi (`ui_view_login.xml`, `ui_compose_main.xml`, `ui_flutter_empty.xml`, `ui_permission_dialog.xml`, `ui_crash_dialog.xml`, `ui_webview.xml`).

> **Not — `ActionResult` ve gerçekleşen parametreler (v2.1):** Sürücü orkestratöre yalnızca `ActionResult` döndürdüğü için gerçekleşen değerler başka yoldan taşınamaz. Bu yüzden `ActionResult.achieved: dict` alanı A1'de (sözleşmeler donmadan) eklenir; sürücü RAPID_TAP'in gerçek aralıklarını buraya yazar, orkestratör `action_performed` olayına olduğu gibi aktarır.

**Testler:**
- Birim: `parse_hierarchy` fixture'larla (öğe sayısı, tipler, editable, password, tree_available=False Flutter fixture'ında); `system_dialogs.classify` (çökme/ANR/izin); `LocatorResolver` öncelik sırası.
- Sözleşme (cihaz): `test_driver_contract.py` Android parametresiyle.
- Cihaz: AegisTarget'ta login ekranında `INPUT_TEXT` (Unicode emoji + 10.000 karakter) → `text_after` doğru; ROTATE sonrası boyutlar değişiyor.

**Kabul kriterleri:**
- `aegis run --platform android --artifact AegisTarget-debug.apk --duration 120 --mode quick` (random_walk) çalışıyor, ≥ 5 ekran hash'i, teardown sonrası `--check-clean` temiz.
- Ağaç okuma p95 < 1.2 s; TAP+settle < 500 ms (API 34, KVM).
- İzin diyaloğu çıktığında politika uygulanıyor ve seçim olaya yazılıyor.

---

### A-Faz 5 — Olaylar, Telemetri ve Kararlılık Oracle'ları

**Amaç:** Çökme/native çökme/ANR/süreç ölümü/bellek trendi tespiti.

**Görevler:**
- [x] `drivers/android/logcat.py` (TDD-2 §6.7):
  - `LogcatHub(adb, queue)`: başlangıçta `-b all -c` ve `-G 16M`; üç okuyucu thread; yeniden başlatma (üstel geri çekilme); `technical` olayı (`name=log_stream_restarted`).
  - `PidTracker`: `am_proc_start` + periyodik `pidof`; araç kaynaklı `force-stop`/`kill` PID'lerini işaretler.
  - Ayrıştırıcılar (saf): `parse_crash_buffer(lines) -> list[DeviceEvent]` (Java + native), `parse_events_buffer(lines)`, `parse_anr_main(lines)`.
  - Birleştirici: `(pid, istisna, ±2 s)` ile çift sayım önleme.
- [x] `drivers/android/exit_info.py` (TDD-2 §6.8): `fetch(adb, pkg) -> list[ExitRecord]`, toleranslı ayrıştırıcı; `enrich_process_death(event, records)`.
- [x] `drivers/android/telemetry.py` (TDD-2 §6.9): `parse_meminfo(text) -> MemInfo` (PSS, Java/Native heap, Activities, Views), `CpuSampler` (`/proc/<pid>/stat` farkı), thread sayısı, fd (debuggable).
- [x] `AndroidDriver.drain_events()` ve `collect_telemetry()` tamamlanır.
- [x] Cihaz saat ofseti: `setup` sırasında `date +%s%N` 3 ölçüm medyanı → `DeviceInfo.clock_offset_ms`; olay zamanları host saatine.
- [x] Oracle'lar: `crash.py` (STAB-CRASH-001/002/003), `anr.py`, `process_death.py` (STAB-DEATH-001, STAB-OOM-001), `memory_trend.py` (PERF-MEM-001/002), `cpu_hang.py`.
- [x] Zaman korelasyonu (`correlation_window_s`).
- [x] **AegisTarget:** `HeavyScreen` (T02 ANR), `NativeScreen` + JNI `abort()` (T04), `LeakyActivity` (T05).
- [x] Fixture'lar: TDD-2 §16.1 logcat/exit-info/meminfo listesi (API 30/33/34; `aegis36` kullanılıyorsa API 36).

**Testler:**
- Birim: her ayrıştırıcı fixture'la; iki PID'in iç içe geçtiği log; `Caused by` zinciri; native frame ayrıştırma; meminfo API farkları.
- Cihaz: T01–T05'i **hedefli** aksiyonlarla tetikleyen testler (`test_detect_T01..T05`).
- Dayanıklılık: koşu sırasında `adb kill-server` → okuyucular yeniden bağlanıyor; arada olan çökme exit-info ile yakalanıyor; rapora sınırlama.

**Kabul kriterleri:**
- T01–T05 hedefli tetiklemede %100 yakalanıyor, her biri doğru rule_id ile.
- Bir çökme → tek olay (crash buffer + `am_crash` birleşik).
- Araç kaynaklı `force-stop` yanlışlıkla `STAB-DEATH-001` üretmiyor.

---

## M2 — v0.1 MVP

### A-Faz 6 — Keşif, Ekran Soyutlama, Kurtarma ve Setup Flow'lar

**Amaç:** Akıllı gezinme, takılmadan kurtulma, login arkasına geçme.

**Görevler:**
- [x] `engine/screen_abstraction.py`: L0–L3 hash; normalizasyon (rakam/e-posta/tarih/token/canary); uyarlamalı inceltme (eşik yapılandırılabilir) → karar `screen_observed.data.abstraction_level`.
- [x] `engine/screen_graph.py`: düğüm/kenar/gözlem sayısı; `path_to(screen_hash)` (BFS); JSON dışa aktarım.
- [x] Stratejiler: `unvisited_first`, `weighted_novelty`, `coordinate_grid` (ızgara + algısal hash `imagehash` benzeri kendi küçük uygulaması — ek bağımlılık istemiyorsak 8×8 ortalama hash).
- [x] Tehlikeli/yasak desenler; `allowed_foreign_apps`; `LEFT_TARGET_APP` işleme.
- [x] `engine/recovery.py`: kurtarma merdiveni (TDD-1 §11.1); çökme döngüsü koruması; her adım `recovery` olayı.
- [x] `AndroidDriver.reset_app_state`: RESTART, CLEAR_DATA (+`pm grant` ile izinleri geri ver — kurulumda verilenlerin listesi `dumpsys package` ile okunur), REINSTALL, SNAPSHOT (adlandırma: `aegis_<pkg>_<port>_<apkhash8>`; snapshot kurulum+hazırlık sonrası alınır). *(A6 ölçümü: WHPX'te snapshot yükleme emülatörü çökertti; `use_snapshot` varsayılanı false — ADR 0020.)*
- [x] `engine/setup_flows.py`: deklaratif adımlar (`tap`, `input_text`, `wait`, `expect`), `${env:}`, `secret: true`, `when: [after_launch, after_clear_data, after_reinstall, after_snapshot]`.
- [x] Oracle'lar: `ui_stuck.py`, `error_dialog.py` (Snackbar/Toast/diyalog metin desenleri TR+EN).
- [x] Kapsam metrikleri: ekran hash sayısı, Activity kapsama (`declared_screens` statikten veya `dumpsys package` Activity listesinden — A11 öncesi geçici kaynak).
- [x] **AegisTarget:** Login zorunlu hale gelir; login arkasında gizli çökme (Settings'te bir switch + belirli sıra).

**Testler:**
- Birim: soyutlama eşitlik/farklılık fixture'ları; BFS yol; kurtarma merdiveni (Fake ile her basamak).
- Fake: "bir ekranda takılma", "çökme döngüsü", "uygulama dışına çıkma" senaryoları.
- Cihaz: setup flow ile login; CLEAR_DATA sonrası otomatik yeniden giriş.

**Kabul kriterleri:**
- 10 dakikalık keşifte `unvisited_first` ≥ %30 daha fazla ekran (3 seed ortalaması, `random_walk`'a göre).
- Login arkasındaki gizli çökme setup flow ile bulunuyor, flow olmadan bulunmuyor (kanıt: iki koşu).
- Uygulama dışına çıkıştan ≤ 3 aksiyonda dönülüyor; çökme döngüsü koşuyu kilitlemiyor.

---

### A-Faz 7 — Fuzzing, Payload Kütüphanesi ve Canary

**Amaç:** Tip farkındalıklı, tekrarlanabilir girdi fuzzing'i; canary tabanlı gizlilik oracle'ları.

**Görevler:**
- [x] `payloads/fuzz_payloads.yaml` (TDD-1 §8.2 içeriği + Türkçe karakter/İ-ı vakaları: `İSTANBUL`.lower(), `ı`, `ğ` → büyük/küçük harf dönüşüm hataları için), `payloads/prompt_injection.yaml`.
- [x] `engine/payloads.py`: yükleme, şema doğrulama, üreteçler, `ui_injectable` filtresi; `aegis payloads list|validate`.
- [x] `engine/field_inference.py`: Android `inputType` (attributes'tan; uiautomator2 bazı sürümlerde vermez → hint/ID/etiket yedekleri), TR+EN anahtar kelime sözlüğü.
- [x] `engine/fuzzer.py`: alan×payload planı (seçim tohumlu), gönderim adayı tespiti, geçerli değer doldurma, `submit_after_input`, `inline_fuzz`, ekrana geri dönüş (`path_to`).
- [x] `engine/canary.py`: `CanaryFactory(run_id)` → `AGC-<run6>-<seq4>-<crc2>`; parola varyantı; `CanaryRegistry` + Aho-Corasick (`pyahocorasick` veya saf Python uygulaması — bağımlılık kararı ADR). *(A7: ad alanı tohumdan türetilir, Aho-Corasick saf Python `core/textsearch.py` — ADR 0010.)*
- [x] Motor canary listesini `BaseDriver.watch_strings()` ile sürücüye bildirir (ADR 0017); logcat `main` okuyucusu eşleşmede `LOG_MATCH` üretir.
- [x] `drivers/android/storage.py`: `list_files`, `read_file` (exec-out), sqlite tarama (host'ta geçici dosya, tüm TEXT/BLOB), boyut sınırı 1 MB (db için 50 MB), tarama zamanlaması.
- [x] Oracle'lar: `input_length.py` (INP-LEN-001), `canary_leak.py` (PRIV-LOG-001/002/003), `storage_plaintext.py` (PRIV-STORE-001/002).
- [x] **AegisTarget:** T07 (`Log.d` parola), T08 (prefs'e parola), negatif kontrol (`EncryptedSharedPreferences` "secure_prefs").

**Testler:**
- Birim: üreteç determinizmi (payload_id + seed → aynı bayt); alan tipi çıkarımı tablosu; canary format/CRC; Aho-Corasick çoklu eşleşme.
- Fake: "uzun girdide çökme" yalnızca form gönderilince tetikleniyor → fuzzer gönderiyor mu?
- Cihaz: T07/T08 hedefli; negatif kontrol.

**Kabul kriterleri:**
- T01, T07, T08 standard modda 3/3 seed'de.
- Negatif kontrol: şifreli prefs'te bulgu yok.
- Hiçbir `ui_injectable: false` payload UI'a gönderilmemiş (olay günlüğü denetimi testi).

---

### A-Faz 8 — Stres Modu ve Süreç Ölümü Senaryosu

**Amaç:** Yarış, yaşam döngüsü ve süreç ölümü sonrası geri yükleme hataları.

**Görevler:**
- [x] `engine/stress.py`: hedef seçimi (gönderim adayları önce), rapid tap, işlem sırasında rotate (TAP'ten 100–500 ms sonra), background/foreground (süre aralığı), hızlı BACK, bellek baskısı (`am send-trim-memory`), **süreç ölümü + geri yükleme** (TDD-2 §10: HOME → `am kill` → son görevden dönüş).
- [x] Android sürücüde `params` ile özel komutlar: `trim_memory`, `kill_background`. *(A8: `ActionType.SYSTEM` + `params.command`; `kill_background` hedef öndeyse reddeder — ADR 0021.)*
- [x] Gerçekleşen zamanlama özetinin rapora aktarımı.
- [x] Mod profilleri stres parametreleri.
- [x] **AegisTarget:** T16 (`lateinit` taslak, süreç ölümünde geri yüklenmiyor).

**Kabul kriterleri:**
- T03 ve T16 aggressive modda 3 seed'in ≥ 2'sinde.
- `am kill` yalnızca arka plandaki hedef süreci öldürüyor (test: ön plandayken çağrılmıyor — sıra doğrulaması).
- Rapor rapid tap gerçekleşen ortalama/maks aralığı gösteriyor.

---

### A-Faz 9 — Kanıt Deposu, HTML Rapor → **v0.1**

**Amaç:** Kanıtlı, paylaşılabilir rapor ve ilk sürüm.

**Görevler:**
- [x] `evidence/store.py`: `put(bytes, kind, caption) -> EvidenceRef` (sha256 içerik adresi), halka tampon (`ring_size`), `pin(evidence_ids)`, kota ve en eski kalıcı olmayanı silme.
- [x] `evidence/screenshots.py`: politika (yeni ekran / bulgu / her N aksiyon), güvenli pencere notu.
- [x] `evidence/log_window.py`: `LogBuffer` (son X dakika satırları, maskelenmiş) → `extract(t0, t1)`.
- [x] Bulgu yöneticisi kanıt isteklerini karşılar *(A9: `engine/evidence_collector.py`, `evidence` olayı — ADR 0022)* (`screenshot_now`, `ui_tree_now`, `log_window:-5s:+2s`).
- [x] `reporting/html_report.py` + `templates/report.html.j2`: yönetici özeti, sınırlamalar, bulgu kartları (rozetler, kanıt galerisi, katlanır stack trace, aksiyon zinciri, replay komutu kopyalama), keşif haritası (SVG), bellek/CPU zaman çizelgesi (SVG), Android rozetleri (HTTPS durumu — bu fazda "kapalı"), MASVS gruplama seçeneği; autoescape; tek dosya; `@media print`.
- [x] `aegis report <run_dir> [--format html,json]`.
- [x] `limitations` otomatiği: ağ kapalı, depolama incelemesi yok (release), log kesintisi, ağaçsız ekran sayısı, rapid tap zamanlama sapması.
- [x] Kullanıcı belgeleri: kurulum, ilk koşu, raporu okuma, sık sorunlar.
- [ ] `v0.1.0` etiketi + sürüm notu (Doküman 3 Ek B şablonu). *(Sürüm notu ve `__version__` hazır — CHANGELOG `[0.1.0]`; etiket A7–A9 `main`'e birleşince atılır.)*

**Kabul kriterleri:**
- Rapor çevrimdışı açılıyor, dış istek yok; XSS payload'ı metin olarak görünüyor.
- 30 dk aggressive koşuda kanıt dizini kota içinde, aracın RSS'i < 600 MB.
- v0.1 tespit matrisi (T01, T02, T03, T04, T05, T07, T08, T16): ≥ %85, 3 seed'in 2'sinde.
- Yeni kullanıcı belgelerle 30 dakikada ilk raporu alabiliyor (bir başkasıyla denenir).

---

## M3 — v1.0

### A-Faz 10 — Replay, Minimizasyon ve Diff

**Görevler:**
- [x] `engine/replay.py` *(A10: betik `events.jsonl`'dan; replay orkestratörde `REPLAY` fazı; varsayılan başlangıç `clear_data`, snapshot isteğe bağlı — ADR 0020/0024)*: `run.json` okuma, sürüm/APK hash karşılaştırma, başlangıç durumuna getirme (snapshot > reinstall > clear_data), setup flow'lar, aksiyon filtresi (`origin` listesi), `screen_hash_before` kontrolü, `strict|tolerant`, hedef bulgu parmak izi takibi, `ReplayDivergence` raporu, yeni koşu dizini (`replay_of: <run_id>`).
- [x] Payload yeniden üretimi (`payload_id` + seed), canary'lerin **aynı** değerlerle yeniden üretimi *(canary ad alanı tohumdan türediği için run_id gerekmez; kayıttaki değerler `CanaryRegistry.adopt` ile izlenir)*.
- [x] `engine/minimizer.py` *(A10: ekran geçişlerinden adaylar + son ek + ddmin; `finding_minimized` koşu sonrası olay olarak eklenir)*: ddmin; `--max-attempts`, `--time-budget`; her denemede snapshot'tan başlama; sonuç `ReproInfo(minimized=True)` → `findings.json` güncelleme (events'e `finding_minimized` olayı).
- [x] `aegis replay`, `aegis minimize`, `aegis diff <run_a> <run_b>` (yeni/kapanan/süren; JSON + konsol tablosu).
- [x] HTML: replay durumu ve minimal adımlar.

**Kabul kriterleri:**
- T01, T03 replay ile 5 denemenin ≥ 4'ünde; T10 (A12'den sonra) aynı.
- T01 minimizasyonu zinciri ≥ %70 kısaltıyor, 30 deneme içinde.
- `diff`: AegisTarget'ta T01 düzeltilmiş sürümle karşılaştırmada "kapanan" görünüyor.

---

### A-Faz 11 — APK Statik Analizi

**Görevler:**
- [x] `static/base.py` *(A11: `StaticResult`/`StaticFinding`/`StaticLocation` core'da — ADR 0025)*: `StaticAnalyzer`, `StaticResult`, `DynamicHints`, `ComponentHint`, `IntentFilterHint`; güvenli ZIP açma (üye sayısı, toplam boyut, yol geçişi).
- [x] `static/secrets.py` + `payloads/secret_patterns.yaml`: desenler, Shannon entropisi, placeholder listesi, tekrar sayısı sezgisi, kısmi değer gösterimi.
- [x] `static/android_apk.py` + `static/android_rules/{manifest,nsc,code,signature}.py` *(sırlar ortak `static/secrets.py`'de; kod kuralları `MethodIR` üzerinde, DEX ayrı süreçte — ADR 0025)*: TDD-2 §8.2 kural kataloğu; exported tespiti mantığı (TDD-2 §8.2 sözde kod — **birim testleri her dalı kapsar**); NSC XML ayrıştırma (base-config / domain-config / debug-overrides ayrımı); `depth: manifest|full`; `timeout_s`; `ignore_packages`.
- [x] `STATIC-AND-011` eşiği `static.required_target_sdk` yapılandırmasından (varsayılan 36).
- [x] `DynamicHints` üretimi (`core/hints.py` modelleri): exported bileşenler, intent filtreleri, deep link desenleri, `declared_screens`, koddaki URL'ler/hostlar, `getStringExtra` sabit anahtarları (full derinlikte).
- [x] Orkestratörde `STATIC` fazı; statik bulguların `static_finding` olayları; `scope.yaml` taslak önerisi (`aegis static --suggest-scope`).
- [x] `aegis static --artifact X [--depth full] [--format json,sarif]`; SARIF ilk sürüm.
- [x] **AegisTarget:** T13 (allowBackup), T14 (ExportedDebugActivity), T15 (sahte AWS anahtarı `strings.xml`'de), exported provider *(+ A12 için T10/T11 eklendi)*.

**Testler:** Kural başına en az bir pozitif + bir negatif örnek (küçük sentetik manifest/NSC XML'leri — androguard'ın binary XML'i yerine, ayrıştırılmış ağaç düzeyinde test edilebilecek şekilde tasarla); exported mantığı tablo testleri (targetSdk × intent-filter × exported özniteliği); zip-slip ve sıkıştırma bombası reddi.

**Kabul kriterleri:**
- T13, T14, T15 bulunuyor; AegisTarget'ta yanlış pozitif ≤ 3 (gerekçeli liste).
- 50 MB açık kaynak bir APK: manifest < 15 s; full zaman sınırına uyuyor, kısmi sonuç + sınırlama.

---

### A-Faz 12 — Bileşen ve Deep Link Fuzzing

> A12 üç PR'a bölündü (ADR 0026): **A12.1** altyapı + Activity (T10), **A12.2** deep link (T11, `DL-REDIR-001`), **A12.3** provider/service/receiver, rapor özeti ve tüm A12 kabulü.

**Görevler:**
- [x] `drivers/android/components.py`: `start_activity(cls, action, categories, data, extras)`, `start_service`, `send_broadcast`, `content_query/read`; extras için tip güvenli `IntentExtra` modeli → `--es/--ei/--el/--ez/--ef/--eu/--esa` bayrakları; **tüm değerler `shlex.quote`**.
- [x] `payloads/intent_extras.yaml`: genel anahtar sözlüğü, tip mutasyonları (boş, çok uzun, negatif, maks int, yanlış tip, bozuk URI).
- [x] `engine/component_fuzzer.py`: `COMPONENTS` fazı; plan (bileşen × filtre × extra mutasyonu, bütçeye göre örnekleme); her denemeden sonra settle + oracle + temizlik (`force-stop` değil BACK; çökme sonrası LAUNCH yok — bileşen fuzz'ı doğrudan başlatır).
- [x] Deep link fuzz: taban URI üretimi (filtre şema/host/yol'dan), mutasyonlar (TDD-2 §9.4).
- [x] Oracle/kurallar: `CMP-CRASH-001` ✔, `DL-REDIR-001` ✔, `CMP-PROV-001` ✔ (ADR 0028); aynı parmak izi UI'da da görüldüyse birleştirme ve `origin` listesi ✔ (ADR 0027).
- [x] Statik bulgu güven yükseltme: `STATIC-AND-007` + `CMP-PROV-001` → bağlantılı kanıt.
- [x] Android'e özgü arka plan servis kısıtlaması (`IllegalStateException: Not allowed to start service`) **ayıklama kuralı** (sistem davranışı, bulgu değil).
- [x] **AegisTarget:** T10, T11; exported provider veri döndürüyor.

**Kabul kriterleri:**
- T10, T11 ve provider bulgusu bulunuyor; zararlı karakterli extra'larla aracın kendisinde komut çalışmıyor (tırnaklama cihaz testi genişletilmiş hali).
- Bileşen fazı bütçesini aşmıyor (varsayılan %10).

---

### A-Faz 13 — Ağ: Pasif Yakalama, Sertifika ve Ağ Oracle'ları

> A13 dört PR'a bölündü (ADR 0007): **A13.1** yakalama çekirdeği, `aegis net record`, test backend'i (cihazsız);
> **A13.2** cihaza bağlama (`system_proxy`, CA, çalışma zamanı doğrulaması, `NET-TLS-001`); **A13.3** ağ oracle'ları,
> UI–ağ korelasyonu ve tüm A13 kabulü (T06, T09); **A13.4** ileri yakalama (`wireguard`, `system_store_root`,
> deneysel `apex_inject`).

**Görevler:**
- [x] `network/proxy_manager.py`: `multiprocessing` ile mitmproxy `DumpMaster`; boş port (`port` doluysa artır); `~/.aegis/mitm-ca/` confdir; hazır olma kontrolü; flows kuyruğu; kapanış merdiveni (5 s / 10 s); süreç çökerse ana koşu devam + `technical` olayı (`name=proxy_died`). Windows'ta `multiprocessing` `spawn` kullanır: sürece aktarılan her nesne picklable olmalı.
- [x] `network/addon_recorder.py`: `FlowSummary` (TDD-1 §14.2); maskeleme; gövde kesitleri (4 KB); canary arama; `flows.jsonl` + `flows.mitm` (döndürme 200 MB); `tls_failed_client` → teknik olay.
- [x] `network/flow_model.py`, `endpoint_map.py` (yol şablonlama kuralları + 5+ farklı değer kuralı), `schema_infer.py` (genson → OpenAPI 3.1), `SessionStore` ilk sürüm (kimlik materyali yakalama, maskeli).
- [x] Android ağ kurulumu (`system_proxy` A13.2; `wireguard` A13.4, ADR 0032): `system_proxy` (guard'lı `adb reverse` + `http_proxy`; geri yüklemede `:0`), `wireguard` (mitmproxy WireGuard modu; istemci yapılandırması dosyası + QR'sız metin; kurulum yönergesi; VPN izni bir kez → snapshot).
- [x] (A13.4, ADR 0031: `system_store_root` ve `apex_inject` tek stratejide birleşti, yeniden başlatma gerekmiyor; API 30, 34 ve 36'da doğrulandı) `drivers/android/cert.py` + `aegis cert export --format android-res|pem|der` (A13.2); `system_store_root` (API ≤ 33, `-writable-system`, `adb root/remount`, hash adı, yeniden başlatma); `apex_inject` deneysel (bayrak + açık uyarı; API 35'te topluluk kaynaklarıyla doğrulanmış, API 36 doğrulanmamış).
- [x] Çalışma zamanı doğrulama (TDD-2 §7.4) → rapor rozeti + `limitations`.
- [x] Oracle'lar: `network/cleartext.py` (NET-CLEAR-001/002), `duplicate_request.py` (NET-DUP-001; rapid tap penceresi ile korelasyon), `server_error.py` (NET-5XX-001/002), `reflection.py` (NET-REFL-001), `tls_failure.py` (NET-TLS-001 ✔ A13.2), `third_party.py` (PRIV-3P-001; üçüncü taraf = scope'taki uygulama hostları dışı).
- [x] UI–ağ korelasyonu: her akışa en yakın önceki aksiyon kimliği (`triggered_by_action`), stres hedef önceliği için.
- [x] `aegis net record` (cihazsız). Cihazlı yakalama `aegis run --enable-proxy` ile (A13.2).
- [x] **AegisTarget backend** (FastAPI, `127.0.0.1:8000`, `adb reverse tcp:8000`): `/login`, `/notes`, `/notes/{id}`, `/admin/stats`, `/search`, `/__reset`; T06 (çift POST), T09 (düz HTTP login). AegisTarget debug source set'inde `network_security_config` debug-overrides + `@raw/aegis_debug_ca`.

**Testler:**
- Birim: yol şablonlama tablosu; şema birleştirme; maskeleme (Authorization, Cookie, JSON parola); duplicate penceresi mantığı (sentetik akışlar).
- Entegrasyon (cihazsız): mitmproxy sürecini başlat → `httpx` ile proxy üzerinden yerel backend'e istek → `flows.jsonl` doğru.
- Cihaz: debug build → HTTPS akışları; release build → `NET-TLS-001` + sınırlama.

**Kabul kriterleri:**
- T06, T09 bulunuyor; `openapi.json` backend'in kullanılan tüm uç noktalarını içeriyor.
- Negatif kontrol: debug build'de `NET-TLS-001` yok.
- Proxy süreci öldürülünce koşu tamamlanıyor, rapor "ağ yakalama kesildi (t=...)" diyor.
- Teardown sonrası `http_proxy` ve `adb reverse` orijinal durumda.

---

### A-Faz 14 — Ağ Kaosu ve Offline Mock

**Görevler:**
- [x] `network/addon_chaos.py` (motor: `network/chaos.py`): kural modeli (`payloads/chaos_rules.yaml`), eşleşme (host/method/path/content_type joker), olasılık (alt tohum `derive_seed(master,"chaos")`), efektler: delay, status, json_mutation (drop_random_field, flip_type, null_field), truncate_body, replace_body, empty, kill_connection, inflate_json_array; kural kuyruğu (fazla göre aç/kapa). *(Seçim uç nokta başına, yinelemesiz sıra: ADR 0033.)*
- [x] Orkestratörde `NET_CHAOS` fazı (kaos yalnızca bu fazda aktif).
- [x] `oracles/network/chaos_resilience.py`: NET-CHAOS-001 (pencere içinde çökme), NET-CHAOS-002 (sonsuz yükleme = ui_stuck + spinner sınıfı); kanıt: orijinal ve mutasyonlu yanıt, uygulanan kural, istisna eşleşmesi (serileştirme istisnası adları listesi: `JsonDataException`, `JsonSyntaxException`, `SerializationException`, `MissingFieldException`, `SocketTimeoutException`, `EOFException`).
- [x] `network/addon_replay.py`: kayıttan yanıt; anahtar stratejisi yapılandırılabilir; `passthrough|404|502`.
- [x] CLI: `--enable-proxy-chaos`, `--chaos-rules <file>`, `--offline-mock <flows.mitm>`.
- [x] **AegisTarget:** T12 (`items` alanı eksik → `JSONException`; ek bağımlılık gerekmesin diye Moshi yerine `org.json`), X13 (kapanmayan yüklenme göstergesi).

**Kabul kriterleri:**
- T12 bulunuyor; kanıtta silinen alan ve istisna adı görünüyor.
- Kaos kapalı fazlarda hiçbir akışta `chaos` alanı yok (test).
- Backend kapalıyken `--offline-mock` ile keşif kayıtlı ekranlara ulaşıyor.

---

### A-Faz 15 — Yetkilendirme (IDOR) ve Kapsam Koruması

**Görevler:**
- [x] `network/scope_guard.py`: `GuardedHttpClient` (`httpx.Client` sarmalayıcı; her istekte `ScopeGuard.check`); kod tabanında başka `httpx`/`requests` kullanımı `import-linter` veya basit grep testiyle yasak (yalnızca `network/` içinde izinli).
- [x] `network/authz/sessions.py`: A/B oturumları — kaynaklar: (1) setup flow `login_user_a/b` sırasında yakalanan kimlik materyali, (2) `scope.yaml`'da `${env:}` ile verilen token'lar. A ile oluşturulan kaynaklara canary yerleştirme (setup flow'da not başlığı = canary).
- [x] `network/authz/planner.py`: kaynak taşıyan istekler; yöntem filtresi; tekrar eden şablonları tekilleştirme; plan modeli + `--dry-run` çıktısı (tablo).
- [x] `network/authz/tester.py` (TDD'de `executor.py`): A / B / kimliksiz varyantlar; hız sınırı (istekler arası en az `1/rps` sn, patlamasız: ADR 0008); `max_requests`; zaman aşımı; tüm istek/yanıtlar `authz_flows.jsonl` (maskeli).
- [x] `network/authz/comparator.py`: canary kesin karar; JSON normalize benzerlik (anahtar kümesi + değerlerin Jaccard'ı; zaman damgası/ID alanları hariç); eşikler yapılandırılabilir.
- [x] `aegis authz --run <dir> --scope <file> [--dry-run]`; tam koşuda `authz.enabled: true` ise ağ fazından sonra otomatik.
- [x] Rapor: AUTHZ bulguları + "test edilen uç noktalar" tablosu (A/B/kimliksiz durum kodları).
- [x] **Negatif güvenlik testleri (CI'da zorunlu):** scope dışı host → `ScopeViolation` ve koşu durur; yetki beyanı boş → başlamıyor; `allow_mutating_methods: false` → PUT/PATCH/DELETE planda yok; `--dry-run` → yerel sayaç sunucusuna 0 istek.
- [x] **AegisTarget backend:** T17, T18.

**Kabul kriterleri:**
- T17 CONFIRMED (canary), T18 bulunuyor.
- Negatif güvenlik testlerinin tamamı geçiyor.
- Hız sınırına uyuluyor (ölçülen istek/s ≤ yapılandırılan + %10).

---

### A-Faz 16 — CI, Paketleme, Sertleştirme → **v1.0**

**Görevler:**
- [x] `reporting/sarif.py` (statik konumlu + dinamik konumsuz bulgular, `properties` içinde kanıt yolları), `reporting/junit.py`, `--fail-on <severity>`, çıkış kodları (TDD-1 §18.3).
- [x] `suppressions.yaml` (parmak izi/kural, zorunlu `reason`, opsiyonel `expires`); bastırılan bulgular raporda ayrı bölümde.
- [x] Docker imajı: Python 3.12 + SDK cmdline-tools + emulator + `android-34;google_apis;x86_64` + aegis; giriş betiği: emülatörü headless başlat → boot bekle → `aegis run ...`; `--device /dev/kvm` gereksinimi belgelenir.
- [x] Örnek GitHub Actions iş akışı (KVM etkinleştirme, emülatör, `--mode quick --fail-on high`, artifact + SARIF yükleme).
- [x] Uzun koşu testi (2 saat): RSS sabit, kanıt kotası, `flows.mitm` döndürme, log döndürme.
- [x] Performans: `run.json.timings`; TDD-2 §17 bütçe karşılaştırması; gerileme uyarısı.
- [x] `aegis doctor` bilinen tüm ortam sorunları için ipucu (KVM yok, adb sürümü eski, emülatör dili, guard kirli, port dolu, Ollama yok — LLM kapalıysa sessiz).
- [x] Yapılandırma referansı otomatik üretimi (config modelinden Markdown).
- [x] Belgeler: kullanıcı kılavuzu, AegisTarget ile "5 dakikada demo", debug-overrides rehberi, IDOR etik ve kapsam rehberi, sorun giderme.
- [x] Tam tespit matrisi E2E (TDD-2 §16.4): 3 seed × standard 15 dk + authz.
- [x] `v1.0.0` sürümü.

**Kabul kriterleri:**
- Temiz Linux makinede README ile 30 dakikada ilk rapor.
- Tespit matrisi T01–T18 ≥ %85 (3 seed'in 2'sinde); negatif listeden hiçbiri.
- 2 saatlik koşuda araç RSS < 1 GB ve sabit; disk kotası korunuyor.
- CI örnek iş akışı yeşil; SARIF bir kod tarama aracına yüklenebiliyor.

---

### A-Faz 17 — Gerçek Uygulama Turu → **v1.0.1**

**Amaç:** v1.0'ın doğrulaması büyük ölçüde kendi test uygulamamıza (AegisTarget) karşı yapıldı. Bu faz aracı farklı
arayüz teknolojileriyle yazılmış gerçek açık kaynak uygulamalarda dener, ölçer ve bulunan eksikleri kapatır.
(v1.0'dan sonra eklendi, 15 Aralık 2026.)

**Uygulamalar** (F-Droid, sürüm ve SHA-256 `scripts/ci/gercek/uygulamalar.yaml`'da sabit; hepsinde x86_64 var):

| Uygulama | Arayüz | Ağ |
|---|---|---|
| Markor | Views (Java), düzenleyici | Yok |
| Fossify Notes | Views (Kotlin) | Yok |
| AntennaPod | Views, karmaşık gezinme | Var |
| F-Droid | Views + Compose | Var |
| Feeder | Compose | Var |
| LibreSudoku | Compose, ızgara | Yok |
| Wikipedia | Views + ağırlıklı WebView | Var |
| KeePassDX | Views; gizlilik için negatif kontrol | Yok |
| LocalSend | Flutter | Yerel ağ |
| Simon Tatham's Puzzles | Özel çizim (canvas) | Yok |

**Etik sınır:** Fuzz yükleri başkalarının sunucularına gönderilmez. Her uygulama iki biçimde koşar:

| Biçim | Ağ | Fuzz | Ne ölçülür |
|---|---|---|---|
| `cevrimdisi` | Kapalı (uçak modu, koşudan önce doğrulanır) | Açık: form fuzz'ı, sözlük, bileşen ve deep link fuzz'ı, stres; statik `depth: full` | Sağlamlık, kapsam, çökme ve gizlilik bulguları, statik kuralların yanlış pozitifleri |
| `cevrimici` | Açık, proxy yalnızca kaydeder | Kapalı (fuzz payı 0, satır içi 0, sözlük 0, bileşen fuzz'ı kapalı); keşif + stres | Ağ uygulamalarında kapsam, gerçek trafikte ağ bulgularının yanlış pozitifleri |

Koşular 600 sn, standard mod, tohum 1; GitHub Actions (`device.yml`, `only: gercek`).

**Görevler:**
- [x] `scripts/ci/gercek/`: uygulama listesi, iki biçimin ayarları, indirme ve SHA-256 denetimi, özet betiği.
- [x] `device.yml`: `only: gercek` (10 uygulama × 2 biçim) ve özet işi.
- [x] 1. tur (ölçüm), sonuçlar ve her bulgunun triyajı (gerçek / yanlış pozitif / belirsiz) `docs/yapilanlar.md`'de.
- [x] Turda bulunan eksiklerin düzeltilmesi; 2. tur. Ek olarak 50 uygulamalık geniş tur ve düzeltmelerden sonra 3. ve 4. tur (ADR 0038, 0039).
- [x] Belgeler: hangi uygulama türlerinde aracın nasıl çalıştığı (kullanıcı belgesinde "bilinen sınırlar").
- [x] Sürüm `v1.0.1`.

**Kabul kriterleri** (1. turdan önce yazıldı):
- **Sağlamlık:** 20 koşunun 20'si raporla bitiyor; araç hatası (çıkış kodu 2) ya da iş zaman aşımı yok.
- **Yanlış pozitif:** bütün bulgular triyaj edilir; yanlış pozitif oranı (`info` hariç, yanlış / (gerçek + yanlış))
  ≤ %10. Her yanlış pozitif ya düzeltilir ya da rapor sınırlaması olarak belgelenir.
- **Kapsam:** ekran ağacı veren 9 uygulamanın her birinde çevrimdışı ya da çevrimiçi biçimde ≥ 5 farklı ekran
  bulunuyor. Özel çizimli uygulamada (Puzzles) rapor ekranın okunamadığını sınırlama olarak yazıyor.
- **Etik:** `cevrimici` koşularında fuzz aksiyonu ve bileşen vakası sayısı 0 (özet betiği denetler);
  `cevrimdisi` koşularında yakalanan ağ akışı 0.
- **Hız:** keşif hızı her koşuda ölçülür ve raporlanır (TDD-2 §17 hedefi ≥ 1 aksiyon/sn); bu fazda geçiş ölçütü değil.

**Bulguların paylaşımı:** Üçüncü taraf uygulamalarda bulunan çökmeler ve sorunlar depoda yalnızca sayı ve tür olarak
yazılır. Güvenlik açığı olabilecek bir bulgu, ayrıntısı yayımlanmadan önce uygulamanın geliştiricisine bildirilir.

---

## Ek A — AegisTarget Hata Takvimi

Hangi hata hangi fazda AegisTarget'a eklenir (araçtan **önce** hedef hazır olsun diye):

| Hata | Eklendiği faz | Doğrulandığı faz |
|---|---|---|
| T01 uzun başlık çökmesi | A4 | A5 (hedefli), A7 (fuzz ile) |
| T02 ANR | A5 | A5 |
| T03 rotate çökmesi | A4 | A5 (hedefli), A8 (stres ile) |
| T04 native abort | A5 | A5 (hedefli), A7 (fuzz ile) |
| T05 Activity sızıntısı | A5 | A5/A6 (keşif ile) |
| Login arkası gizli çökme | A6 | A6 |
| T06 çift POST | A13 (backend ile) | A13 |
| T07 log'a parola | A7 | A7 |
| T08 prefs'e parola | A7 | A7 |
| T09 düz HTTP login | A13 | A13 |
| T10 exported NPE | A11 | A12 |
| T11 deep link çökmesi | A11 | A12 |
| T12 eksik `items` | A13 | A14 |
| T13–T15 statik | A11 | A11 |
| T16 süreç ölümü geri yükleme | A8 | A8 |
| T17 IDOR | A13 (backend) | A15 |
| T18 kimliksiz admin | A13 (backend) | A15 |

## Ek B — Faz Sonu Kırmızı Çizgi Kontrolü (Android)

- [ ] `engine/`, `oracles/`, `reporting/` içinde `adb|logcat|uiautomator|androguard` geçmiyor (CI grep testi).
- [ ] `drivers/android/` dışında `uiautomator2` import edilmiyor; `static/` ve `install.py` dışında `androguard` import edilmiyor; `network/` dışında `mitmproxy` import edilmiyor.
- [ ] `adb.py` dışında `subprocess` ile `adb` çağrılmıyor.
- [ ] Guard'sız `settings put` yok (grep testi: `settings put` yalnızca `device_state.py`'de).
- [ ] Teardown sonrası `--check-clean` temiz.
- [ ] Yeni davranış için Fake senaryosu var.
- [ ] Yeni rule_id `severity_rules.yaml`'da ve rapor şablonunda açıklamasıyla var.

## Ek C — Android'den Tam Projeye Geçiş Notu

Android v1.0 bittiğinde Doküman 3 **Faz 15**'ten devam edilir. Geçişin sorunsuz olması için Android fazları boyunca korunması gerekenler:

1. `BaseDriver` metotları RPC'ye uygun (yalnızca model alır/verir) — A4'te gözden geçir.
2. `Capability` enum'u Windows/iOS değerlerini zaten içeriyor; Android sürücüsü bunları **beyan etmiyor**, hepsi bu.
3. Oracle'ların platforma özel olanları `oracles/android/` alt klasöründe değil, **rule_id ve olay tipiyle** ayrışıyor; Windows'ta aynı `crash.py` `CRASH_MANAGED` olayını (.NET) aynı şekilde işler.
4. Rapor şablonunda Android'e özel bölümler `app.platform == "android"` koşuluyla değil, **verinin varlığıyla** gösterilir (ör. `coverage.declared_screens` boşsa bölüm gizlenir).
