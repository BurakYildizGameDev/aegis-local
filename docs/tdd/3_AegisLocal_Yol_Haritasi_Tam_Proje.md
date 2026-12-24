# AegisLocal — Faz Faz Geliştirme Planı (Tam Proje)

| Alan | Değer |
|---|---|
| **Doküman** | 3 / 4 — Tam proje yol haritası |
| **Sürüm** | 2.1 (araştırma revizyonu) |
| **Tarih** | 9 Aralık 2026 (v2.0: 8 Aralık 2026) |
| **Dayandığı tasarım** | Doküman 1: Tam proje TDD (bölüm numaraları ona atıftır: "TDD-1 §7") |
| **Android'e özel ayrıntılı plan** | Doküman 4 (Faz 0–14'ün daha ince bölünmüş hali) |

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

### 0.1 Fazların yapısı

Toplam **22 faz** (Faz 0 – Faz 20 ve Faz 22), **6 kilometre taşı**:

| Kilometre taşı | Fazlar | Sonuç | Tahmini süre* |
|---|---|---|---|
| **M0 — Temel** | 0–2 | Cihaz olmadan uçtan uca çalışan motor (Fake sürücü) | 2–3 hafta |
| **M1 — v0.1 Android MVP** | 3–8 | Emülatörde keşif + fuzz + stres + çökme yakalama + HTML rapor | 6–8 hafta |
| **M2 — v1.0 Android** | 9–14 | Replay, statik analiz, bileşen fuzz, ağ, kaos, IDOR, CI | 8–10 hafta |
| **M3 — v2.0 Windows** | 15–17 | RPC, Windows sürücüsü, sandbox izolasyonu | 6–8 hafta |
| **M4 — v2.x Uzantılar** | 18–19 | Yerel LLM, iOS | 4–6 hafta |
| **M5 — Topluluk** | 20 | Açık kaynak uygulamalarda bulunan ve düzeltilen gerçek hatalar | Sürekli |

\* Tek geliştirici, haftada ~20–25 saat varsayımıyla kaba tahmin. Gerçek süre hedef uygulamanın karmaşıklığına ve ortam sorunlarına göre değişir. Süreler **taahhüt değil**, sıralama ve büyüklük fikri vermek içindir.

### 0.2 Bağımlılık grafiği

```text
F0 ─► F1 ─► F2 ─► F3 ─► F4 ─► F5 ─► F6 ─► F7 ─► F8 (v0.1)
                                │                 │
                                │                 ├─► F9 (replay)
                                │                 ├─► F10 (statik + bileşen fuzz)
                                │                 └─► F11 (ağ pasif) ─► F12 (kaos) ─► F13 (IDOR)
                                │                                                      │
                                └──────────────────────────────────────────► F14 (v1.0) ◄┘
F14 ─► F15 (RPC) ─► F16 (Windows) ─► F17 (izolasyon, v2.0)
F8  ─► F18 (LLM)   [F14 sonrası önerilir, ama F8'den sonra her zaman eklenebilir]
F10 ─► F19 (iOS)   [statik kısım F10'dan sonra; dinamik kısım F15'ten sonra]
F14 ─► F22 (oyun desteği) ─► F20 (açık kaynak taraması)   [F20 araç yeterince güçlenince]
```

F9, F10 ve F11 birbirinden bağımsızdır ve paralel veya farklı sırayla yapılabilir. F18 (LLM) tamamen opsiyoneldir.

### 0.3 Her faz için ortak "Tamamlandı" tanımı (Definition of Done)

Bir faz, kendi kabul kriterlerine ek olarak şunların **hepsi** sağlanmadan bitmiş sayılmaz:

1. `ruff check`, `ruff format --check`, `mypy` (core/engine/drivers.base için `--strict`), `import-linter` temiz.
2. Tüm birim ve sözleşme testleri yeşil; yeni kod için test var (kritik ayrıştırıcılarda fixture tabanlı).
3. Önceki fazların **tespit testleri** hâlâ geçiyor (gerileme yok).
4. Çekirdek sözleşmelerde (TDD-1 §5) değişiklik yapıldıysa: ADR yazıldı, `SCHEMA_VERSION` gerekiyorsa artırıldı, eski `events.jsonl` fixture'ları hâlâ okunuyor.
5. `CHANGELOG.md` güncellendi; yeni yapılandırma anahtarları `default_profile.yaml`'a yorumlarıyla eklendi.
6. Kullanıcıya görünen yeni hata durumları için anlaşılır mesaj + düzeltme ipucu var.
7. Yeni dış bağımlılık eklendiyse: sürüm aralığı sabit, lisans kontrol edildi, `pip-audit` temiz.

### 0.4 Altın kurallar (sonradan iş çıkarmamak için)

| # | Kural | İhlal edilirse ne olur |
|---|---|---|
| K1 | Motor kodunda `if platform == ...` yok; yetenek bayrakları kullan | Windows/iOS eklenirken motor yeniden yazılır |
| K2 | Sürücü metotları yalnızca Pydantic modeli alır/verir | Windows ajanı (RPC) için arayüz yeniden tasarlanır |
| K3 | Global rastgelelik/zaman yok; `RunContext.rng()` ve `Clock` | Replay ve testler deterministik olmaz |
| K4 | Her gözlem `events.jsonl`'a; rapor yalnızca oradan | Replay/diff/rapor yeniden üretimi imkânsızlaşır |
| K5 | Cihaz ayarı değiştirmeden önce guard'a yaz | Kullanıcının emülatörü bozuk kalır |
| K6 | Oracle şiddet belirlemez | Şiddet değişikliği kod değişikliği gerektirir |
| K7 | Kabuk komutlarına giden her değer tırnaklanır | Fuzz payload'ı aracın kendisinde komut çalıştırır |
| K8 | Aktif ağ isteği yalnızca ScopeGuard'dan geçer | Yetkisiz sisteme saldırı |
| K9 | Dış kütüphaneler adaptör modülü arkasında | Kütüphane güncellemesi her yeri kırar |
| K10 | Her yeni yetenek önce Fake sürücüde bir senaryoyla test edilir | Cihaz testleri yavaş ve kırılgan kalır, hatalar geç bulunur |

### 0.5 Faz faz çalışma şablonu

Her faza başlarken şu yapı önerilir:

```text
Bağlam: AegisLocal projesi. Ekli: Doküman 1 (TDD) ve Doküman 3 (bu plan).
Şu an Faz <N> — <başlık>.
Önceki fazlar tamamlandı; mevcut kod: <repo yapısı veya ilgili dosyalar>.

Görev: Faz <N>'nin "Görevler" listesini uygula.
Kısıtlar:
- TDD-1 §5'teki sözleşmeleri DEĞİŞTİRME; değişiklik gerekiyorsa önce gerekçesiyle öner, ADR taslağı yaz.
- Altın kurallar K1–K10'a uy.
- Her yeni modül için birim testi yaz; ayrıştırıcılar için fixture dosyası ekle.
- Faz sonunda "Kabul kriterleri" listesinin her maddesinin nasıl doğrulandığını göster.
Çıktı: dosya dosya kod + testler + çalıştırma komutları + bilinen eksikler listesi.
```

Büyük fazlarda (F3, F5, F10, F11, F16) fazı Doküman 4'teki alt fazlara bölerek ayrı oturumlarda ilerlemek daha güvenilirdir.

---

## M0 — TEMEL

### Faz 0 — Proje Hazırlığı, Araç Zinciri ve Kararlar

**Amaç:** Kod yazmadan önce iskeleti, kalite kapılarını ve ilk mimari kararları sabitlemek.

**Ön koşul:** Yok.

**Görevler:**
- [ ] Depo oluştur; TDD-1 §4.4 dizin yapısını boş paketlerle (`__init__.py`) kur.
- [ ] `pyproject.toml`: Python ≥ 3.12, bağımlılık grupları (`android`, `network`, `windows`, `ios`, `llm`, `dev`), konsol betiği `aegis = "aegis.cli.app:main"`.
- [ ] `uv` ile kilit dosyası; `uv sync --extra dev` tek komutla geliştirme ortamı.
- [ ] `ruff` (lint+format), `mypy` yapılandırması (core/engine/drivers.base için strict), `pytest` + `pytest-timeout`, `import-linter` sözleşmeleri (TDD-1 §5 modül sınırları).
- [ ] `pre-commit` kancaları.
- [ ] CI iş akışı (GitHub Actions veya eşdeğeri): lint + type + unit test, Python 3.12 ve 3.13 matrisi (+ Windows).
- [ ] `docs/adr/` altında ADR şablonu ve ADR 0001–0005 (Python/Pydantic, serileştirilebilir sürücü arayüzü, events.jsonl tek kaynak, tek thread ana döngü, yetenek bayrakları).
- [ ] `README.md`: amaç, etik kullanım notu, kurulum (henüz "geliştirme aşamasında").
- [ ] `LICENSE` seçimi (bağımlılıklarla uyumlu: mitmproxy MIT, androguard Apache-2.0, uiautomator2 MIT, pywinauto BSD-3).
- [ ] `CHANGELOG.md` (Keep a Changelog formatı).
- [ ] `test-targets/` dizinleri ve `expected_findings.yaml` şablonu (içerik ileriki fazlarda).

**Çıktılar:** Çalışan boş proje, CI yeşil, 5 ADR.

**Kabul kriterleri:**
- `uv sync --extra dev && pytest` boş test takımıyla başarılı.
- `aegis --version` sürüm yazdırıyor.
- `import-linter` bilinçli bir ihlal içeren deneme dalında CI'ı kırıyor (kuralların çalıştığının kanıtı).

**Riskler:** Yok denecek kadar az; asıl risk bu fazı atlamak.

---

### Faz 1 — Çekirdek Sözleşmeler (Core)

**Amaç:** TDD-1 §5'teki tüm veri modellerini, arayüzleri, olay günlüğünü, yapılandırmayı ve yardımcıları; testleriyle birlikte tamamlamak. Bu fazdan sonra sözleşmeler "dondurulur".

**Ön koşul:** Faz 0.

**Görevler:**
- [ ] `core/models.py`: Platform, Capability, Bounds, ElementType, Locator, UIElement, ScreenState, ActionType, Action, ActionResult, TelemetrySnapshot, DeviceEventType, DeviceEvent, TargetSpec, NetworkMode, NetworkSpec, AppInfo, DeviceInfo, ResetLevel, PreflightCheck, PreflightReport.
- [ ] `core/findings.py`: Severity, Confidence, FindingCategory, EvidenceKind, EvidenceRef, ReproInfo, Finding, FindingCandidate (v2.1, ADR 0015).
- [ ] `core/hints.py`: DynamicHints, ComponentHint, IntentFilterHint (v2.1, ADR 0015).
- [ ] `core/events.py`: RunEvent + `EVENT_KINDS` (`technical`, `finding_minimized` dahil; ADR 0016), `EventWriter` (append-only, flush/fsync politikası), `EventReader` (yarım son satırı tolere eder, sürüm kontrolü).
- [ ] `core/errors.py`: hata hiyerarşisi + çıkış kodu eşlemesi.
- [ ] `core/seeds.py`: `derive_seed`, `RunContext.rng(*labels)`.
- [ ] `core/clock.py`: `Clock` protokolü, `SystemClock` (monoton), `FakeClock` (elle ilerletilen).
- [ ] `core/config.py`: Pydantic yapılandırma modelleri (TDD-1 §18.1), katmanlı birleştirme (varsayılan < profil < dosya < ortam < CLI), `${env:VAR}` çözümleme, birleşmiş yapılandırmanın sha256'sı.
- [ ] `core/scope.py`: `scope.yaml` modeli, host eşleme (joker), `ScopeGuard.check(url)`; yetki beyanı doğrulaması.
- [ ] `core/redaction.py`: desen + yapılandırma sırları maskeleme; `***REDACTED:<sha8>***` formatı.
- [ ] `core/fingerprint.py`: TDD-1 §5 "Bulgu Parmak İzi" tablosundaki normalizasyonlar; `FINGERPRINT_VERSION = 1`.
- [ ] `core/rundir.py`: koşu dizini oluşturma, adlandırma, `run.json` yazma, yarım koşu tespiti.
- [ ] `core/registry.py`: sürücü/oracle/strateji kaydı (entry point tabanlı, ileride eklenti için).
- [ ] `drivers/base.py`: `BaseDriver` (TDD-1 §5) + `watch_strings` (varsayılan no-op, ADR 0017).
- [ ] `oracles/base.py`: `Oracle`, `OracleContext`, `CanaryLookup` (FindingCandidate artık core'da).
- [ ] ADR 0006, 0013, 0015, 0016, 0017.
- [ ] `engine/strategies/base.py`: `ExplorationStrategy`.
- [ ] JSON Schema dışa aktarımı: `aegis schema export` → `docs/schemas/*.json` (report, events, config) — dış araçlar için ve sözleşme değişikliğini diff'te görünür kılmak için.
- [ ] `config/default_profile.yaml`, `config/severity_rules.yaml`, `config/scope.example.yaml` ilk sürümleri.

**Testler:**
- Model gidiş-dönüş (model → JSON → model) her model için; `extra="forbid"` bilinmeyen alanı reddediyor.
- `derive_seed` kararlılığı (sabit girdi → sabit çıktı; golden değerler).
- Fingerprint: satır numarası/lambda/adres farkı olan stack trace'ler aynı parmak izi; farklı istisna sınıfı farklı.
- Config birleştirme öncelik sırası; `${env:}` çözümleme; geçersiz değerde anlaşılır hata.
- ScopeGuard: izinli/izinsiz/joker/IP/port vakaları; boş yetki beyanında aktif test reddi.
- Redaction: parola, bearer token, JSON parola alanı maskeleniyor; maskelenmiş çıktı tekrar maskelendiğinde değişmiyor (idempotent).
- EventReader: yarım son satır, boş dosya, bilinmeyen `kind` (ileri uyumluluk: yok sayılır + uyarı).

**Kabul kriterleri:**
- Tüm sözleşme modelleri `mypy --strict` temiz.
- `docs/schemas/` üretildi ve CI'da "şema değişti ama ADR yok" kontrolü (şema dosyası değişirse PR'da ADR dosyası da değişmeli — basit betik).
- Test kapsamı `core/` için ≥ %90.

**Sonraki fazları bozmamak için:**
- Bu fazdan sonra sözleşme alanı **silinmez/yeniden adlandırılmaz**. Gerekirse yeni alan eklenir (varsayılan değerli).
- `ScreenState.elements` bir `tuple`'dır (değişmez); motor kopyalamadan paylaşabilir.

**Riskler:** Aşırı tasarım. Çözüm: yalnızca TDD'de olan alanlar; "belki lazım olur" alanı eklenmez.

---

### Faz 2 — Motor İskeleti ve Fake Sürücü

**Amaç:** Gerçek cihaz olmadan, sahte bir uygulama üzerinde **keşif → aksiyon → olay → oracle → bulgu → JSON rapor** döngüsünün uçtan uca çalışması.

**Ön koşul:** Faz 1.

**Görevler:**
- [ ] `drivers/fake/app_model.py`: YAML'dan ekran/öğe/geçiş/hata modeli (TDD-1 §12.5); hata tetikleyicileri: uzun girdi, belirli payload, rapid tap, rotate, N. ziyaret, bellek artışı (sahte telemetri eğrisi).
- [ ] `drivers/fake/driver.py`: `BaseDriver` gerçekleştirmesi; tüm yetenekleri bildirir; `FakeClock` ile çalışır; olayları iç kuyruğa koyar.
- [ ] `engine/state_machine.py`: TDD-1 §6.1 durumları ve geçişleri; geçersiz geçişte istisna.
- [ ] `engine/budget.py`: süre/aksiyon/ekran başı/bulgu/kurtarma bütçeleri; faz planı (mod → oranlar).
- [ ] `engine/orchestrator.py`: tick döngüsü (TDD-1 §4.3), olay yayını, sinyal işleme (Ctrl+C kademeleri), `try/finally` teardown.
- [ ] `engine/strategies/random_walk.py` (taban strateji).
- [ ] `oracles/crash.py` (yalnızca `CRASH_MANAGED`/`CRASH_NATIVE` olaylarından aday), `oracles/registry.py`.
- [ ] Bulgu yöneticisi: aday → parmak izi → tekilleştirme → `finding` olayı → severity tablosu eşleme.
- [ ] `reporting/json_report.py`: `events.jsonl` → `findings.json` + `report.json` (minimal alanlar, `limitations` dahil).
- [ ] `cli/commands/run.py`: `aegis run --platform fake --artifact tests/fixtures/fake_apps/notes.yaml --duration 60`.
- [ ] `tests/contract/test_driver_contract.py`: parametrik sürücü sözleşme testleri (Fake ile başlar).

**Testler:**
- Fake uygulamada enjekte edilmiş "rotate → crash" hatası, `random_walk` ile seed 1..5'te bulunuyor.
- Aynı seed → bit düzeyinde aynı `events.jsonl` (zaman alanları `FakeClock` sayesinde aynı).
- Ctrl+C simülasyonu: teardown çağrıldı, rapor üretildi.
- Bütçe: 60 s süre `FakeClock`'ta 60 s'de bitiyor; ekran başı aksiyon sınırı uygulanıyor.
- Aynı çökme 10 kez → 1 bulgu, `occurrences=10`.

**Kabul kriterleri:**
- `aegis run --platform fake ...` < 5 s gerçek zamanda tamamlanıyor ve `report.json` üretiyor.
- Determinizm testi CI'da her commit'te koşuyor.

**Sonraki fazları bozmamak için:** Orkestratör sürücüye yalnızca `BaseDriver` metotlarıyla erişir; Fake sürücüye özel kısayol yok.

**Riskler:** Fake modelin gerçekçi olmaması. Kabul edilebilir: amaç motor mantığını test etmek, cihaz davranışını değil.

---

## M1 — v0.1 ANDROID MVP

> Faz 3–8'in her biri Doküman 4'te 1–2 alt faza bölünmüş, dosya ve fonksiyon düzeyinde ayrıntılandırılmıştır. Burada özet ve kabul kriterleri verilir.

### Faz 3 — Android Sürücüsü: Bağlantı, Kurulum, UI ve Girdi

**Amaç:** Emülatörde bir APK'yı kurup açan, ekranı okuyan ve tüm temel aksiyonları uygulayan Android sürücüsü.

**Ön koşul:** Faz 2.

**Görevler (özet; ayrıntı Doküman 4 Faz 3–4):**
- [ ] `adb.py`: güvenli komut katmanı (liste argümanlar, `shlex.quote`, zaman aşımı, hata sınıflandırma, yeniden bağlanma).
- [ ] `emulator.py`: AVD başlatma (GUI/headless), açılış bekleme, snapshot kaydet/yükle, sahiplik takibi.
- [ ] `device_state.py`: ayar değişikliği + guard + tersten geri yükleme + `aegis doctor --restore`.
- [ ] `install.py`: APK/split kurulum, meta veri, uyumluluk, hata kodları.
- [ ] `ui.py`: `dump_hierarchy` → `ScreenState`, öznitelik ve tip eşlemesi, ön plan tespiti, ağaç var mı, güvenli pencere, CLI dump yedeği.
- [ ] `input.py`: TDD-2 §6.6 aksiyon tablosu (RAPID_TAP gerçek aralık ölçümü dahil).
- [ ] `system_dialogs.py`: çökme/ANR/izin diyaloğu tanıma ve politika.
- [ ] `driver.py`: yetenekler, preflight, `setup/launch/teardown`.
- [ ] `aegis devices`, `aegis doctor --platform android`.
- [ ] **AegisTarget v1:** Login, Main (Compose), Editor, Settings ekranları + T01 (uzun başlık çökmesi) ve T03 (rotate çökmesi).

**Kabul kriterleri:**
- Sözleşme testleri Android sürücüsünde (gecelik, emülatörle) geçiyor.
- `aegis run --platform android --artifact AegisTarget.apk --duration 120 --mode quick` emülatörde çalışıyor, en az 5 farklı ekran görüyor, teardown sonrası guard'daki tüm ayarlar orijinal değerde.
- Tırnaklama testi: zararlı payload listesi (`'`, `"`, `` ` ``, `$()`, `;`, `&&`, `|`, `\n`) cihaz kabuğunda literal kalıyor.
- Ağaç okuma p95 < 1.2 s (API 34 x86_64, KVM).

**Riskler:** uiautomator2 sürüm uyumsuzlukları; emülatör kararsızlığı. Azaltma: adaptör modülü, CLI dump yedeği, watchdog.

---

### Faz 4 — Android Olayları, Telemetri ve Kararlılık Oracle'ları

**Amaç:** Çökme, native çökme, ANR, süreç ölümü ve bellek trendini güvenilir biçimde yakalamak.

**Ön koşul:** Faz 3.

**Görevler:**
- [ ] `logcat.py`: üç okuyucu thread (crash, events, main), PID haritası, yeniden bağlanma, ayrıştırıcılar, çift sayım birleştirme.
- [ ] `exit_info.py`: `dumpsys activity exit-info` toleranslı ayrıştırıcı (API 30/33/34 fixture).
- [ ] `telemetry.py`: meminfo (PSS, heap, Activities), CPU, thread, fd (debug).
- [ ] Oracle'lar: `crash.py` (genişlet), `anr.py`, `process_death.py`, `memory_trend.py`, `cpu_hang.py`.
- [ ] Cihaz saati ofseti ölçümü ve olay zamanlarının host saatine çevrilmesi.
- [ ] Zaman korelasyonu: çökmeye `correlation_window_s` içindeki aksiyonların bağlanması.
- [ ] AegisTarget: T02 (ANR), T04 (native), T05 (sızıntı) eklenir.

**Kabul kriterleri:**
- T01–T05, doğrudan tetikleme testlerinde (hedefli aksiyonla) %100 yakalanıyor.
- Logcat akışı bilinçli olarak öldürüldüğünde (test: `adb kill-server`) çökme exit-info ile yine yakalanıyor ve rapora "log akışı kesintisi" sınırlaması yazılıyor.
- Aynı çökme crash buffer + `am_crash` → tek olay.

---

### Faz 5 — Keşif, Ekran Soyutlama, Kurtarma ve Ön Koşul Akışları

**Amaç:** Uygulamayı akıllıca gezen, takıldığında kendini kurtaran, login arkasına geçebilen motor.

**Ön koşul:** Faz 4.

**Görevler:**
- [ ] `screen_abstraction.py`: L0–L3, metin normalizasyonu, uyarlamalı inceltme (karar olaya yazılır).
- [ ] `screen_graph.py`: düğüm/kenar, geri dönüş yolu (BFS), `screen_graph.json`.
- [ ] Stratejiler: `unvisited_first` (varsayılan), `weighted_novelty`, `coordinate_grid` (algısal hash ile).
- [ ] Tehlikeli/yasak aksiyon desenleri; izinli yabancı uygulamalar.
- [ ] `recovery.py`: TDD-1 §11.1 kurtarma merdiveni, çökme döngüsü koruması.
- [ ] `setup_flows.py`: deklaratif akış yürütücü, `expect` koşulları, `secret: true` maskeleme, `when` tetikleyicileri.
- [ ] Reset seviyeleri sürücüde: RESTART, CLEAR_DATA (+izin yeniden verme), REINSTALL, SNAPSHOT.
- [ ] Oracle'lar: `ui_stuck.py`, `error_dialog.py`.
- [ ] Kapsam metrikleri: ekran sayısı, Activity kapsama oranı.
- [ ] AegisTarget: T14'ün dinamik kısmı (login arkası gizli çökme) için login akışı.

**Kabul kriterleri:**
- AegisTarget'ta 10 dakikalık keşifte `unvisited_first`, `random_walk`'tan ≥ %30 daha fazla ekran hash'i buluyor (3 seed ortalaması).
- Login setup flow ile login arkasındaki ekranlara ulaşılıyor; CLEAR_DATA sonrası flow otomatik yeniden çalışıyor.
- Çökme döngüsü senaryosu (Fake'te) koşuyu sonsuz döngüye sokmuyor.
- Uygulamadan çıkış (tarayıcı açma) 3 aksiyon içinde geri dönülüyor.

---

### Faz 6 — Fuzzing Motoru, Payload Kütüphanesi ve Canary Sistemi

**Amaç:** Giriş alanlarını tipine göre anlamlı ve tekrarlanabilir biçimde fuzz etmek; canary ile gizlilik sızıntılarını yakalamak.

**Ön koşul:** Faz 5.

**Görevler:**
- [ ] `payloads.py`: `fuzz_payloads.yaml` yükleme/doğrulama, üreteçler (repeat, unicode_mix, template, canary), `ui_injectable` filtresi, `aegis payloads validate`.
- [ ] `field_inference.py`: TDD-1 §8.1 sinyalleri (Android `inputType`, hint, etiket, TR+EN anahtar kelimeler).
- [ ] `fuzzer.py`: alan × payload planı, form gönderimi, geçerli değer sözlüğü, `text_after` geri okuma, inline fuzz.
- [ ] `canary.py`: canary üretimi (deterministik), `CanaryRegistry`, Aho-Corasick eşleştirici.
- [ ] Oracle'lar: `input_length.py`, `canary_leak.py` (logcat), `storage_plaintext.py`.
- [ ] Android `storage.py`: `run-as` ile prefs/db/files tarama, sqlite içinde canary arama.
- [ ] AegisTarget: T07 (log'a parola), T08 (prefs'e parola), negatif kontrol (EncryptedSharedPreferences).

**Kabul kriterleri:**
- T01, T07, T08 standard modda 3 seed'in 3'ünde bulunuyor.
- Negatif kontrol: EncryptedSharedPreferences'taki parola için bulgu **yok**.
- Payload'lar replay için yeniden üretilebilir (aynı `payload_id` + seed → aynı bayt dizisi).

---

### Faz 7 — Stres (Chaos Monkey) Modu

**Amaç:** Yarış durumu, yaşam döngüsü ve süreç ölümü sonrası geri yükleme hatalarını yakalamak.

**Ön koşul:** Faz 6.

**Görevler:**
- [ ] `stress.py`: rapid tap (gönderim adaylarına öncelik), işlem sırasında rotate, background/foreground, hızlı BACK, bellek baskısı, **süreç ölümü + geri yükleme** (Android `am kill`).
- [ ] Gerçekleşen zamanlama ölçümü ve raporlanması.
- [ ] Mod profilleri (`quick/standard/aggressive`) stres parametrelerini içerir.
- [ ] AegisTarget: T03 doğrulama, T16 (process death restore).

**Kabul kriterleri:**
- T03 ve T16 aggressive modda 3 seed'in en az 2'sinde bulunuyor.
- Rapor "hedeflenen/gerçekleşen rapid tap aralığı" bilgisini gösteriyor.

---

### Faz 8 — Kanıt Deposu, Tekilleştirme ve HTML Rapor → **v0.1**

**Amaç:** Kanıtlı, okunabilir, paylaşılabilir rapor ve ilk kullanılabilir sürüm.

**Ön koşul:** Faz 7.

**Görevler:**
- [ ] `evidence/store.py`: içerik adresli depo, halka tampon, kalıcılaştırma, disk kotası.
- [ ] `evidence/log_window.py`: zaman penceresi log kesiti (maskelenmiş).
- [ ] Kanıt isteklerinin (`evidence_requests`) karşılanması.
- [ ] `reporting/builder.py`: events → rapor modeli (tek yer).
- [ ] `reporting/html_report.py` + Jinja2 şablonu: TDD-1 §16.3 bölümleri, autoescape, tek dosya, yazdırma CSS'i, bellek zaman çizelgesi (satır içi SVG), keşif haritası.
- [ ] `aegis report <run_dir>` (raporları yeniden üretme).
- [ ] `limitations` alanının otomatik doldurulması (ağ kapalı, depolama incelemesi yok, log kesintisi vb.).
- [ ] Kullanıcı dokümantasyonu: kurulum, ilk koşu, rapor okuma.
- [ ] **Sürüm v0.1.0** etiketi.

**Kabul kriterleri:**
- HTML rapor çevrimdışı tarayıcıda açılıyor; harici istek yok (tarayıcı geliştirici araçlarıyla doğrulanır).
- XSS payload'ı içeren bulgu raporda **metin** olarak görünüyor, çalışmıyor.
- 30 dakikalık aggressive koşuda kanıt dizini kota içinde.
- v0.1 tespit matrisi: T01–T05, T07, T08, T03, T16 → en az %85.

---

## M2 — v1.0 ANDROID

### Faz 9 — Replay, Minimizasyon ve Koşu Karşılaştırma

**Amaç:** Her bulguyu yeniden üretmek, repro zincirini kısaltmak, koşular arası gerilemeyi görmek.

**Ön koşul:** Faz 8.

**Görevler:**
- [ ] `engine/replay.py`: TDD-1 §17.1 akışı; `strict`/`tolerant`; sapma raporu; yeni koşu dizini.
- [ ] `engine/minimizer.py`: ddmin, deneme ve süre bütçesi, snapshot hızlandırma.
- [ ] `aegis replay`, `aegis minimize`, `aegis diff` (parmak izine göre yeni/kapanan/süren).
- [ ] HTML'de "minimal adımlar" ve "replay durumu" rozetleri.

**Kabul kriterleri:**
- T01, T03, T10 bulguları replay ile 5 denemenin en az 4'ünde yeniden üretiliyor.
- T01 için minimizasyon repro zincirini ≥ %70 kısaltıyor.
- `aegis diff` iki koşu arasında düzeltilmiş bir hatayı "kapanan" olarak gösteriyor.

---

### Faz 10 — Statik Analiz (APK) ve Bileşen / Deep Link Fuzzing

**Amaç:** Paket içi yapılandırma ve kod sorunlarını bulmak; statik bulguları dinamik testlere hedef olarak aktarmak.

**Ön koşul:** Faz 8 (Faz 9'dan bağımsız).

**Görevler:**
- [ ] `static/base.py`: `StaticAnalyzer`, `StaticResult`, `DynamicHints`; güvenli ZIP açma.
- [ ] `static/secrets.py`: desenler, entropi, placeholder listesi, kısmi değer gösterimi.
- [ ] `static/android_apk.py` + `android_rules/`: TDD-2 §8.2 kural kataloğu; exported tespiti mantığı; NSC ayrıştırma; `manifest` ve `full` derinlik; zaman sınırı.
- [ ] `aegis static` komutu; SARIF çıktısının ilk hali.
- [ ] `engine/component_fuzzer.py`: exported Activity/Service/Receiver/Provider ve deep link fuzz (TDD-2 §9); `payloads/intent_extras.yaml`.
- [ ] Android `components.py`: `am start/startservice/broadcast`, `content query/read` sarmalayıcıları (tırnaklama!).
- [ ] Oracle'lar: `CMP-CRASH-001`, `CMP-PROV-001`, `DL-REDIR-001`; statik bulguların dinamik doğrulamayla güven yükseltmesi.
- [ ] AegisTarget: T10, T11, T13, T14, T15.

**Kabul kriterleri:**
- T10, T11, T13, T14, T15 bulunuyor.
- Kütüphane paketleri hariç tutulduğunda AegisTarget üzerinde yanlış pozitif ≤ 3 (manuel inceleme listesi).
- Büyük bir açık kaynak APK'da (ör. 50 MB) `manifest` derinliği < 15 s, `full` zaman sınırına uyuyor ve kısmi sonuç üretiyor.

---

### Faz 11 — Ağ Katmanı: Pasif Yakalama, Uç Nokta Haritası ve Ağ Oracle'ları

**Amaç:** Uygulama trafiğini güvenilir biçimde yakalamak, API haritasını çıkarmak ve UI-ağ korelasyonlu bulgular üretmek.

**Ön koşul:** Faz 8.

**Görevler:**
- [ ] `network/proxy_manager.py`: ayrı süreçte mitmproxy, boş port, koşuya özel CA confdir, sağlık kontrolü, kapanış merdiveni.
- [ ] `addon_recorder.py`: `FlowSummary` üretimi (maskeleme, gövde kesitleri, canary arama), `flows.jsonl` + `flows.mitm`, `tls_failed_client` olayları.
- [ ] `flow_model.py`, `endpoint_map.py` (yol şablonlama), `schema_infer.py` (genson → OpenAPI 3.1).
- [ ] Android ağ modları: `system_proxy` (adb reverse + http_proxy, guard'lı), `wireguard` (yapılandırma üretimi + yönerge).
- [ ] Android `cert.py` + `aegis cert export` (android-res, pem, der), `system_store_root` (API ≤ 33), `apex_inject` (deneysel bayrak arkasında).
- [ ] Çalışma zamanı yakalama doğrulaması (TDD-2 §7.4) ve `limitations`.
- [ ] Oracle'lar: `cleartext.py`, `duplicate_request.py`, `server_error.py`, `reflection.py`, `tls_failure.py`, `canary_leak` ağ kanalı (`PRIV-3P-001`).
- [ ] `aegis net record`.
- [ ] AegisTarget backend (FastAPI) + T06, T09; AegisTarget debug build'inde debug-overrides.

**Kabul kriterleri:**
- AegisTarget debug build'i ile HTTPS akışları görünüyor, `NET-TLS-001` yok (negatif kontrol).
- Release build'de (debug-overrides yok) `NET-TLS-001` + açık sınırlama mesajı.
- T06, T09 bulunuyor; `openapi.json` AegisTarget backend'inin tüm kullanılan uç noktalarını içeriyor.
- Proxy süreci öldürüldüğünde ana koşu çökmüyor; ağ oracle'ları devre dışı kalıyor ve rapora yazılıyor.

---

### Faz 12 — Ağ Kaosu ve Offline Mock

**Amaç:** Sunucu yanıtlarını bozarak istemci dayanıklılığını ölçmek; backend olmadan çalışabilmek.

**Ön koşul:** Faz 11.

**Görevler:**
- [ ] `addon_chaos.py`: TDD-1 §14.3 kural motoru (eşleşme, olasılık, alt tohum, efektler); kural kuyruğu IPC.
- [ ] `NET_CHAOS` fazı (kaos yalnızca bu fazda aktif).
- [ ] `chaos_resilience.py` oracle'ı (pencere, orijinal + mutasyonlu yanıt kanıtı).
- [ ] `addon_replay.py`: kayıttan yanıt (anahtar: method + template + opsiyonel gövde hash'i), `passthrough/404/502` politikası.
- [ ] (Opsiyonel) `mock_server.py` FastAPI durumlu mock — yalnızca ihtiyaç kanıtlanırsa.
- [ ] `--enable-proxy-chaos`, `--offline-mock <flows.mitm>` CLI bayrakları.
- [ ] AegisTarget: T12.

**Kabul kriterleri:**
- T12 bulunuyor; kanıtta silinen alan adı ve istisna eşleşmesi görünüyor.
- Aynı seed ile kaos kararları aynı (akış sırası aynı kaldığı sürece).
- Offline mock ile backend kapalıyken keşif, kayıttaki ekranlara ulaşabiliyor.

---

### Faz 13 — Yetkilendirme (IDOR) Modülü ve Kapsam Koruması

**Amaç:** İki kullanıcı arasında yetki ihlallerini **güvenli ve izinli** biçimde test etmek.

**Ön koşul:** Faz 11 (Faz 12'den bağımsız).

**Görevler:**
- [ ] `network/scope_guard.py`: tüm aktif isteklerin geçtiği tek kapı; `httpx` istemcisine sarmalanmış.
- [ ] `authz/sessions.py`: kimlik materyali çıkarımı (başlık, cookie, JSON token alanları), A/B oturumları.
- [ ] `authz/planner.py`: kaynak taşıyan istek seçimi, yöntem filtresi, plan çıktısı (`--dry-run`).
- [ ] `authz/executor.py`: 3 varyant (A, B, kimliksiz), hız sınırı, en fazla istek.
- [ ] `authz/comparator.py`: canary tabanlı kesin karar, JSON benzerliği (anahtar-değer normalize), sonuç tablosu.
- [ ] `aegis authz` komutu; rapora "test edilen uç noktalar" tablosu.
- [ ] Negatif güvenlik testleri: scope dışı host → `ScopeViolation`, yetki beyanı boş → başlamıyor, `allow_mutating_methods: false` iken PUT/DELETE planda yok.
- [ ] AegisTarget backend: T17, T18.

**Kabul kriterleri:**
- T17 CONFIRMED (canary ile), T18 bulunuyor.
- Negatif güvenlik testlerinin hepsi geçiyor (CI'da zorunlu).
- `--dry-run` hiçbir ağ isteği göndermiyor (test: yerel sahte sunucu istek sayacı = 0).

---

### Faz 14 — CI Entegrasyonu, Paketleme ve Sertleştirme → **v1.0**

**Amaç:** Android sürümünü güvenilir, kurulabilir ve CI'da çalışır hale getirmek.

**Ön koşul:** Faz 9–13.

**Görevler:**
- [ ] `reporting/sarif.py` (tam), `reporting/junit.py`; `--fail-on <severity>` ve çıkış kodları.
- [ ] Docker imajı (Python + SDK + emülatör + API 34 imajı), KVM ile başsız çalışma.
- [ ] Örnek CI iş akışı: emülatör başlat → `aegis run --mode quick` → artifact yükleme → SARIF.
- [ ] `suppressions.yaml`: parmak izi veya kural bazlı bastırma (gerekçe zorunlu alan).
- [ ] Uzun koşu dayanıklılığı: 2 saatlik koşu (bellek sızıntısı yok, disk kotası, log döndürme).
- [ ] Performans ölçümleri `run.json.timings`; TDD-2 §17 bütçeleriyle karşılaştırma.
- [ ] Hata mesajları gözden geçirme; `aegis doctor` tüm bilinen ortam sorunları için ipucu.
- [ ] Kullanıcı kılavuzu tamamlanır (yapılandırma referansı otomatik üretilir: config modelinden Markdown).
- [ ] Tam tespit matrisi E2E (TDD-2 §16.4).
- [ ] **Sürüm v1.0.0**.

**Kabul kriterleri:**
- Temiz bir Linux makinede README adımlarıyla 30 dakika içinde ilk rapor alınabiliyor.
- Tespit matrisi: T01–T18'in ≥ %85'i, 3 seed'in 2'sinde; negatif listeden hiçbiri.
- 2 saatlik koşuda aracın kendi RSS'i < 1 GB ve sabit.
- CI örnek iş akışı yeşil.

---

## M3 — v2.0 WINDOWS

### Faz 15 — Sürücü RPC Protokolü ve Platform Bağımsızlığı Denetimi

**Amaç:** Sürücüleri ayrı süreçte/makinede çalıştırabilmek; Windows'a geçmeden önce motorun gerçekten platformdan bağımsız olduğunu kanıtlamak.

**Ön koşul:** Faz 14.

**Görevler:**
- [ ] `drivers/rpc/protocol.py`: JSON-RPC 2.0 mesaj modelleri; her `BaseDriver` metodu için istek/yanıt; hata kodları ↔ `AegisError` alt sınıfları; sürüm el sıkışması (`protocol_version`, `schema_version`).
- [ ] `drivers/rpc/server.py`: herhangi bir `BaseDriver`'ı TCP (loopback/sanal ağ) üzerinden sunar; token doğrulama; tek istemci; çağrı zaman aşımı.
- [ ] `drivers/rpc/client.py`: `RpcDriverClient(BaseDriver)`; yeniden bağlanma; büyük dosyalar için paylaşılan klasör protokolü (`capture_screenshot` yolu döner).
- [ ] `aegis agent serve --driver fake --port 0 --token-file x`.
- [ ] Sözleşme testlerinin RPC üzerinden Fake sürücüyle koşması (`FakeDriver` ↔ RPC ↔ motor).
- [ ] **Platform bağımsızlığı denetimi:** `engine/`, `oracles/` (platforma özel adlandırılmış olanlar hariç), `reporting/` içinde Android'e özgü kavram araması (`logcat`, `adb`, `Activity`, `package`) — bulunanlar yetenek/metadata'ya taşınır. Bu bir **temizlik** fazıdır.
- [ ] ADR 0011 (Windows ajan mimarisi).

**Kabul kriterleri:**
- Fake sürücü RPC üzerinden tüm motor entegrasyon testlerini geçiyor; determinizm korunuyor.
- RPC bağlantısı ortada koparıldığında motor `DeviceUnavailable` → kurtarma → başarısızsa düzgün teardown + rapor.
- Denetim sonrası `engine/` içinde Android'e özgü import veya string kalmadı (basit CI betiği ile zorlanır).

---

### Faz 16 — Windows Sürücüsü (İzolasyonsuz Mod) ve PE Statik Analizi

**Amaç:** Windows masaüstü uygulamalarını aynı motorla test etmek.

**Ön koşul:** Faz 15.

**Görevler:**
- [ ] `drivers/windows/uia.py`: pywinauto UIA backend; süreç pencereleri; `ControlType` → `ElementType`; `AutomationId`/`Name` → Locator; derinlik/öğe/zaman sınırları.
- [ ] `drivers/windows/process.py`: başlatma (çalışma dizini, argümanlar), psutil canlılık, çıkış kodu/NTSTATUS çözümleme, alt süreçler.
- [ ] Aksiyon eşleme: TAP (`click_input` veya `invoke()` — Invoke pattern tercih), INPUT_TEXT (ValuePattern `set_value`, yedek `type_keys` kaçışlı), CLEAR_TEXT, SCROLL, KEY, BACK (yapılandırılabilir), BACKGROUND/FOREGROUND (minimize/restore), RAPID_TAP (`SendInput` döngüsü + zaman ölçümü), RESET seviyeleri (RESTART, CLEAR_DATA = yapılandırılmış AppData yollarını silme, REINSTALL = taşınabilir klasörü yeniden kopyalama).
- [ ] `drivers/windows/wer.py`: LocalDumps kayıt defteri anahtarı (guard'lı), döküm klasörü izleme; Event Log okuma (ID 1000/1002/1026) — `win32evtlog` veya `wevtutil qe` ile.
- [ ] Telemetri: Private Bytes, RSS, handle sayısı, GDI/USER nesneleri (`GetGuiResources`), thread sayısı, CPU.
- [ ] Donma tespiti: `IsHungAppWindow` + `SendMessageTimeout`.
- [ ] Sistem diyaloğu eşdeğerleri: WER "program çalışmayı durdurdu" penceresi, "Yanıt vermiyor" başlık eki, UAC (bloklayıcı — preflight'ta yönetici gerektiren uygulama uyarısı).
- [ ] `static/windows_pe.py`: TDD-1 §13.3 kuralları (`pefile`), .NET tespiti (`dnfile`), string çıkarma (ASCII + UTF-16LE) → sır tarayıcı.
- [ ] Windows canary kanalları: `%APPDATA%`, `%LOCALAPPDATA%`, uygulama klasörü, Event Log, OutputDebugString (opsiyonel, DbgView benzeri yakalayıcı).
- [ ] `isolation: none` modu (açık onay + uyarı).
- [ ] **AegisTargetWin** (WinForms veya WPF): uzun girdi çökmesi, GDI/handle sızıntısı, donma butonu, erişim ihlali, AppData'ya düz parola, ASLR kapalı derleme seçeneği; `expected_findings_win.yaml`.

**Kabul kriterleri:**
- Sözleşme testleri Windows sürücüsünde geçiyor (Windows CI runner'ında).
- AegisTargetWin tespit matrisinin ≥ %80'i.
- Motor kodunda **hiçbir değişiklik** gerekmedi (gerektiyse: bu bir F15 kaçağıdır; ADR ile kayıt).
- PE statik kuralları bilinen bayraklı/bayraksız test ikilileri üzerinde doğru.

**Riskler:** UIA ağaçlarının büyüklüğü/yavaşlığı (özellikle WPF DataGrid, Electron). Azaltma: sınırlar; Electron uygulamaları için Chromium erişilebilirliği notu.

---

### Faz 17 — Windows İzolasyonu (Sandbox / Hyper-V Ajanı) ve Windows Ağı → **v2.0**

**Amaç:** Hedef uygulamayı ana sistemden izole çalıştırmak; Windows trafiğini yakalamak.

**Ön koşul:** Faz 16.

**Görevler:**
- [ ] `drivers/windows/agent_main.py`: Sandbox/VM içinde çalışan giriş noktası (`aegis agent serve --driver windows`).
- [ ] Ajan paketleme: gömülü Python dağıtımı + bağımlılıklar → `aegis-agent-win.zip`; sürüm el sıkışması.
- [ ] `drivers/windows/sandbox.py`: `.wsb` üretimi (paylaşılan klasörler: ajan, hedef, çıktı; `LogonCommand` ile ajan başlatma; ağ ayarı), Sandbox başlatma/kapatma, ajan hazır bekleme, token aktarımı.
- [ ] Hyper-V modu: VM başlatma/durdurma, checkpoint'e dönme (`Restore-VMSnapshot` PowerShell), port yönlendirme/ağ yapılandırması belgeleri; `RESET_SNAPSHOT` yeteneği.
- [ ] Ağ: mitmproxy `local_capture` modu (izolasyonsuz/VM içi), Sandbox içinde WinINET proxy + yalnızca sandbox'ın kullanıcı köküne CA.
- [ ] Windows'ta kanıtların paylaşılan klasör üzerinden aktarımı.
- [ ] Kullanıcı belgeleri: Windows sürümü gereksinimleri (Sandbox: Pro/Enterprise/Education), Hyper-V kurulumu.
- [ ] **Sürüm v2.0.0**.

**Kabul kriterleri:**
- Sandbox modunda AegisTargetWin tespit matrisi izolasyonsuz moddakiyle aynı (± 1 madde).
- Sandbox açılış + ajan hazır < 60 s.
- Host'un sertifika deposu ve kayıt defteri koşudan önce ve sonra aynı (otomatik karşılaştırma betiği).

---

## M4 — v2.x UZANTILAR

### Faz 18 — Opsiyonel Yerel LLM Danışmanı

**Amaç:** Çok adımlı formları geçmeyi kolaylaştırmak ve raporları kök neden önerileriyle zenginleştirmek; deterministik çekirdeği bozmadan.

**Ön koşul:** Faz 8 (Faz 14 sonrası önerilir).

**Görevler:**
- [ ] `llm/ollama_client.py`: yalnızca loopback (URL doğrulaması), `/api/chat`, `format` ile JSON şema, zaman aşımı, model var mı kontrolü (`/api/tags`).
- [ ] `llm/schemas.py`: form doldurma ve rapor zenginleştirme çıktı şemaları (Pydantic).
- [ ] `llm/cache.py`: istem hash'i → yanıt önbelleği; `llm_call` olayı (istem hash'i + yanıt) → replay LLM'siz.
- [ ] `llm/advisor.py`: görev 1 (form), görev 2 (rapor), opsiyonel görev 3 (VLM ile ağaçsız ekran bölge önerisi).
- [ ] `strategies/llm_assisted.py`.
- [ ] Rapor: `llm_notes` alanı "AI tarafından üretildi" etiketiyle, ayrı stil.
- [ ] Gizlilik: istemlere maskelenmiş içerik; `secret: true` değerler asla.
- [ ] `aegis doctor --llm`.

**Kabul kriterleri:**
- LLM kapalıyken hiçbir kod yolu `llm/` modülünü içe aktarmıyor (lazy import testi).
- Ollama kapalı/yanıtsızken koşu aynı sonuçla (deterministik yedek) tamamlanıyor.
- AegisTarget'ta çok adımlı bir form (ör. 5 alanlı kayıt + doğrulama) LLM ile ≥ 2 kat daha sık geçiliyor (A/B, 5 seed).
- LLM'li koşunun replay'i Ollama olmadan aynı aksiyonları üretiyor.

---

### Faz 19 — iOS: Statik IPA Analizi ve macOS Simülatör Sürücüsü

**Amaç:** iOS uygulamalarını statik olarak her platformda, dinamik olarak macOS'ta test etmek.

**Ön koşul:** Statik kısım için Faz 10; dinamik kısım için Faz 15.

**Görevler — Statik (19a):**
- [x] `static/ios/`: güvenli açma, `Info.plist` (`plistlib`), `embedded.mobileprovision` (CMS içinden plist çıkarma), entitlements, URL şemaları (deep link ipucu), ATS kuralları.
- [x] Mach-O analizi (kendi okuyucumuz, ADR 0051; `LIEF` yerine): PIE, stack canary, ARC, şifreleme bilgisi, zayıf API import'ları; universal (fat) ikili desteği.
- [x] Sır tarayıcı: ikili string'leri + `.plist`/`.json`/`.strings` kaynakları.
- [x] TDD-1 §13.4 kuralları; `aegis static --artifact x.ipa`.

**Görevler — Dinamik (19b, yalnızca macOS):**
- [x] `drivers/ios/simctl.py`: cihaz listesi, boot, install (`.app`), launch/terminate, ekran görüntüsü, `openurl` (deep link), `privacy grant`, uygulama veri dizini (`get_app_container`).
- [x] `drivers/ios/wda.py`: WebDriverAgent (hazır derleme, kendi istemcimiz; ADR 0052); kaynak ağacı → `ScreenState` (XCUIElementType eşlemesi).
- [x] Olaylar: `log stream` (predicate), `DiagnosticReports/*.ips` izleme (çökme), süreç canlılığı.
- [ ] Ağ: macOS sistem proxy'si (guard'lı, `networksetup`) + simülatör CA (`simctl keychain add-root-cert`).
- [x] Yetenekler: ROTATE ✓, BACK ~ (gezinme çubuğu geri butonu sezgisi), RESET_SNAPSHOT ✗, CLEAR_DATA ✓ (uninstall/install).
- [x] iOS hedef uygulaması (küçük UIKit, bilinen beş hatayla): `test-targets/ios/surucu`.

**Kabul kriterleri:**
- 19a: bilinen bayraklı test IPA'larında kurallar doğru; Linux/Windows'ta çalışıyor.
- 19b: Sözleşme testleri iOS simülatör sürücüsünde geçiyor; motor kodunda değişiklik yok.
- Belgeler: macOS/Xcode gereksinimleri, gerçek cihaz desteğinin olmadığı açıkça yazılı.

---

## M5 — TOPLULUK

### Faz 20 — Açık Kaynak Uygulama Taraması ve Sorumlu Bildirim

**Durum:** Beklemede. Önce araç geliştirilip iyileştirilecek (karar: 2026-12-23).

**Amaç:** Açık kaynak uygulamaları AegisLocal ile tarayıp doğrulanmış hataları geliştiricilerine bildirmek. İki kazanç: elenen her
yanlış alarm kuralları iyileştirir; kabul edilen her rapor aracın işe yaradığını gösterir.

**Ön koşul:** Faz 14. Android ile başlanır; Windows ve iOS kendi sürücüleri olgunlaştıkça eklenir.

**Kurallar:**
- Uygulamalar yalnızca kendi emülatör ve makinelerimizde çalışır. Projelerin ya da üçüncü tarafların sunucularına saldırı denemesi yapılmaz.
- Toplu ya da otomatik mail ve issue gönderilmez. Her rapor elle doğrulanır ve gönderilmeden önce proje sahibince onaylanır.
- Güvenlik açığı yalnızca gizli kanaldan bildirilir: projenin `SECURITY.md` dosyası ya da GitHub'ın gizli bildirimi. Ayrıntı, düzeltme
  yayımlanana ya da süre (varsayılan 90 gün) dolana kadar yayımlanmaz; bu depoya da yazılmaz.
- Sıradan çökme, projenin issue kurallarına uygun olarak açık issue ile, mümkünse düzeltme PR'ıyla bildirilir.

**Görevler:**
- [ ] Önceki gerçek uygulama turlarının bulgularını gözden geçirme: bildirmeye değer olan var mı.
- [ ] 10–20 aktif proje seçme: son 6 ayda sürüm, açık bildirim kanalı, test etmeye izin veren lisans ve katkı kuralları.
- [ ] Bulgu başına doğrulama: en az 2 kez yeniden üretme, en kısa adımlar, kaynak kodda neden, en yeni sürümde hâlâ var mı.
- [ ] Rapor şablonu: ortam, adımlar, beklenen/gerçekleşen, yığın, önerilen düzeltme; kişisel veri ve sır içermez.
- [ ] Yanlış alarmları kural düzeltmesine ve gerileme testine çevirme.
- [ ] İzin verilen ve düzeltilmiş hatalar için "AegisLocal ile bulundu" listesi (README).

**Kabul kriterleri:**
- Gönderilen her rapor bağımsız olarak yeniden üretilebiliyor; yanlış alarm olarak kapatılan rapor oranı ≤ %10.
- En az 5 rapor geliştiricilerce kabul edilmiş ya da düzeltilmiş.
- Turda görülen her yanlış alarm türü için kural düzeltmesi ya da gerekçeli kayıt var.

---

### Faz 22 — Oyun Desteği

**Durum:** Başladı (2026-12-24). Faz 20'den önce yapılır: taramaya oyunlar da girebilsin.

**Amaç:** Düğmelerini sisteme bildirmeyen oyunlarda da menülere ulaşmak ve oyuna özgü hataları yakalamak. Araç bulmaca çözmeyi ya
da bölüm geçmeyi öğrenmez; menüleri, geçişleri ve dayanıklılığı sınar.

**Kurallar:** Yalnız açık kaynak ya da kendi oyunlarımız, önce çevrimdışı olanlar. Çevrimiçi oyun sunucularına dokunulmaz, hile ya da
koruma aşma yapılmaz.

- **22a — Görüntüyle gezinme** (ADR 0056)
  - [x] Düğme, menü satırı ve tahta karesini görüntüden bulma
  - [x] Tahtadaki hamleyi yeni ekran saymayan kimlik
  - [x] Puzzles turunda açılan oyun sayısı artıyor (çevrimdışı 11 → 16, çevrimiçi 15 → 17; koşu 51652118826)
- **22b — Oyuna özgü hatalar**
  - [x] Siyah ya da tek renk kalan ekran (ADR 0057)
  - [x] Donmuş görüntü (ADR 0058)
  - [x] İki kural, bilerek bozulan oyunla uçtan uca deneniyor (`test-targets/android/AegisTarget/oyun`)
  - Kare hızı düşüşü için kural yazılmadı: emülatörde güvenilir ölçülemiyor (ADR 0058)
  - [x] Arka planda kapatılınca bozulan ya da kaybolan kayıt dosyası (ADR 0060)
- **22c — Oyun hareketleri**
  - Sürükleme ve basılı tutma denendi, yararı görülmediği için eklenmedi (ADR 0059)
  - [ ] Çoklu dokunma: önce, oyunun hamleye tepki verip vermediğini ayırt eden bir ölçü gerekiyor
- **22d — Oyun turu**
  - [x] Farklı motorlarla yapılmış 17 açık kaynak Android oyunu (Godot, libGDX, SDL, Unity; #92)
  - [ ] Yanlış alarm oranı ≤ %10

---

## Ek A — Faz × Bileşen Matrisi

| Bileşen | Oluşturulduğu faz | Genişletildiği fazlar |
|---|---|---|
| core sözleşmeler | 1 | (yalnızca ADR ile) |
| Fake sürücü | 2 | her faz (yeni senaryo) |
| Orkestratör / durum makinesi | 2 | 5, 7, 10, 12 |
| Android sürücü | 3 | 4, 5, 6, 7, 10, 11 |
| Oracle'lar | 2 | 4, 5, 6, 10, 11, 12, 13, 16 |
| Kanıt deposu | 8 | 9 |
| Raporlama | 2 (JSON) | 8 (HTML), 9, 14 (SARIF/JUnit), 18 |
| Statik | 10 | 16 (PE), 19 (IPA) |
| Ağ | 11 | 12, 13, 17 |
| RPC | 15 | 17, 19 |
| LLM | 18 | — |

## Ek B — Sürüm Notu Şablonu

```markdown
## [x.y.z] - YYYY-AA-GG
### Eklendi
### Değişti
### Kullanımdan kaldırıldı
### Kaldırıldı
### Düzeltildi
### Güvenlik
### Şema
- SCHEMA_VERSION: x.y (değişti/değişmedi), FINGERPRINT_VERSION: n
### Tespit matrisi
- Android: bulunan a/b, kaçırılan [...], yanlış pozitif [...]
```

## Ek C — Fazlar Arası "Kırmızı Çizgi" Kontrol Listesi

Her faz sonunda kendine sor:

- [ ] Motor kodunda yeni bir platform adı geçiyor mu? (K1)
- [ ] Bir sürücü metodu canlı nesne döndürüyor mu? (K2)
- [ ] `random`/`time`/`uuid` doğrudan kullanıldı mı? (K3)
- [ ] Rapora giren ama `events.jsonl`'da olmayan bir bilgi var mı? (K4)
- [ ] Cihazda guard'sız değiştirilen ayar var mı? (K5)
- [ ] Bir oracle şiddet yazıyor mu? (K6)
- [ ] Kabuk komutuna tırnaksız değer gidiyor mu? (K7)
- [ ] ScopeGuard'ı atlayan bir HTTP istemcisi var mı? (K8)
- [ ] Bir dış kütüphane adaptör dışında doğrudan çağrılıyor mu? (K9)
- [ ] Yeni yetenek Fake sürücüde test edildi mi? (K10)
