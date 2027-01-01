# AegisLocal — Teknik Tasarım Dokümanı (Android Sürümü)

| Alan | Değer |
|---|---|
| **Proje** | AegisLocal — Android (APK) odaklı ilk sürüm |
| **Doküman** | 2 / 4 — Android teknik tasarımı (TDD) |
| **Sürüm** | 2.1 (araştırma revizyonu) |
| **Tarih** | 9 Aralık 2026 (v2.0: 8 Aralık 2026) |
| **Dil / Ekosistem** | Python 3.12+ (CI: 3.12 ve 3.13), Pydantic v2, Typer, uiautomator2 3.x, androguard 4.x, mitmproxy 12.x |
| **Hedef** | Android 11 (API 30) ve üzeri; birincil test imajı Android 14 (API 34); opsiyonel güncel imaj Android 16 (API 36) |
| **Bağlı dokümanlar** | Doküman 1: Tam proje TDD · Doküman 4: Android yol haritası |

> **Sürüm 2.1 (9 Aralık 2026) — araştırma revizyonu.** Bağımlılık ve platform varsayımları güncel sürümlerle karşılaştırıldı. Değişenler:
> 1. **Python alt sınırı 3.12.** mitmproxy 11.1'den beri `requires-python >=3.12`; 3.11'de `network` ekstrası kurulamıyordu. CI matrisi 3.12/3.13 (+ Windows).
> 2. **Katmanlar arası paylaşılan modeller `core`'a taşındı (ADR 0015):** `FindingCandidate` → `core/findings.py`, `RunEvent` → `core/events.py`, `DynamicHints`/`ComponentHint`/`IntentFilterHint` → `core/hints.py`. Eski yerleşim kendi import kurallarını çiğniyordu (`static → oracles`, `engine → static` yasak).
> 3. **Olay türleri (ADR 0016):** `RunEvent.kind` kapalı `Literal` yerine `EVENT_KINDS` kaydı; aracın kendi durum olayları için `technical` türü (`data.name`: `log_stream_restarted`, `ui_dump_failed`, `proxy_died`, `tls_failed_client`…) ve `finding_minimized` eklendi.
> 4. **`ActionResult.achieved`** alanı eklendi: RAPID_TAP'in gerçekleşen aralıkları sürücüden motora ancak bu yolla taşınabilir.
> 5. **`BaseDriver.watch_strings()`** eklendi (ADR 0017): canary eşlemesi sürücü içinde yapılır, sürücü motora bağımlı olmaz, RPC'ye uygundur.
> 6. **uiautomator2 3.x:** FastInputIME/`set_fastinput_ime` kullanımdan kalktı (`set_input_ime`), atx-agent kaldırıldı, `current_app` yerine `app_current`.
> 7. **Android API seviyeleri:** Google Play 31 Ağustos 2026'dan beri targetSdk 36 istiyor. Birincil test imajı API 34 olarak kalır; `aegis36` opsiyonel AVD eklendi; `STATIC-AND-011` eşiği yapılandırmadan okunur.
> 8. **Windows host:** WHPX (AEHD alternatif, Hyper-V kapalıyken), `gradlew.bat`, `multiprocessing` `spawn` notları.

> **Bu doküman tek başına yeterlidir.** Android sürümünü geliştirmek için Doküman 1'e ihtiyaç yoktur. Ancak çekirdek sözleşmeler (Bölüm 5) Doküman 1 ile **birebir aynıdır**; böylece Android sürümü bittiğinde Windows ve iOS sürücüleri hiçbir motor kodunu değiştirmeden eklenebilir. Android'e odaklanmak, mimariyi Android'e göre "kısaltmak" anlamına gelmez: soyutlamalar (BaseDriver, Capability, Oracle) baştan kurulur, yalnızca tek bir sürücü yazılır.

---

## İçindekiler

1. Özet, amaç ve Android'in neden ilk olduğu
2. Kapsam ve hedef olmayanlar
3. Ortam gereksinimleri
4. Mimari (Android görünümü)
5. Çekirdek sözleşmeler
6. Android sürücüsü — modül modül
7. Android'de ağ yakalama ve sertifika güveni
8. APK statik analizi
9. Statikten dinamiğe: bileşen ve deep link fuzzing
10. Orkestratör, keşif, fuzzing ve stres — Android'e özgü notlar
11. Oracle'lar (Android)
12. Ağ kaosu, offline mock ve IDOR (Android bağlamı)
13. Kanıt ve raporlama (Android)
14. Yapılandırma ve CLI (Android)
15. AegisTarget — Android referans hedef uygulaması
16. Test stratejisi ve fixture'lar
17. Performans bütçesi
18. Riskler ve bilinen sınırlamalar

---

## 1. Özet, Amaç ve Android'in Neden İlk Olduğu

AegisLocal Android sürümü, bir APK'yı yerel emülatörde kurar ve tek koşuda şunları yapar:

1. **Statik analiz:** Manifest, ağ güvenlik yapılandırması, kod desenleri ve gömülü sırlar.
2. **Keşif:** Ekranları otomatik gezip bir ekran haritası çıkarır.
3. **Fuzzing:** Giriş alanlarına sınır, kodlama, tip ve enjeksiyon girdileri ile benzersiz canary değerleri basar, formu gönderir.
4. **Stres:** Ardışık hızlı dokunma, işlem sırasında ekran döndürme, arka plan/ön plan geçişleri.
5. **Android'e özgü saldırı yüzeyi:** Exported bileşenleri ve deep link'leri bozuk girdilerle doğrudan çağırır.
6. **Telemetri ve oracle'lar:** Java/Kotlin çökmeleri, native çökmeler, ANR, bellek trendi, log'a/diske sızan canary'ler.
7. **Ağ (opsiyonel):** Trafik kaydı, uç nokta haritası, düz HTTP tespiti, çift istek tespiti, yanıt bozma (kaos), izinli kapsamda IDOR.
8. **Rapor:** Kanıtlı, tekilleştirilmiş, tekrar oynatılabilir HTML/JSON/SARIF/JUnit.

**Neden Android ilk?**

| Sebep | Açıklama |
|---|---|
| Ücretsiz ve izole çalışma ortamı | Android Emulator ücretsiz; uygulama host'tan ayrı bir sanal makinede çalışır. |
| Zengin gözlem | `logcat` crash buffer, `ApplicationExitInfo` (API 30+), `dumpsys` ile çökme ve bellek bilgisi araç gerektirmeden alınır. |
| Snapshot | Emülatör anlık görüntüleri saniyeler içinde temiz duruma dönmeyi sağlar (replay ve minimizasyonun hızını belirler). |
| Olgun otomasyon | uiautomator2 erişilebilirlik ağacını ve dokunma/girdi işlemlerini kararlı biçimde sağlar. |
| Plan uyumu | Orijinal planda da Faz 1 Android'dir. |

---

## 2. Kapsam ve Hedef Olmayanlar

### 2.1 Kapsamda

- Tek APK, split APK kümesi (`base.apk` + `split_*.apk`), opsiyonel olarak `.aab` (bundletool ile yerel APK set üretimi).
- Android 11 (API 30) ve üzeri emülatör imajları; birincil API 34, ikincil API 30.
- x86_64 emülatör (Linux/Windows Intel-AMD host) ve arm64 emülatör (Apple Silicon macOS host).
- Debug ve release build. Debug build'de ek yetenekler açılır (aşağıdaki tablo).

| Özellik | Debug build | Release build |
|---|---|---|
| UI keşif, fuzz, stres, çökme/ANR | ✓ | ✓ |
| Bellek/CPU telemetrisi | ✓ | ✓ |
| HTTPS yakalama | ✓ (debug-overrides ile) | Yalnızca uygulama kullanıcı CA'larına güveniyorsa veya root'lu emülatörde sistem CA ile (API ≤ 33 kolay, 34+ deneysel) |
| Uygulama depolaması incelemesi (`run-as`) | ✓ | Yalnızca root ile |
| fd sayısı telemetrisi | ✓ | Yalnızca root ile |

### 2.2 Hedef Olmayanlar

- Sertifika sabitleme atlatma, Frida/Xposed enjeksiyonu, root tespiti atlatma.
- Fiziksel cihaz desteği garantisi (çalışabilir; resmi destek emülatör).
- Google Play imajlarında root gerektiren özellikler (Play imajı `adb root`'a izin vermez).
- Android TV / Wear OS / Automotive form faktörleri.
- Oyun motoru iç nesne ağaçları (ağaç yoksa koordinat ızgarası).
- API 29 ve altı (`ApplicationExitInfo` yok; çökme tespiti yalnızca logcat'e kalır). Çalışabilir ama "desteklenmez" olarak işaretlenir.

---

## 3. Ortam Gereksinimleri

### 3.1 Host

| Bileşen | Gereksinim | Not |
|---|---|---|
| İşletim sistemi | Linux (önerilen, CI için), Windows 10/11, macOS 13+ | |
| Donanım hızlandırma | Linux: KVM (`/dev/kvm`), Windows: WHPX (önerilen; Hyper-V ile birlikte çalışır) veya AEHD (Hyper-V kapalı olmalı), macOS: Hypervisor.framework | Olmazsa emülatör pratikte kullanılamayacak kadar yavaştır; `doctor` blocker verir |
| RAM | ≥ 16 GB önerilen (emülatör 4 GB + araç + mitmproxy) | |
| Disk | ≥ 20 GB (SDK + sistem imajı + koşu raporları) | |
| Python | 3.12+ | `uv` ile sanal ortam; uv gerekirse Python'ı kendisi indirir. mitmproxy 11.1+ 3.12 şart koşar |
| Android SDK | `platform-tools` (adb), `emulator`, `cmdline-tools` (avdmanager; paket yönetimi yeni sürümlerde Android CLI `android sdk` — sdkmanager kullanımdan kalktı, v2.1), `build-tools` (aapt2, apksigner — statik analizde yedek) | `ANDROID_HOME` veya `ANDROID_SDK_ROOT` ortam değişkeni |
| Java | Yalnızca `bundletool` (AAB) ve AegisTarget derlemek için (JDK 17+) | Gradle `JAVA_HOME`'u kullanır; `PATH`'teki `java` farklı olabilir |

**Windows host notları (v2.1):** Geliştirme Windows'ta yapılabilir; CI ve Docker Linux'tadır. `ANDROID_HOME`/`ANDROID_SDK_ROOT` yoksa `%LOCALAPPDATA%\Android\Sdk` denenir. AegisTarget `gradlew.bat` ile derlenir. Kabuk tırnaklama (`shlex.quote`) cihaz tarafındaki POSIX kabuğu içindir; host'ta komutlar her zaman argüman listesiyle çalışır, bu yüzden host işletim sisteminden bağımsızdır. Kurulum: `docs/dev-setup-android.md` ve `scripts/setup-android-sdk.ps1`.

### 3.2 Emülatör İmajı (AVD) Önerisi

| Amaç | İmaj | Neden |
|---|---|---|
| **Birincil** | `system-images;android-34;google_apis;x86_64` (Apple Silicon: `arm64-v8a`) | Güncel davranış; `adb root` mümkün (Google APIs, Play değil) |
| Uyumluluk | `system-images;android-30;google_apis;x86_64` | En düşük desteklenen API; `ApplicationExitInfo` mevcut |
| Kolay sistem CA (opsiyonel) | `android-33;google_apis` | Sistem CA deposu APEX'e taşınmadan önceki son sürüm; root'lu sistem CA yöntemi kolay |
| Güncel (opsiyonel, v2.1) | `system-images;android-36;google_apis;x86_64` (`aegis36`) | Google Play 31 Ağustos 2026'dan beri targetSdk 36 istiyor; gerçek uygulamaların davranışı bu seviyede |

```bash
sdkmanager "platform-tools" "emulator" "system-images;android-34;google_apis;x86_64"
avdmanager create avd -n aegis34 -k "system-images;android-34;google_apis;x86_64" -d pixel_6
# config.ini önerilen değerler: hw.ramSize=4096, disk.dataPartition.size=6G, hw.keyboard=yes
```

> **ABI uyarısı:** Yalnızca `arm64-v8a` native kütüphane içeren bir APK, x86_64 imajında çalışmayabilir (yeni imajlarda ARM çeviri katmanı birçok durumu karşılar ama garanti değildir). Statik analiz APK'nın ABI'lerini okur, preflight uyumsuzluğu **uyarı** olarak bildirir.

### 3.3 Python Bağımlılıkları (sürüm aralıkları)

```toml
[project]
requires-python = ">=3.12"   # v2.1: mitmproxy 11.1+ >=3.12 şart koşar
dependencies = [
  "pydantic>=2.7,<3",
  "typer>=0.12",
  "pyyaml>=6",
  "jinja2>=3.1",
  "rich>=13",
]
[project.optional-dependencies]
android = ["uiautomator2>=3.2,<4", "androguard>=4.1,<5", "lxml>=5"]
network = ["mitmproxy>=12.2,<13", "httpx>=0.27", "genson>=1.3"]
llm     = ["httpx>=0.27"]
dev     = ["pytest>=8", "pytest-timeout", "pytest-cov", "hypothesis", "ruff", "mypy", "import-linter", "pip-audit", "pre-commit", "types-PyYAML"]
```

> **Sürüm kontrolü (9 Aralık 2026):** uiautomator2 3.10.1, androguard 4.1.4, mitmproxy 12.3.1 (`>=3.12`), pydantic 2.14, typer 0.29 — aralıkların hepsi güncel sürümleri kapsıyor.

Sürüm aralıkları bilinçlidir: bu üç dış kütüphanenin (uiautomator2, androguard, mitmproxy) büyük sürüm geçişleri API kırar. Her biri bir **adaptör modülü** arkasındadır (`ui.py`, `android_apk.py`, `proxy_manager.py`); sürüm yükseltme yalnızca o modülü etkiler.

---

## 4. Mimari (Android Görünümü)

```text
┌──────────────────────────────────────────────────────────────────────┐
│ aegis CLI  (run / static / replay / minimize / report / doctor / net)│
├──────────────────────────────────────────────────────────────────────┤
│ ENGINE: Orchestrator · Budget · Recovery · ScreenGraph · Strategies  │
│         Fuzzer · Canary · Stress · ComponentFuzzer · Replay · Minimizer│
├───────────────────┬───────────────────┬──────────────────────────────┤
│ ORACLES           │ EVIDENCE          │ REPORTING                    │
├───────────────────┴───────────────────┴──────────────────────────────┤
│ AndroidDriver (BaseDriver)                │ NETWORK      │ STATIC    │
│  adb · emulator · device_state(guard)     │ mitmproxy    │ androguard│
│  ui(uiautomator2) · input · logcat        │ süreci,      │ APK kural-│
│  telemetry · system_dialogs · components  │ chaos, authz │ ları, sır │
│  storage(run-as) · cert                   │              │ tarayıcı  │
├───────────────────────────────────────────┴──────────────┴───────────┤
│ CORE (platformdan bağımsız sözleşmeler)                              │
└──────────────────────────────────────────────────────────────────────┘
                        │ adb (USB/TCP)
┌───────────────────────▼──────────────────────────────────────────────┐
│ Android Emulator                                                      │
│  ├─ uiautomator2 sunucusu (cihaz tarafı, HTTP JSON-RPC)               │
│  ├─ Hedef uygulama                                                    │
│  ├─ logd (main/system/events/crash buffer'ları)                       │
│  └─ (opsiyonel) WireGuard istemcisi → host mitmproxy                  │
└──────────────────────────────────────────────────────────────────────┘
```

### 4.1 Android Sürümü Dizin Yapısı

Tam yapı Doküman 1 ile aynıdır; Android sürümünde **oluşturulacak** dosyalar:

```text
aegis-local/
├── pyproject.toml  README.md  .importlinter
├── docs/{tdd,adr}/
├── config/
│   ├── default_profile.yaml  severity_rules.yaml  scope.example.yaml
│   └── profiles/{quick,standard,aggressive}.yaml
├── payloads/{fuzz_payloads,chaos_rules,secret_patterns,prompt_injection,intent_extras}.yaml
├── src/aegis/
│   ├── cli/                          # app.py + commands/
│   ├── core/                         # models, findings, events, errors, config, scope, seeds,
│   │                                 # clock, rundir, redaction, fingerprint, registry, hints
│   ├── engine/                       # orchestrator, state_machine, budget, recovery,
│   │                                 # screen_abstraction, screen_graph, strategies/,
│   │                                 # fuzzer, payloads, canary, field_inference, stress,
│   │                                 # component_fuzzer, setup_flows, replay, minimizer
│   ├── oracles/                      # crash, anr, process_death, memory_trend, cpu_hang,
│   │                                 # ui_stuck, error_dialog, input_length, canary_leak,
│   │                                 # storage_plaintext, network/*
│   ├── drivers/
│   │   ├── base.py
│   │   ├── fake/{driver,app_model}.py
│   │   └── android/{driver,adb,emulator,device_state,install,ui,input,logcat,
│   │                exit_info,telemetry,system_dialogs,components,storage,cert}.py
│   ├── static/{base,secrets,android_apk}.py + android_rules/
│   ├── network/{proxy_manager,addon_recorder,addon_chaos,addon_replay,flow_model,
│   │            endpoint_map,schema_infer,scope_guard}.py + authz/
│   ├── evidence/  reporting/  llm/
├── tests/{unit,contract,integration,e2e,fixtures/android}/
└── test-targets/{android/AegisTarget, backend}/
```

`drivers/windows/`, `drivers/ios/`, `drivers/rpc/`, `static/windows_pe.py`, `static/ios_ipa.py` **bu sürümde oluşturulmaz**, ama `Platform` ve `Capability` enum'ları onların değerlerini zaten içerir; bu bilinçlidir.

---

## 5. Çekirdek Sözleşmeler

> **Bu bölüm projenin anayasasıdır.** Buradaki sözleşmeler (veri modelleri, arayüzler, dosya formatları) değiştiğinde her platform sürücüsü, her oracle ve rapor motoru etkilenir. Değişiklik yalnızca bir **ADR (Architecture Decision Record)** ile ve `SCHEMA_VERSION` artırılarak yapılır. Alan **eklemek** serbesttir (geriye uyumlu); alan **silmek/yeniden adlandırmak/anlamını değiştirmek** yasaktır, önce kullanımdan kaldırma (deprecation) yapılır.

### Sözleşme Kuralları (Değişmez İlkeler)

1. **Serileştirilebilirlik:** Sürücü arayüzüne giren ve çıkan her şey Pydantic modelidir ve JSON'a çevrilebilir. Sürücü metotları canlı nesne (soket, cihaz handle'ı, `uiautomator2.Device`) döndürmez. Sebep: Windows Sandbox ve iOS gibi platformlarda sürücü **ayrı bir süreçte veya ayrı bir makinede** (ajan) çalışacak; arayüz bugünden RPC'ye hazır olmalı.
2. **Platform körlüğü:** `engine/`, `oracles/` (platforma özel olanlar hariç) ve `reporting/` hiçbir zaman `if platform == "android"` yazmaz. Davranış farkları **yetenek (Capability)** bayraklarıyla yönetilir.
3. **Tek gerçek kaynağı:** Bir koşu (run) sırasında olan her şey `events.jsonl` dosyasına sırayla yazılır. Rapor, replay ve minimizasyon **yalnızca** bu dosyadan ve kanıt dizininden üretilir. Bellekte tutulup diske yazılmayan bilgi rapora giremez.
4. **Determinizm:** Tüm rastgelelik tek bir ana tohumdan (`master_seed`) türetilen alt üreteçlerden gelir. `random.random()`, `uuid4()`, `time.time()` gibi global kaynaklar motor kodunda yasaktır; `RunContext.rng(...)` ve `RunContext.clock` kullanılır.
5. **Temizlik garantisi:** Cihaz/işletim sistemi üzerinde değiştirilen her ayar (proxy, animasyon, döndürme kilidi vb.) değiştirilmeden **önce** eski değeriyle birlikte `device_state_guard.json` dosyasına yazılır. Araç çökse bile `aegis doctor --restore <run_dir>` ile geri alınabilir.
6. **Kapsam koruması:** Ağ üzerinden aktif test (IDOR, yeniden oynatma) yalnızca `scope.yaml` içindeki izin listesindeki hostlara yapılır. Bu kontrol ağ katmanının en altındadır (`ScopeGuard`), atlanamaz.
7. **Gizli bilgi maskeleme:** Yapılandırmada verilen test hesabı parolaları, token'lar ve `redaction.patterns` ile eşleşen değerler rapora, loglara ve olay dosyasına maskelenmiş yazılır (`***REDACTED:sha256[:8]***`).

### Dizin ve Modül Sınırları (İçe Aktarma Kuralları)

```text
core      → hiçbir aegis modülüne bağımlı değildir (yalnızca stdlib + pydantic)
drivers   → core
static    → core
network   → core
oracles   → core
evidence  → core
engine    → core, oracles, evidence  (drivers'a yalnızca BaseDriver arayüzü üzerinden)
reporting → core, evidence
llm       → core
cli       → hepsi (bileşenleri birbirine bağlayan tek yer = composition root)
```

Bu kurallar `import-linter` ile CI'da zorlanır. Döngüsel bağımlılık oluşursa derleme kırılır.

> **Paylaşılan modeller (v2.1, ADR 0015):** Birden fazla katmanın ürettiği veya tükettiği modeller `core`'da tanımlanır: `FindingCandidate` → `core/findings.py` (statik analizör de üretir; `static → oracles` yasak), `RunEvent` → `core/events.py`, `DynamicHints`/`ComponentHint`/`IntentFilterHint` → `core/hints.py` (statik üretir, motor tüketir; `engine → static` yasak). `oracles/base.py` yalnızca `Oracle`, `OracleContext` ve `CanaryLookup`'ı tanımlar.

> Not: Kod parçalarında kısalık için bazı `import` satırları (`Protocol`, `random`, `hashlib`, `ClassVar` vb.) gösterilmemiştir; gerçek dosyalarda eksiksiz yazılır.

### Çekirdek Veri Modelleri (`src/aegis/core/models.py`)

```python
from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1.0"


class _Model(BaseModel):
    """Tüm sözleşme modellerinin tabanı: bilinmeyen alanları reddeder, değişmezdir."""
    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------- Platform & Yetenek
class Platform(StrEnum):
    ANDROID = "android"
    WINDOWS = "windows"
    IOS = "ios"
    FAKE = "fake"          # testler için bellek içi sahte uygulama


class Capability(StrEnum):
    UI_TREE = "ui_tree"                    # erişilebilirlik ağacı okunabiliyor
    SCREENSHOT = "screenshot"
    TAP = "tap"
    LONG_PRESS = "long_press"
    INPUT_TEXT = "input_text"
    CLEAR_TEXT = "clear_text"
    SWIPE = "swipe"
    SCROLL = "scroll"
    BACK = "back"
    KEY_EVENT = "key_event"
    ROTATE = "rotate"
    BACKGROUND_FOREGROUND = "background_foreground"
    RAPID_TAP = "rapid_tap"                # sürücü içinde zamanlamalı ardışık dokunma
    RESET_RESTART = "reset_restart"
    RESET_CLEAR_DATA = "reset_clear_data"
    RESET_REINSTALL = "reset_reinstall"
    RESET_SNAPSHOT = "reset_snapshot"      # emülatör / VM anlık görüntüsü
    NETWORK_PROXY = "network_proxy"
    MEMORY_METRICS = "memory_metrics"
    CPU_METRICS = "cpu_metrics"
    CRASH_EVENTS = "crash_events"
    EXIT_REASON = "exit_reason"            # Android ApplicationExitInfo, Windows exit code/WER
    DEEP_LINK = "deep_link"
    COMPONENT_LAUNCH = "component_launch"  # Android exported Activity/Service/Receiver
    APP_STORAGE_READ = "app_storage_read"  # Android run-as, Windows AppData
    HANDLE_METRICS = "handle_metrics"      # Windows handle/GDI sayaçları


# ---------------------------------------------------------------- UI
class Bounds(_Model):
    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def center(self) -> tuple[int, int]:
        return ((self.x1 + self.x2) // 2, (self.y1 + self.y2) // 2)

    @property
    def area(self) -> int:
        return max(0, self.x2 - self.x1) * max(0, self.y2 - self.y1)

    @property
    def is_valid(self) -> bool:
        return self.x2 > self.x1 and self.y2 > self.y1


class ElementType(StrEnum):
    BUTTON = "button"
    INPUT = "input"
    TEXT = "text"
    IMAGE = "image"
    LIST = "list"
    CHECKBOX = "checkbox"
    SWITCH = "switch"
    WEBVIEW = "webview"
    CONTAINER = "container"
    UNKNOWN = "unknown"


class Locator(_Model):
    """Bir öğeyi FARKLI koşularda yeniden bulmak için gereken bilgi.
    Çözümleme önceliği: resource_id → content_desc → (class_name + text) → structural_path → bounds.
    """
    resource_id: str | None = None          # Android: resource-id, Windows: AutomationId
    content_desc: str | None = None         # Android: content-desc, Windows: Name (yardımcı)
    text: str | None = None
    class_name: str                          # Android: android.widget.Button, Windows: ControlType
    structural_path: str                     # kökten indeks yolu, örn. "0/1/3/0"
    bounds: Bounds                           # SON çare; ekran boyutu değişince güvenilmez


class UIElement(_Model):
    element_id: str                          # ekran içinde kararlı kimlik = hash(locator alanları)
    element_type: ElementType
    text: str = ""
    hint: str = ""                           # placeholder / hint text
    content_desc: str = ""
    bounds: Bounds
    clickable: bool = False
    long_clickable: bool = False
    editable: bool = False
    scrollable: bool = False
    checkable: bool = False
    checked: bool = False
    enabled: bool = True
    focused: bool = False
    password: bool = False
    locator: Locator
    attributes: dict[str, Any] = Field(default_factory=dict)  # platforma özel ham alanlar


class ScreenState(_Model):
    screen_hash: str                         # yapısal soyutlama hash'i (bkz. Ekran Soyutlama)
    abstraction_level: int                   # hash hangi soyutlama seviyesiyle üretildi
    foreground_app: str                      # Android: paket adı, Windows: süreç adı
    window_name: str = ""                    # Android: Activity, Windows: pencere başlığı
    is_target_app: bool                      # ön plandaki uygulama hedef mi?
    elements: tuple[UIElement, ...]
    tree_available: bool = True              # False → canvas/oyun; koordinat moduna geç
    secure_window: bool = False              # FLAG_SECURE vb. nedeniyle ekran görüntüsü siyah
    captured_at: float                       # RunContext.clock zamanı
    raw_tree_ref: str | None = None          # kanıt deposundaki ham XML/JSON kimliği


# ---------------------------------------------------------------- Aksiyon
class ActionType(StrEnum):
    TAP = "tap"
    LONG_PRESS = "long_press"
    INPUT_TEXT = "input_text"
    CLEAR_TEXT = "clear_text"
    SWIPE = "swipe"
    SCROLL = "scroll"
    BACK = "back"
    KEY = "key"
    ROTATE = "rotate"
    BACKGROUND = "background"
    FOREGROUND = "foreground"
    RAPID_TAP = "rapid_tap"
    LAUNCH = "launch"
    RESET = "reset"
    WAIT = "wait"
    OPEN_DEEP_LINK = "open_deep_link"
    START_COMPONENT = "start_component"


ActionOrigin = Literal["explorer", "fuzzer", "stress", "static", "llm", "replay", "recovery", "setup_flow"]


class Action(_Model):
    action_id: str                           # "A000123" — koşu içinde sıralı
    type: ActionType
    target: Locator | None = None
    payload: str | None = None               # metin girdisi, deep link URI vb.
    payload_id: str | None = None            # payload kütüphanesindeki kimlik (replay için)
    params: dict[str, Any] = Field(default_factory=dict)
    # örn. rapid_tap: {"count": 20, "interval_ms": 50}; swipe: {"direction": "up", "duration_ms": 300}
    origin: ActionOrigin
    screen_hash_before: str | None = None


class ActionResult(_Model):
    action_id: str
    ok: bool
    error_code: str | None = None            # "ELEMENT_NOT_FOUND", "TIMEOUT", "APP_NOT_RUNNING", ...
    error_detail: str | None = None
    resolved_bounds: Bounds | None = None    # locator gerçekte nereye çözüldü
    resolved_by: str | None = None           # "resource_id" | "text" | "structural_path" | "bounds"
    text_after: str | None = None            # INPUT_TEXT sonrası alanın geri okunan değeri
    achieved: dict[str, Any] = Field(default_factory=dict)
    # (v2.1) gerçekleşen parametreler; örn. rapid_tap {"intervals_ms": [52, 48, 61, ...]}
    started_at: float
    ended_at: float


# ---------------------------------------------------------------- Telemetri & Cihaz Olayları
class TelemetrySnapshot(_Model):
    timestamp: float
    process_alive: bool
    pid: int | None
    in_foreground: bool
    cpu_percent: float | None = None
    memory_kb: int | None = None             # Android: TOTAL PSS, Windows: Private Bytes / RSS
    metrics: dict[str, float] = Field(default_factory=dict)
    # örn. {"java_heap_kb":..., "native_heap_kb":..., "handles":..., "gdi_objects":..., "threads":...}


class DeviceEventType(StrEnum):
    CRASH_MANAGED = "crash_managed"          # Java/Kotlin/.NET yakalanmamış istisna
    CRASH_NATIVE = "crash_native"            # SIGSEGV, SIGABRT, access violation
    ANR = "anr"                              # Android ANR / Windows "Not Responding"
    PROCESS_DIED = "process_died"            # sebebi bilinmeyen ölüm, PID değişimi
    OOM_KILL = "oom_kill"
    EXIT_INFO = "exit_info"                  # sistemden okunan resmi çıkış sebebi
    SYSTEM_DIALOG = "system_dialog"          # "uygulama durdu", izin diyaloğu vb.
    LEFT_TARGET_APP = "left_target_app"      # uygulama dışına çıkıldı (tarayıcı, ayarlar)
    LOG_MATCH = "log_match"                  # canary veya hassas desen log'da görüldü
    STRICT_MODE = "strict_mode"              # (opsiyonel) StrictMode ihlali


class DeviceEvent(_Model):
    type: DeviceEventType
    timestamp: float                         # host saatine çevrilmiş zaman
    pid: int | None = None
    summary: str                             # tek satır özet
    raw: str = ""                            # ham metin (en fazla 64 KB, kesilirse not düşülür)
    metadata: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------- Hedef & Ortam
class TargetSpec(_Model):
    artifact_path: Path
    platform: Platform
    app_id: str | None = None                # Android paket adı / Windows exe adı; None → statikten çıkar
    extra_artifacts: tuple[Path, ...] = ()   # split APK'lar, bağımlı DLL'ler
    launch_args: tuple[str, ...] = ()


class NetworkMode(StrEnum):
    NONE = "none"
    SYSTEM_PROXY = "system_proxy"            # Android global http_proxy / Windows WinINET proxy
    WIREGUARD = "wireguard"                  # mitmproxy WireGuard modu (proxy'yi yok sayan uygulamalar)
    LOCAL_CAPTURE = "local_capture"          # mitmproxy local capture (Windows masaüstü)


class NetworkSpec(_Model):
    mode: NetworkMode
    proxy_host: str
    proxy_port: int
    ca_cert_path: Path | None = None


class AppInfo(_Model):
    app_id: str
    version_name: str | None = None
    version_code: str | None = None
    launcher_entry: str | None = None        # Android launcher Activity
    declared_screens: tuple[str, ...] = ()   # Android: manifest Activity listesi (kapsama ölçümü)
    debuggable: bool | None = None


class DeviceInfo(_Model):
    platform: Platform
    device_id: str
    os_version: str
    api_level: int | None = None
    model: str = ""
    abi: str = ""
    screen_width: int
    screen_height: int
    is_emulator: bool
    is_rooted: bool | None = None
    clock_offset_ms: float = 0.0             # cihaz_saati - host_saati


class ResetLevel(StrEnum):
    RESTART = "restart"                      # süreci öldür + başlat
    CLEAR_DATA = "clear_data"                # uygulama verisini sil (giriş durumu kaybolur)
    REINSTALL = "reinstall"
    SNAPSHOT = "snapshot"                    # emülatör/VM anlık görüntüsüne dön


class PreflightCheck(_Model):
    name: str
    ok: bool
    severity: Literal["blocker", "warning", "info"]
    detail: str
    fix_hint: str | None = None


class PreflightReport(_Model):
    checks: tuple[PreflightCheck, ...]

    @property
    def blocked(self) -> bool:
        return any(c.severity == "blocker" and not c.ok for c in self.checks)
```

### Bulgu ve Kanıt Modelleri (`src/aegis/core/findings.py`)

```python
class Severity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class Confidence(StrEnum):
    CONFIRMED = "confirmed"   # kanıt kesin (çökme stack trace'i, canary başka kullanıcıda görüldü)
    LIKELY = "likely"         # güçlü belirti (sunucu 500 + SQL hata mesajı)
    POSSIBLE = "possible"     # sezgisel (bellek trendi, regex ile bulunan sır)


class FindingCategory(StrEnum):
    STABILITY = "stability"           # çökme, ANR
    PERFORMANCE = "performance"       # bellek sızıntısı, CPU kilitlenmesi
    STATIC_SECURITY = "static_security"
    DYNAMIC_SECURITY = "dynamic_security"
    PRIVACY = "privacy"               # log'a/diske hassas veri sızıntısı
    NETWORK = "network"               # cleartext, istemci dayanıksızlığı, çift istek
    AUTHZ = "authz"                   # IDOR, eksik kimlik doğrulama


class EvidenceKind(StrEnum):
    SCREENSHOT = "screenshot"
    UI_TREE = "ui_tree"
    LOG_EXCERPT = "log_excerpt"
    STACKTRACE = "stacktrace"
    NETWORK_FLOW = "network_flow"
    FILE_EXCERPT = "file_excerpt"
    TELEMETRY_SERIES = "telemetry_series"
    STATIC_LOCATION = "static_location"


class EvidenceRef(_Model):
    evidence_id: str                  # "E000042"
    kind: EvidenceKind
    path: str                         # koşu dizinine GÖRELİ yol
    sha256: str
    captured_at: float
    caption: str = ""


class ReproInfo(_Model):
    master_seed: int
    action_ids: tuple[str, ...]       # bulguya giden aksiyon zinciri (minimize edilmişse kısa)
    minimized: bool = False
    replay_command: str               # "aegis replay reports/x --until F-0003"
    preconditions: tuple[str, ...] = ()  # "setup_flow:login_user_a" vb.


class Finding(_Model):
    finding_id: str                   # "F-0001" — koşu içinde sıralı, rapor sırası
    fingerprint: str                  # tekilleştirme anahtarı (bkz. Parmak İzi)
    rule_id: str                      # "AND-STAB-001", "NET-DUP-001", "STATIC-AND-012"
    title: str
    category: FindingCategory
    severity: Severity
    confidence: Confidence
    description: str
    first_seen_seq: int               # events.jsonl sıra numarası
    occurrences: int = 1
    related_action_ids: tuple[str, ...] = ()
    repro: ReproInfo | None = None    # statik bulgularda None
    evidence: tuple[EvidenceRef, ...] = ()
    cwe: str | None = None            # "CWE-639"
    masvs: str | None = None          # "MASVS-NETWORK-1"
    remediation: str | None = None
    llm_notes: str | None = None      # opsiyonel LLM yorumu; ASLA şiddet/doğruluk belirlemez
```

### Bulgu Parmak İzi (Tekilleştirme)

Aynı hata 50 kez tetiklenirse raporda **1 bulgu, 50 tekrar** görünmelidir. Parmak izi `sha256(rule_id + "|" + normalize(anahtar))[:16]` olarak hesaplanır:

| Bulgu tipi | Normalize edilen anahtar |
|---|---|
| Yönetilen çökme (Java/Kotlin/.NET) | İstisna sınıfı + uygulamaya ait ilk 5 stack frame'in `sınıf.metot` hali. Satır numaraları, lambda indeksleri (`$lambda$3`), sentetik erişimciler ve bellek adresleri silinir. Uygulama frame'i yoksa ilk 5 frame kullanılır. |
| Native çökme | Sinyal adı (`SIGSEGV`) + backtrace'teki ilk 5 `modül!fonksiyon` (offset'ler silinir). |
| ANR | ANR sebebi (Input dispatching timed out / Broadcast / Service) + ana thread'in ilk 5 frame'i (varsa); yoksa Activity adı. |
| Bellek trendi | `rule_id + ekran_hash` (hangi ekranda büyüdüğü). |
| Ağ bulguları | `method + host + path_template` (örn. `GET api.x.com /notes/{id}`). |
| Statik bulgular | `rule_id + dosya/bileşen + eşleşen değerin hash'i`. |
| Canary sızıntısı | `rule_id + sızıntı kanalı (logcat/prefs/db/network) + canary tipi`. |

Normalize fonksiyonları `core/fingerprint.py` içinde, **birim testleriyle** sabitlenir. Bu fonksiyonun çıktısı değişirse eski raporlarla karşılaştırma (regresyon takibi) bozulur; bu yüzden değişiklik `FINGERPRINT_VERSION` artırımı gerektirir.

### Platform Sürücü Arayüzü (`src/aegis/drivers/base.py`)

```python
from abc import ABC, abstractmethod
from pathlib import Path
from typing import ClassVar

from aegis.core.models import (
    Action, ActionResult, AppInfo, Capability, DeviceEvent, DeviceInfo,
    NetworkSpec, Platform, PreflightReport, ResetLevel, ScreenState,
    TargetSpec, TelemetrySnapshot,
)


class BaseDriver(ABC):
    """Tüm platform sürücülerinin uyması gereken sözleşme.

    Kurallar:
    - Orkestratör sürücüyü TEK thread'den çağırır. Sürücü içindeki arka plan
      thread'leri (log okuyucular) yalnızca iç kuyruğa yazar.
    - Her metot yapılandırmadaki `driver.call_timeout_s` süresine uyar; aşarsa
      `DriverTimeout` fırlatır. Sonsuza kadar bekleyen çağrı YASAKTIR.
    - Kurtarılabilir hatalar ActionResult(ok=False, error_code=...) ile döner;
      yalnızca kurtarılamaz durumlar istisna fırlatır.
    - teardown() idempotenttir ve setup() yarıda kalsa bile güvenle çağrılabilir.
    """

    platform: ClassVar[Platform]

    # ---- yaşam döngüsü ----
    @abstractmethod
    def capabilities(self) -> frozenset[Capability]: ...

    @abstractmethod
    def preflight(self) -> PreflightReport:
        """Ortamı yan etkisiz denetler (cihaz bağlı mı, araçlar kurulu mu, sürüm uygun mu)."""

    @abstractmethod
    def device_info(self) -> DeviceInfo: ...

    @abstractmethod
    def setup(self, target: TargetSpec, network: NetworkSpec | None) -> AppInfo:
        """Uygulamayı kurar, cihazı test için hazırlar (ayar değişikliklerini guard'a yazarak)."""

    @abstractmethod
    def launch(self) -> None: ...

    @abstractmethod
    def reset_app_state(self, level: ResetLevel) -> None: ...

    @abstractmethod
    def teardown(self) -> None:
        """Uygulamayı kapatır, cihaz ayarlarını guard'daki değerlere geri yükler."""

    # ---- gözlem ----
    @abstractmethod
    def get_screen(self) -> ScreenState: ...

    @abstractmethod
    def capture_screenshot(self, dest: Path) -> Path: ...

    @abstractmethod
    def collect_telemetry(self) -> TelemetrySnapshot: ...

    @abstractmethod
    def drain_events(self) -> list[DeviceEvent]:
        """Son çağrıdan bu yana biriken cihaz olaylarını döndürür. BLOKLAMAZ."""

    def watch_strings(self, values: tuple[str, ...]) -> None:
        """(v2.1, ADR 0017) Cihaz loglarında aranacak dizeleri (canary'ler) bildirir.
        Eşleşmeler DeviceEvent(LOG_MATCH) olarak drain_events() ile döner.
        Her çağrı listeyi tamamen değiştirir. Varsayılan: hiçbir şey yapmaz."""
        return None

    # ---- eylem ----
    @abstractmethod
    def perform(self, action: Action) -> ActionResult:
        """Desteklenmeyen ActionType için ActionResult(ok=False, error_code='UNSUPPORTED')."""
```

> **Orijinal tasarımdan fark:** `get_ui_tree() -> List[UIElement]` yerine `get_screen() -> ScreenState` kullanılır; çünkü motorun ekran kimliği, ön plandaki uygulama, ağacın var olup olmadığı ve güvenli pencere bilgisine de ihtiyacı vardır. `crash_logs` telemetriden çıkarılıp `drain_events()` akışına taşınmıştır; çünkü çökmeler periyodik ölçüm değil **olaydır** ve periyodik okumada kaçırılabilir. `perform_action(action_type, target, payload)` yerine tek bir `Action` modeli alınır; böylece her aksiyon olduğu gibi loglanır ve tekrar oynatılabilir.

### Hata Hiyerarşisi (`src/aegis/core/errors.py`)

```python
class AegisError(Exception): ...                 # tümünün kökü
class ConfigError(AegisError): ...               # geçersiz yapılandırma → çıkış kodu 3
class ScopeViolation(AegisError): ...            # kapsam dışı hedefe istek girişimi → anında durdur
class PreflightFailed(AegisError): ...           # blocker kontrol başarısız → çıkış kodu 4
class DriverError(AegisError): ...
class DeviceUnavailable(DriverError): ...        # cihaz koptu → yeniden bağlanmayı dene, olmazsa bitir
class DriverTimeout(DriverError): ...            # çağrı süre aşımı → kurtarma politikası
class InstallFailed(DriverError): ...
class AppNotRunning(DriverError): ...            # kurtarma: RESTART
class ProxyError(AegisError): ...
class ReplayDivergence(AegisError): ...          # replay sırasında ekran beklenenden farklı
```

### Oracle Arayüzü (`src/aegis/oracles/base.py`)

"Oracle", **neyin bulgu sayılacağına karar veren** bileşendir. Payload göndermek bulgu üretmez; bulguyu oracle üretir.

```python
# ---- core/events.py  (v2.1: buraya taşındı — ADR 0015, 0016)
EVENT_KINDS: frozenset[str] = frozenset({
    "run_started", "phase_changed", "screen_observed", "action_planned",
    "action_performed", "telemetry", "device_event", "network_flow",
    "static_finding", "finding", "finding_minimized", "recovery",
    "technical", "llm_call", "run_finished",
})


class RunEvent(_Model):
    v: int = 1
    seq: int                      # koşu içinde monoton artan sıra no
    ts: float
    kind: str                     # EventWriter yalnızca EVENT_KINDS'i kabul eder;
                                  # EventReader bilinmeyen türü uyarıyla atlar (ileri uyumluluk)
    data: dict[str, Any]
    # "technical": aracın kendi durumu; data.name ile ayrışır
    # (log_stream_restarted, ui_dump_failed, proxy_died, tls_failed_client, ...)


# ---- core/findings.py  (v2.1: statik analizör de ürettiği için core'a taşındı — ADR 0015)
class FindingCandidate(_Model):
    rule_id: str
    title: str
    category: FindingCategory
    confidence: Confidence
    fingerprint_key: str          # normalize edilmemiş ham anahtar; fingerprint.py normalize eder
    description: str
    related_seqs: tuple[int, ...]
    evidence_requests: tuple[str, ...] = ()  # "screenshot_now", "log_window:-5s:+2s", "ui_tree_now"
    cwe: str | None = None
    masvs: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


# ---- oracles/base.py
class CanaryLookup(Protocol):
    """(v2.1) Oracle'ların canary sorgusu için dar arayüz. engine/canary.py'deki
    CanaryRegistry bunu yapısal olarak karşılar (oracles → engine yasak).
    CanaryHit/CanaryInfo küçük core modelleridir (A7'de eklenir)."""
    def find(self, text: str) -> list["CanaryHit"]: ...
    def info(self, canary: str) -> "CanaryInfo | None": ...


class OracleContext(Protocol):
    config: "RunConfig"          # core/config.py
    clock: "Clock"               # core/clock.py
    def recent_events(self, kinds: set[str], window_s: float) -> list[RunEvent]: ...
    def recent_actions(self, n: int) -> list[Action]: ...
    def canary_registry(self) -> CanaryLookup: ...


class Oracle(ABC):
    rule_ids: ClassVar[tuple[str, ...]]
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset()

    @abstractmethod
    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]: ...

    def finalize(self, ctx: OracleContext) -> list[FindingCandidate]:
        """Koşu sonunda trend tabanlı kararlar (bellek sızıntısı vb.) için."""
        return []
```

**Şiddet (severity) oracle'da belirlenmez.** Oracle yalnızca `rule_id` ve `confidence` üretir; şiddet `config/severity_rules.yaml` tablosundan atanır. Böylece kullanıcı kendi risk iştahına göre şiddetleri koddan bağımsız değiştirebilir.

### Keşif Stratejisi Arayüzü (`src/aegis/engine/strategies/base.py`)

```python
class ExplorationStrategy(ABC):
    name: ClassVar[str]

    @abstractmethod
    def next_action(self, screen: ScreenState, graph: "ScreenGraph",
                    rng: random.Random, budget: "Budget") -> Action | None:
        """None → strateji bu ekranda yapacak bir şey bulamadı (orkestratör BACK/RESET dener)."""

    def on_result(self, action: Action, result: ActionResult, new_screen: ScreenState) -> None:
        """Strateji kendi iç modelini (ör. ödül/ziyaret sayıları) günceller."""
```

### Olay Günlüğü Formatı (`events.jsonl`)

Her satır bir `RunEvent` JSON nesnesidir. Örnek:

```json
{"v":1,"seq":1,"ts":0.000,"kind":"run_started","data":{"master_seed":424242,"schema_version":"1.0","fingerprint_version":1,"tool_version":"0.1.0","config_sha256":"9c1e...","platform":"android","mode":"standard"}}
{"v":1,"seq":2,"ts":0.812,"kind":"screen_observed","data":{"screen_hash":"s:7f3a91c2","window_name":".MainActivity","element_count":14,"raw_tree_ref":"E000001"}}
{"v":1,"seq":3,"ts":0.815,"kind":"action_planned","data":{"action":{"action_id":"A000001","type":"input_text","target":{"resource_id":"com.x:id/title","class_name":"android.widget.EditText","structural_path":"0/0/2/1","bounds":{"x1":40,"y1":300,"x2":1040,"y2":420}},"payload_id":"len.10000","origin":"fuzzer"}}}
{"v":1,"seq":4,"ts":1.904,"kind":"action_performed","data":{"result":{"action_id":"A000001","ok":true,"resolved_by":"resource_id","text_after_len":5000}}}
{"v":1,"seq":5,"ts":2.311,"kind":"device_event","data":{"event":{"type":"crash_managed","summary":"java.lang.OutOfMemoryError in com.x.NoteRepository.save","pid":8123}}}
{"v":1,"seq":6,"ts":2.320,"kind":"finding","data":{"finding_id":"F-0001","fingerprint":"a91c...","rule_id":"AND-STAB-001"}}
```

Kurallar:
- Dosya **yalnızca eklenir** (append-only); her satırdan sonra `flush()` yapılır, her 50 satırda bir `fsync`. Araç çökerse son satır yarım kalabilir; okuyucu yarım son satırı yok sayar.
- `ts`, koşu başlangıcından itibaren saniyedir (monoton saat). **Duvar saati ve koşu kimliği olaylara yazılmaz** (`run.json`'dadır; A2): böylece aynı tohum + aynı uygulama davranışı → bayt bayt aynı `events.jsonl`. `config_sha256` davranışı etkilemeyen `run.output_dir`'i içermez.
- Büyük veriler (ham UI ağacı, ekran görüntüsü, log kesiti) satıra gömülmez; kanıt deposuna yazılıp `E######` kimliğiyle referans verilir.

### Koşu Dizini Düzeni

```text
reports/<app_id>_<YYYYMMDDTHHMMSS>/
├── run.json                    # manifest: config kopyası, araç & bağımlılık sürümleri, cihaz bilgisi, seed, süre
├── events.jsonl                # tek gerçek kaynak
├── findings.json               # tekilleştirilmiş bulgular (events'ten türetilir, yeniden üretilebilir)
├── device_state_guard.json     # cihazda değiştirilen ayarların orijinal değerleri
├── aegis.log                   # aracın kendi teknik logu (debug)
├── evidence/
│   ├── screens/E000123.png
│   ├── trees/E000124.xml
│   ├── logs/E000125.txt
│   ├── stack/E000126.txt
│   └── files/E000127.txt       # run-as ile okunan prefs/db kesitleri (maskelenmiş)
├── static/
│   └── static_findings.json
├── network/
│   ├── flows.jsonl             # normalize edilmiş akış özetleri
│   ├── flows.mitm              # mitmproxy'nin ham kaydı (mitmweb ile açılabilir)
│   ├── endpoint_map.json
│   └── openapi.json
├── report.json                 # makine okunur tam rapor (şema sürümlü)
├── report.html                 # tek dosyalık, bağımsız görsel rapor
├── report.sarif                # (opsiyonel) CI / kod tarama araçları için
└── junit.xml                   # (opsiyonel) CI test sonucu
```

### Tohum (Seed) ve Saat

```python
# core/seeds.py
def derive_seed(master_seed: int, *labels: str) -> int:
    h = hashlib.sha256(f"{master_seed}|{'|'.join(labels)}".encode()).digest()
    return int.from_bytes(h[:8], "big")

class RunContext:
    def rng(self, *labels: str) -> random.Random:
        """Her bileşen kendi alt üretecini alır: ctx.rng("fuzzer"), ctx.rng("explorer", screen_hash).
        Böylece bir bileşene yeni rastgele çağrı eklemek diğerlerinin dizisini KAYDIRMAZ."""
        return random.Random(derive_seed(self.master_seed, *labels))
```

- `master_seed` verilmezse `secrets.randbits(32)` ile üretilir ve `run_started` olayına yazılır.
- `Clock` arayüzü (`now()`, `sleep()`) testlerde `FakeClock` ile değiştirilir; motor testleri gerçek beklemeden saniyeler içinde biter.

**Tekrarlanabilirlik sınırı (dürüst not):** Aynı seed, aynı **aksiyon kararlarını** üretir; ama uygulamanın kendi davranışı (ağ gecikmesi, zamanlayıcılar, sunucu verisi) deterministik değildir. Bu yüzden replay "en iyi çaba"dır: her adımda beklenen `screen_hash` ile gerçekleşen karşılaştırılır, sapma olursa `ReplayDivergence` kaydedilir ve kullanıcıya hangi adımda saptığı söylenir.

---

## 6. Android Sürücüsü — Modül Modül

`AndroidDriver` ince bir cephedir (facade); işi aşağıdaki modüller yapar. Her modül tek bir sorumluluğa sahiptir ve **fixture dosyalarıyla cihaz olmadan birim test edilebilir** (ayrıştırıcılar saf fonksiyondur).

| Modül | Sorumluluk | Dış bağımlılık |
|---|---|---|
| `adb.py` | `adb` komutlarını güvenli, zaman aşımlı çalıştırma | `adb` ikilisi |
| `emulator.py` | AVD başlatma/durdurma, açılış bekleme, snapshot | `emulator` ikilisi, `adb emu` |
| `device_state.py` | Cihaz ayarlarını değiştirme + guard + geri yükleme | `adb.py` |
| `install.py` | APK/split/AAB kurulum, sürüm doğrulama, kaldırma | `adb.py`, androguard (paket adı) |
| `ui.py` | UI ağacı okuma ve normalizasyon, ön plan tespiti | uiautomator2 |
| `input.py` | Aksiyonların uygulanması | uiautomator2, `adb.py` |
| `logcat.py` | Log okuyucu thread'leri + ayrıştırıcılar | `adb.py` |
| `exit_info.py` | `dumpsys activity exit-info` ayrıştırma | `adb.py` |
| `telemetry.py` | Bellek/CPU/thread/fd ölçümü | `adb.py` |
| `system_dialogs.py` | Sistem diyaloğu tanıma ve kapatma politikası | `ui.py` |
| `components.py` | Exported bileşen/deep link başlatma | `adb.py` |
| `storage.py` | `run-as` ile uygulama dosyalarını okuma | `adb.py` |
| `cert.py` | mitmproxy CA'sını cihaza/projeye hazırlama | `adb.py` |
| `driver.py` | `BaseDriver` gerçekleştirmesi, yetenek bildirimi | yukarıdakiler |

### 6.1 `adb.py` — Güvenli Komut Katmanı

```python
class AdbClient:
    def __init__(self, serial: str | None, adb_path: Path, default_timeout_s: float = 20.0): ...

    def run(self, *args: str, timeout_s: float | None = None, check: bool = True) -> CompletedCommand:
        """adb -s <serial> <args...> ; argüman listesiyle çalışır, ASLA shell=True değil."""

    def shell(self, *argv: str, timeout_s: float | None = None, check: bool = True) -> CompletedCommand:
        """Cihaz tarafında komut. Her argüman shlex.quote ile tırnaklanıp TEK komut satırı yapılır."""

    def exec_out(self, *argv: str, timeout_s: float | None = None) -> bytes:
        """Binary çıktı (screencap, run-as cat) için; satır sonu dönüşümü yok."""

    def popen_stream(self, *argv: str) -> subprocess.Popen[bytes]:
        """logcat gibi uzun süreli akışlar."""
```

**Kritik güvenlik kuralı — komut enjeksiyonu:** Fuzz payload'ları (`'; rm -rf /data/local/tmp/*; '`, backtick, `$()`) deep link URI'lerine ve intent extra'larına girer. `adb shell` argümanları cihazda **bir kabuk tarafından yeniden yorumlanır**. Bu yüzden:
- `shell()` her argümanı `shlex.quote` ile tırnaklar; ham string birleştirme yasaktır.
- Payload içeren her komut için birim testi: payload cihaz kabuğunda **literal** olarak kalmalı (test: `adb shell echo <quoted>` çıktısı payload'a eşit).
- `ui_injectable: false` payload'lar (null byte) kabuk argümanı olamaz; bunlar intent extra'larında `--es` yerine dosya tabanlı yöntemle veya hiç kullanılmaz (sınırlama olarak raporlanır).

**Hata sınıflandırma:** `error: device offline`, `device not found`, `no devices/emulators found` → `DeviceUnavailable`; zaman aşımı → `DriverTimeout`; `Failure [INSTALL_FAILED_*]` → `InstallFailed` (kod ayrıştırılır: `INSTALL_FAILED_NO_MATCHING_ABIS`, `INSTALL_FAILED_UPDATE_INCOMPATIBLE`, `INSTALL_FAILED_TEST_ONLY` → `-t` bayrağıyla yeniden dene, `INSTALL_FAILED_VERSION_DOWNGRADE` → `-d`).

**Yeniden bağlanma:** `DeviceUnavailable` alındığında `adb reconnect` + `wait-for-device` (en fazla 30 s) bir kez denenir; olmazsa kurtarma merdivenine iletilir.

### 6.2 `emulator.py` — Emülatör Yönetimi

| İşlem | Komut | Not |
|---|---|---|
| Başlat (GUI) | `emulator -avd <name> -netdelay none -netspeed full -no-boot-anim` | Geliştirme |
| Başlat (headless/CI) | `emulator -avd <name> -no-window -no-audio -no-boot-anim -gpu swiftshader_indirect -read-only` | `-read-only` aynı AVD'nin birden çok kopyasına izin verir, ama snapshot kaydını kapatır |
| Root için | `-writable-system` (yalnızca sistem CA yöntemi için gerekli) | Snapshot ile uyumsuzluklara dikkat |
| Açılış bekleme | `adb wait-for-device` → `getprop sys.boot_completed` == `1` → `getprop init.svc.bootanim` == `stopped` → `pm path android` başarılı | Zaman aşımı varsayılan 180 s |
| Snapshot kaydet | `adb emu avd snapshot save aegis_<pkg>_clean` | Kurulum + cihaz hazırlığı sonrası, ilk açılıştan **önce** |
| Snapshot yükle | `adb emu avd snapshot load aegis_<pkg>_clean` | Sonra açılış bekleme tekrar (kısa) |
| Snapshot listele | `adb emu avd snapshot list` | |
| Kapat | `adb emu kill` | Yalnızca aracın başlattığı emülatör kapatılır |

**Kural:** Araç, kullanıcının zaten açık olan emülatörünü kapatmaz. Emülatörü araç başlattıysa `run.json`'a `emulator_owned: true` yazılır ve yalnızca o durumda teardown'da kapatılır.

### 6.3 `device_state.py` — Cihaz Hazırlığı ve Guard

Her ayar değiştirilmeden önce mevcut değer okunup `device_state_guard.json`'a yazılır. Teardown ve `aegis doctor --restore` bu dosyayı ters sırayla uygular.

| Ayar | Okuma | Test değeri | Geri yükleme | Neden |
|---|---|---|---|---|
| Pencere animasyonu | `settings get global window_animation_scale` | `0` | eski değer | Determinizm ve hız |
| Geçiş animasyonu | `settings get global transition_animation_scale` | `0` | eski değer | |
| Animatör süresi | `settings get global animator_duration_scale` | `0` | eski değer | |
| Ekran zaman aşımı | `settings get system screen_off_timeout` | `1800000` | eski değer | Ekran kararmasın |
| Tam ekran bilgi penceresi (oyunlar) | `settings get secure immersive_mode_confirmations` | `confirmed` | eski değer (yoksa silinir) | |
| Şarjdayken açık kal | `settings get global stay_on_while_plugged_in` | `7` | eski değer | |
| Otomatik döndürme | `settings get system accelerometer_rotation` | `0` | eski değer | Döndürme kontrolü araçta |
| Kullanıcı döndürmesi | `settings get system user_rotation` | `0` | eski değer | |
| HTTP proxy | `settings get global http_proxy` | `127.0.0.1:<port>` | eski değer; eski değer `null` ise `settings put global http_proxy :0` | Ağ yakalama |
| Varsayılan IME | `settings get secure default_input_method` | uiautomator2 3.x IME'si, `d.set_input_ime(True)` (gerekirse; FastInputIME/`set_fastinput_ime` 3.x'te kullanımdan kalktı) | eski değer | Unicode girdi |
| adb reverse | `adb reverse --list` | `tcp:<port> tcp:<port>` | `adb reverse --remove tcp:<port>` | Cihazın host proxy'ye 127.0.0.1 ile ulaşması |
| Sistem CA (root yöntemi) | dosya var mı | geçici CA dosyası | dosyayı sil + gerekirse yeniden başlatma uyarısı | |

**Guard dosyası formatı:**

```json
{"run_id":"...","serial":"emulator-5554","created_at":"...","entries":[
  {"seq":1,"kind":"setting","namespace":"global","key":"window_animation_scale","original":"1.0","applied":"0"},
  {"seq":2,"kind":"reverse","spec":"tcp:8080 tcp:8080","original":null},
  {"seq":3,"kind":"setting","namespace":"global","key":"http_proxy","original":null,"applied":"127.0.0.1:8080"}
],"restored": false}
```

Guard girdisi ayar **değiştirilmeden önce** diske yazılır (fsync). Böylece araç tam ayarı değiştirirken çökse bile geri alma bilgisi vardır.

### 6.4 `install.py` — Kurulum

1. **Girdi tipi tespiti:** `.apk` (ZIP + `AndroidManifest.xml`), split klasörü/çoklu dosya, `.apks` (bundletool çıktısı), `.aab` (bundletool `build-apks --connected-device --local-testing` ile yerelde APK set'e çevrilir; Java gerekir).
2. **Meta veri:** androguard `APK` nesnesiyle paket adı, sürüm, `minSdk/targetSdk`, ABI listesi, `debuggable`, launcher Activity. (Statik analiz fazı zaten çalıştıysa önbellekten.)
3. **Uyumluluk:** `minSdk > cihaz API` → blocker. ABI uyumsuzluğu → uyarı.
4. **Kurulum:** tek APK `adb install -r -g <apk>`; split `adb install-multiple -r -g <apk...>`. `-g` çalışma zamanı izinlerini önceden verir (izin diyaloğu gürültüsünü azaltır). Yapılandırmada `grant_runtime_permissions: false` ise `-g` kullanılmaz; o zaman izin diyalogları keşfin parçası olur.
5. **Doğrulama:** `pm path <pkg>` + `dumpsys package <pkg> | versionCode` beklenen sürümle eşleşmeli.
6. **Önceki kurulum:** Aynı paket farklı imzayla kuruluysa `INSTALL_FAILED_UPDATE_INCOMPATIBLE` → yapılandırmada `allow_uninstall_existing: true` ise kaldır + kur, değilse blocker (kullanıcının verisini sessizce silmemek için).

### 6.5 `ui.py` — UI Ağacı ve Normalizasyon

**Okuma:** `d.dump_hierarchy(compressed=False, pretty=False, max_depth=50)` → XML. Zaman aşımı `ui.dump_timeout_s` (varsayılan 10 s). Aşılırsa (ör. sürekli animasyonlu ekran) bir kez `compressed=True` ile denenir; yine olmazsa `tree_available=False` + `ui_dump_failed` olayı.

**Yedek yol:** uiautomator2 servisi yanıt vermiyorsa `adb shell uiautomator dump /sdcard/aegis_ui.xml` + `adb exec-out cat` (daha yavaş, ~1–2 s, ama servisten bağımsız).

**XML öznitelik eşlemesi:**

| XML özniteliği | `UIElement` alanı | Not |
|---|---|---|
| `class` | `locator.class_name`, `element_type` eşlemesi | |
| `resource-id` | `locator.resource_id` | Boşsa `None` |
| `text` | `text`, `locator.text` | Canary/girdi içeriyorsa locator'a **yazılmaz** (girdiyle değişen metin kimlik olamaz) |
| `content-desc` | `content_desc`, `locator.content_desc` | |
| `hint` (API 26+, uiautomator2 bazı sürümlerde) | `hint` | Yoksa boş |
| `bounds="[x1,y1][x2,y2]"` | `bounds` | Regex ile ayrıştırılır; geçersizse öğe atlanır |
| `clickable`, `long-clickable`, `scrollable`, `checkable`, `checked`, `enabled`, `focused`, `password` | aynı adlı alanlar | `"true"/"false"` |
| `package` | `attributes["package"]` | Hedef paket mi? sistem diyaloğu mu? |
| `index` | `structural_path` hesaplaması | |
| (Compose) `resource-id` = testTag | `locator.resource_id` | Compose'da `testTagsAsResourceId = true` ise testTag'ler resource-id olarak görünür; AegisTarget bunu kullanır ve kullanıcıya önerilir. Etiket **paket öneki olmadan** gelir (`save_button`, `com.x:id/save_button` değil); ayrıştırıcı iki biçimi de kabul eder |

**Öğe tipi eşlemesi (`class` sonek eşlemesi, ilk eşleşen kazanır):**

| Sınıf soneki | ElementType |
|---|---|
| `EditText`, `AutoCompleteTextView`, `TextInputEditText`, `SearchView$SearchAutoComplete` | INPUT (`editable=True`) |
| `Button`, `ImageButton`, `FloatingActionButton`, `MaterialButton`, `Chip` | BUTTON |
| `CheckBox`, `CheckedTextView` | CHECKBOX |
| `Switch`, `SwitchCompat`, `SwitchMaterial`, `ToggleButton` | SWITCH |
| `RecyclerView`, `ListView`, `GridView`, `ScrollView`, `ViewPager` | LIST (`scrollable` özniteliği ayrıca) |
| `WebView` | WEBVIEW |
| `ImageView` | IMAGE |
| `TextView` | TEXT |
| `View` + `clickable=true` | BUTTON (Compose düğmeleri genelde `android.view.View` görünür) |
| `ViewGroup`, `FrameLayout`, `LinearLayout`, ... | CONTAINER |
| diğer | UNKNOWN |

**Editable tespiti:** Sınıf INPUT ise `editable=True`. Compose metin alanları `android.widget.EditText` olarak raporlanır. Ek olarak `focusable=true` + `class` içinde `Edit` geçen her şey.

**Kimlik hesaplama:** `element_id = sha1(resource_id | content_desc | class_name | structural_path | (text eğer statik metinse))[:12]`. `structural_path`: kökten düğüme `index` değerlerinin `/` ile birleşimi.

**Filtreleme:** Ağaçta hedef paket + izin verilen yabancı paketler (`allowed_foreign_apps`) + sistem diyaloğu paketleri tutulur; diğerleri (sistem çubuğu `com.android.systemui` bildirim alanı vb.) çıkarılır. Görünmez öğeler (bounds alanı 0, ekran dışında) atlanır.

**Ön plan tespiti:** `d.app_current()` → `{package, activity}` (uiautomator2 3.x'te `current_app` kaldırıldı); yedek: `dumpsys window | grep mCurrentFocus` ayrıştırma. `ScreenState.window_name` = Activity adı (kısa form `.MainActivity`).

**Ağaç var mı?** Hedef paketten gelen ve alanı ekranın %1'inden büyük etkileşimli öğe sayısı 0 ise ve tek bir büyük `View`/`SurfaceView`/`TextureView` ekranı kaplıyorsa → `tree_available=False` (Flutter erişilebilirlik kapalıysa, Unity, oyunlar). Motor `coordinate_grid` stratejisine geçer.

**WebView:** WebView içeriği erişilebilirlik ağacında kısmen görünür (Chromium erişilebilirliği açıksa düğümler gelir). Yetersizse WebView tek bir bölge olarak ele alınır ve içinde koordinat ızgarası uygulanır. (Chrome DevTools protokolüyle derin WebView testi gelecek fikridir.)

**Güvenli pencere:** Ekran görüntüsü tamamen siyahsa (piksel varyansı ~0) ve ağaçta öğe varsa → `secure_window=True` (FLAG_SECURE). Bu bir hata değildir; kanıt olarak ekran görüntüsü yerine ağaç XML'i kullanılır, raporda not edilir.

### 6.6 `input.py` — Aksiyon Eşleme

| ActionType | Birincil uygulama | Yedek | Not |
|---|---|---|---|
| TAP | Locator çözümle → `d.click(cx, cy)` | `adb shell input tap x y` | Çözümleme önceliği: resource_id → content_desc → class+text → structural_path → bounds |
| LONG_PRESS | `d.long_click(x, y, duration=0.8)` | `input swipe x y x y 800` | |
| INPUT_TEXT | Öğeyi seç → `d(resourceId=...).set_text(payload)` (erişilebilirlik ACTION_SET_TEXT) | `d.send_keys(payload, clear=True)` (uiautomator2 3.x IME'si, `set_input_ime(True)`) | `adb shell input text` **kullanılmaz** (boşluk, Unicode ve özel karakter sorunları) |
| CLEAR_TEXT | `clear_text()` | Ctrl+A + Del keyevent | |
| SWIPE | `d.swipe_ext(direction, scale=0.8)` veya koordinat | `input swipe` | |
| SCROLL | Kaydırılabilir öğe içinde `scroll.forward/backward` | SWIPE | |
| BACK | `d.press("back")` | `input keyevent KEYCODE_BACK` | |
| KEY | `d.press(key)` | `input keyevent` | ENTER, TAB, DEL, MENU |
| ROTATE | `d.set_orientation("l"|"n"|"r")` | `user_rotation` 1/0/3 — **`device_state.py` guard'ı üzerinden** (otomatik döndürme kapalıyken) | Döndürme sonrası `settle` 800 ms |
| BACKGROUND | `d.press("home")` | `input keyevent KEYCODE_HOME` | |
| FOREGROUND | `monkey -p <pkg> -c android.intent.category.LAUNCHER 1` | `am start -n <pkg>/<launcher>` | `monkey` mevcut görevi öne getirir, yeni görev başlatmaz |
| RAPID_TAP | Bkz. aşağıda | | |
| LAUNCH | `am start -W -n <pkg>/<launcher>` | `monkey ... 1` | `-W` başlangıç süresini (TotalTime) döndürür → telemetriye |
| RESET | `reset_app_state(level)` | | |
| WAIT | `clock.sleep(ms)` | | |
| OPEN_DEEP_LINK | `am start -W -a android.intent.action.VIEW -d <uri> <pkg>` | | URI `shlex.quote`'lu |
| START_COMPONENT | `am start -n <pkg>/<cls> <extras...>` / `am startservice` / `am broadcast -n` | | Bkz. Bölüm 9 |

**Uzun metin girişi:** 10.000 karakterlik `set_text` çoğu cihazda tek çağrıda çalışır ama bazı alanlarda yavaştır; zaman aşımı 15 s. Başarısız olursa 1.000 karakterlik parçalarla `send_keys` denenir. Sonra alan geri okunur (`get_text()`), `ActionResult.text_after` doldurulur (çok uzunsa yalnızca uzunluk + hash).

**RAPID_TAP gerçekçiliği:** Hedef aralık 50 ms'dir. Seçenekler ve gerçek davranış:

| Yöntem | Gerçekleşen aralık (tipik) | Kullanım |
|---|---|---|
| uiautomator2 `d.click` döngüsü (host'tan HTTP) | ~300 ms (GitHub'daki emülatörlerde ölçüldü) | Yedek: Android 11 ve öncesi ya da kabuk dokunamıyorsa |
| `adb shell` içinde tek komutla sıralı `cmd input tap` döngüsü | ~60–100 ms; Android 12, 13, 14 ve 16'da 20 dokunuşun 20'si ulaştı | **Birincil** (Android 12+); zaman damgası cihazın saatinden, dokunuş gerçekleşince yazılır |
| `adb shell` içinde tek komutla arka plana atılmış `input tap ... &` döngüsü | Başlatma ~50 ms aralıklı ama her `input` süreci ~150–300 ms JVM açılışı yaşar; dokunuşlar kümelenebilir; Android 16'da 20 dokunuşun 3'ü kayboldu | Kullanılmaz |
| `sendevent` ile ham dokunma olayları | En hassas | Kapsam dışı (cihaz giriş aygıtına bağımlı, root gerekir) |

Sürücü, gerçekleşen aralıkları `ActionResult.achieved` alanına yazar (`{"intervals_ms": [52, 48, 61, ...]}`, v2.1); orkestratör bunu `action_performed` olayına aktarır ve rapora "hedeflenen 20×50 ms, gerçekleşen ortalama 57 ms" olarak geçer. **Dürüstlük kuralı:** Zamanlama garanti edilemiyorsa rapor bunu söyler.

### 6.7 `logcat.py` — Olay Toplama

**Koşu başında:** `adb logcat -b all -c` (eski logları temizle) ve `adb logcat -G 16M` (tampon boyutunu büyüt; desteklenmezse sessizce geç).

**Okuyucu thread'leri:**

| Thread | Komut | Amaç |
|---|---|---|
| `crash` | `adb logcat -b crash -v epoch` | Java ve native çökmeler (Android'in ayrı crash buffer'ı; gürültüsüz) |
| `events` | `adb logcat -b events -v epoch am_anr:* am_crash:* am_proc_died:* am_proc_start:* am_kill:* *:S` | Süreç yaşam döngüsü ve ANR olayları |
| `main` | `adb logcat -b main,system -v epoch` | `ANR in`, canary eşleme, StrictMode, hata diyalogları |

Her thread satırları bir `queue.Queue`'ya yazar; `drain_events()` kuyruğu boşaltıp ayrıştırıcılardan geçirir. Akış koparsa (EOF, adb yeniden bağlandı) thread üstel geri çekilmeyle (0.5 → 8 s) yeniden başlar ve `technical` olayı (`name=log_stream_restarted`) yazılır (bu aralıkta kaçırılmış olay olabilir → raporda sınırlama).

**PID haritası:** Uygulama yeniden başladıkça PID değişir. `am_proc_start` olayları ve periyodik `pidof <pkg>` ile `pkg → {pid'ler}` haritası tutulur; satırlar PID'ye göre hedefe atanır. `logcat --pid` **kullanılmaz** (yeniden başlatmada takip edemez).

**Ayrıştırıcılar (saf fonksiyon, fixture testli):**

Java çökmesi (crash buffer):
```text
1733672712.345  8123  8123 E AndroidRuntime: FATAL EXCEPTION: main
1733672712.345  8123  8123 E AndroidRuntime: Process: com.example.notes, PID: 8123
1733672712.345  8123  8123 E AndroidRuntime: java.lang.IllegalStateException: Fragment EditorFragment not attached to a context.
1733672712.345  8123  8123 E AndroidRuntime: 	at androidx.fragment.app.Fragment.requireContext(Fragment.java:972)
1733672712.345  8123  8123 E AndroidRuntime: 	at com.example.notes.EditorFragment.onSave(EditorFragment.kt:88)
1733672712.345  8123  8123 E AndroidRuntime: Caused by: ...
```
- Başlangıç: `FATAL EXCEPTION:`; süreç: `Process: (\S+), PID: (\d+)`; istisna satırı: ilk `^[\w.$]+(Exception|Error|Throwable)`; frame'ler: `^\s+at ([\w.$<>]+)\(([^)]*)\)`; `Caused by:` zinciri ayrı tutulur (parmak izi için **kök neden** = son `Caused by` kullanılır).
- Bitiş: aynı PID'den farklı etiketli satır veya 500 ms sessizlik.

Native çökme (crash buffer, etiket `DEBUG`):
```text
... F DEBUG   : *** *** *** *** *** *** *** *** *** *** *** *** *** *** *** ***
... F DEBUG   : pid: 8123, tid: 8123, name: example.notes  >>> com.example.notes <<<
... F DEBUG   : signal 6 (SIGABRT), code -1 (SI_QUEUE), fault addr --------
... F DEBUG   :       #00 pc 000000000005e1ac  /apex/com.android.runtime/lib64/bionic/libc.so (abort+164)
... F DEBUG   :       #01 pc 0000000000001a2c  /data/app/~~x/com.example.notes-y/lib/x86_64/libaegisnative.so (Java_com_example_notes_Native_crash+44)
```
- Sinyal: `signal (\d+) \((SIG\w+)\)`; frame: `#(\d+) pc ([0-9a-f]+)\s+(\S+)(?: \((.+?)\+\d+\))?`.

ANR (main/system):
```text
... E ActivityManager: ANR in com.example.notes (com.example.notes/.MainActivity)
... E ActivityManager: PID: 8123
... E ActivityManager: Reason: Input dispatching timed out (... Waited 5001ms for MotionEvent)
```
Olaylar buffer'ı: `am_anr: [0,8123,com.example.notes,952745540,Input dispatching timed out ...]`, `am_crash: [8123,0,com.example.notes,952745540,java.lang.IllegalStateException,Fragment ... ,EditorFragment.kt,88]`, `am_proc_died: [0,8123,com.example.notes,...]`.

**Çift sayım önleme:** Aynı çökme hem crash buffer'da hem `am_crash`'te görünür. `(pid, istisna sınıfı, ±2 s)` anahtarıyla birleştirilir; crash buffer zengin içerik, `am_crash` doğrulama kaynağıdır.

**Canary eşleme:** Motor, canary listesini `BaseDriver.watch_strings()` ile sürücüye bildirir (v2.1, ADR 0017; sürücü motora bağımlı olmaz). `main` akışındaki her satır bu listeden kurulan Aho-Corasick otomatonuyla taranır (saniyede binlerce satırda bile ucuz). Eşleşme → `LOG_MATCH` olayı (satır, etiket, PID, canary kimliği). Satır **hedef paketin PID'sinden değilse** de raporlanır (ör. sistem `InputMethodService` logu) ama farklı rule_id ile (`PRIV-LOG-003`, INFO) — çünkü sızıntı uygulamadan değil sistemden olabilir.

### 6.8 `exit_info.py` — Resmi Çıkış Sebebi (API 30+)

Android 11'den beri sistem, bir uygulama sürecinin neden öldüğünü (`ApplicationExitInfo`) kaydeder: çökme, native çökme, ANR, düşük bellek, sinyal, kullanıcı isteği vb.

- Komut: `adb shell dumpsys activity exit-info <pkg>`
- Ne zaman: (a) süreç ölümü algılandığında (PID kayboldu), (b) koşu sonunda.
- Ayrıştırma: her kayıtta `pid`, `reason` (sayısal + metin: `ANR`, `CRASH`, `CRASH_NATIVE`, `LOW_MEMORY`, `SIGNALED`, `EXIT_SELF`, `USER_REQUESTED`, `EXCESSIVE_RESOURCE_USAGE`...), `timestamp`, `description`, `pss/rss`.
- Kullanım: `PROCESS_DIED` olayını **sebeple zenginleştirir**. Logcat okuyucu bir çökmeyi kaçırdıysa (akış kopması), exit-info yakalar → `STAB-DEATH-001` yerine doğru rule_id üretilir. `LOW_MEMORY` → `STAB-OOM-001`. `USER_REQUESTED`/`EXIT_SELF` aracın kendi `force-stop`'larıyla eşleşiyorsa yok sayılır (araç kendi öldürdüğü PID'leri kaydeder).
- Format sürümden sürüme değişebildiği için ayrıştırıcı **toleranslıdır**: bilinmeyen alanlar `metadata`'ya, ayrıştırılamayan kayıt ham metin olarak saklanır. API 30, 33, 34 fixture'ları test edilir.

### 6.9 `telemetry.py` — Bellek ve CPU

| Metrik | Komut | Ayrıştırma | Maliyet |
|---|---|---|---|
| PSS toplam | `dumpsys meminfo <pkg>` | `TOTAL PSS:\s+(\d+)` yoksa `TOTAL\s+(\d+)` | 200–600 ms |
| Java/Native heap | aynı çıktı, "App Summary" bölümü: `Java Heap:\s+(\d+)`, `Native Heap:\s+(\d+)` | | — |
| Activity/View sayısı | aynı çıktı, "Objects" bölümü: `Activities:\s+(\d+)`, `Views:\s+(\d+)` | **Activity sızıntısı için çok değerli** | — |
| CPU | `cat /proc/<pid>/stat` iki ölçüm arası `utime+stime` farkı / (geçen süre × `CLK_TCK`(100)) | çekirdek sayısına normalize | ~30 ms |
| Thread sayısı | `/proc/<pid>/stat` alan 20 | | — |
| Açık dosya sayısı | `run-as <pkg> ls /proc/<pid>/fd` (debug) | fd sızıntısı | ~50 ms |
| Başlangıç süresi | `am start -W` → `TotalTime` | | LAUNCH'ta |

**Örnekleme:** `telemetry.sample_every_n_actions` (varsayılan 5) + her yeni ekranda + her bulgu anında. `memory_trend` oracle'ı:
- En az 12 örnek, kayan pencere (son 10 dakika).
- Doğrusal regresyon eğimi > `slope_kb_per_min` (varsayılan 2048 KB/dk) ve R² > 0.8.
- **Ek sinyal (güveni yükseltir):** `Activities` sayısı, kullanıcı aynı ekrana geri döndüğü halde artmaya devam ediyorsa → `PERF-MEM-002` "Activity sızıntısı olası" (LIKELY).
- Yanlış pozitif azaltma: Ölçümden önce `am send-trim-memory <pkg> RUNNING_MODERATE` **gönderilmez** (uygulama davranışını değiştirir); bunun yerine tek tek değil trend kullanılır.

### 6.10 `system_dialogs.py` — Sistem Diyalogları

Ağaçta tanınan diyaloglar ve politika:

| Diyalog | Tanıma (paket + metin/ID) | Politika |
|---|---|---|
| "Uygulama durdu / keeps stopping" | paket `android` veya `com.android.systemui`; metin `(?i)keeps stopping|has stopped|durduruldu|durmaya devam` | Çökme kanıtı olarak ekran görüntüsü al → "Uygulamayı kapat"/"Close app" (`android:id/aerr_close`) |
| "Yanıt vermiyor / isn't responding" | metin `(?i)isn't responding|yanıt vermiyor`; ID `android:id/aerr_wait` | ANR kanıtı → yapılandırmaya göre "Bekle" (varsayılan bir kez) sonra "Kapat" |
| Çalışma zamanı izni | paket `com.google.android.permissioncontroller` / `com.android.permissioncontroller`; ID `permission_allow_button`, `permission_allow_foreground_only_button`, `permission_allow_one_time_button`, `permission_deny_button` | Tohumlu seçim: %80 izin ver, %20 reddet (reddetme de test edilmesi gereken bir yol). Seçim olaya yazılır. |
| Bildirim izni (API 33+) | aynı paket | aynı politika |
| Dosya/belge seçici | `com.android.documentsui`, `com.google.android.documentsui` | Emülatörde bir açılışta seçim tamamlanır, sonrakinde iptal edilir; fiziksel cihazda hep iptal (ADR 0054) |
| Tarayıcı / dış uygulama | hedef ve izinli liste dışı | BACK; olmazsa FOREGROUND |
| Sistem güncelleme/Play uyarıları | metin desenleri | Kapat |

Diyalog metinleri yerelleştirilmiştir; desenler hem İngilizce hem Türkçe içerir ve yapılandırmayla genişletilebilir. **Öneri:** Emülatör dilini İngilizce tutmak tanımayı en güvenilir yapar; araç preflight'ta dili okur (`getprop persist.sys.locale`) ve İngilizce/Türkçe dışıysa uyarır.

### 6.11 `storage.py` — Uygulama Depolaması İncelemesi

Yalnızca `debuggable=true` APK'larda `run-as` çalışır (root yoksa).

```text
run-as <pkg> ls -R /data/data/<pkg>          → dosya listesi
run-as <pkg> cat shared_prefs/<f>.xml         → (exec-out) host'a
run-as <pkg> cat databases/<f>.db             → host'ta sqlite3 ile tüm TEXT/BLOB alanlarında canary arama
run-as <pkg> ls files/ cache/ no_backup/      → küçük dosyalarda (< 1 MB) canary arama
```

- Ne zaman: koşu sonunda + her `storage.scan_interval_s` (varsayılan 120 s) + parola canary'si girilen bir formun gönderiminden 5 s sonra.
- Bulgu: Parola canary'si düz metin → `PRIV-STORE-001` (HIGH). Diğer canary'ler (ör. e-posta) → bilgi amaçlı `PRIV-STORE-002` (INFO; uygulama verisini saklaması doğal olabilir).
- EncryptedSharedPreferences/SQLCipher kullanılıyorsa canary bulunmaz → olumlu not ("şifreli depolama kullanılıyor olabilir").
- Kanıt: dosyanın ilgili satırı, değer maskelenerek.

### 6.12 Durum Sıfırlama (`reset_app_state`)

| Seviye | Komutlar | Süre | Yan etki |
|---|---|---|---|
| RESTART | `am force-stop <pkg>` → LAUNCH | 1–3 s | Bellek durumu sıfırlanır, disk kalır |
| CLEAR_DATA | `pm clear <pkg>` → (kurulumda `-g` kullanıldıysa) izinleri `pm grant <pkg> <perm>` ile yeniden ver → LAUNCH → setup_flows | 3–8 s | Giriş durumu kaybolur |
| REINSTALL | `uninstall` → install → LAUNCH → setup_flows | 10–30 s | |
| SNAPSHOT | `adb emu avd snapshot load aegis_<pkg>_clean` → açılış bekle → guard ayarlarını yeniden uygula (snapshot öncesi kaydedildiyse gerekmez) → LAUNCH | 5–15 s | Tüm cihaz durumu geri gelir; logcat okuyucular yeniden başlatılır |

> **Snapshot ve guard etkileşimi:** Snapshot, cihaz hazırlığından **sonra** alınır; böylece snapshot'a dönmek ayarları da test değerlerine getirir. Ama teardown'da guard yine orijinal değerlere döner. Snapshot'a proxy ayarı da gömülü olduğundan, proxy portu koşudan koşuya değişirse snapshot geçersizdir → snapshot adı porta göre sürümlenir (`aegis_<pkg>_<port>_<apkhash8>`).

### 6.13 `driver.py` — Yetenekler

```python
class AndroidDriver(BaseDriver):
    platform = Platform.ANDROID

    def capabilities(self) -> frozenset[Capability]:
        caps = {UI_TREE, SCREENSHOT, TAP, LONG_PRESS, INPUT_TEXT, CLEAR_TEXT, SWIPE, SCROLL,
                BACK, KEY_EVENT, ROTATE, BACKGROUND_FOREGROUND, RAPID_TAP,
                RESET_RESTART, RESET_CLEAR_DATA, RESET_REINSTALL, MEMORY_METRICS,
                CPU_METRICS, CRASH_EVENTS, DEEP_LINK, COMPONENT_LAUNCH, NETWORK_PROXY}
        if self._device.api_level >= 30: caps.add(EXIT_REASON)
        if self._device.is_emulator and self._snapshots_supported: caps.add(RESET_SNAPSHOT)
        if self._app.debuggable or self._device.is_rooted: caps.add(APP_STORAGE_READ)
        return frozenset(caps)
```

**Preflight kontrolleri:**

| Kontrol | Seviye | Düzeltme ipucu |
|---|---|---|
| `adb` bulundu ve sürümü ≥ 34 | blocker | `sdkmanager "platform-tools"` |
| Tam olarak bir cihaz veya `--device` verildi | blocker | `aegis devices` |
| Cihaz API ≥ 30 | warning (< 30 desteklenmez) | API 34 imajı |
| Cihaz emülatör mü | info | Fiziksel cihaz garanti dışı |
| Donanım hızlandırma (emülatörü araç başlatacaksa) | blocker | `emulator -accel-check` (Linux KVM, Windows WHPX/AEHD, macOS HVF) |
| uiautomator2 sunucusu cihazda başlatılabildi (3.x: atx-agent yok; sunucu Python paketiyle gelir ve bağlanınca cihaza itilir) | blocker | `adb` bağlantısını ve `/data/local/tmp` yazılabilirliğini kontrol et |
| APK minSdk ≤ cihaz API | blocker | |
| ABI uyumu | warning | arm64 imajı |
| Debuggable mı | info (değilse: depolama incelemesi ve kolay HTTPS kapalı) | Debug build |
| Ağ açıksa: CA stratejisi uygulanabilir mi | warning | Bölüm 7 |
| Cihaz dili EN/TR | warning | Emülatör dilini İngilizce yap |
| Önceki koşunun guard'ı geri yüklenmemiş | blocker | `aegis doctor --restore` |

---

## 7. Android'de Ağ Yakalama ve Sertifika Güveni

Bu bölüm, orijinal tasarımın en çok eksik kalan noktasıdır. "Proxy ayarla, trafik gelsin" çoğu modern uygulamada **çalışmaz**.

### 7.1 Sorunun Kaynağı

1. **Android 7+ (API 24):** Uygulamalar varsayılan olarak **kullanıcı tarafından eklenen CA'lara güvenmez**; yalnızca sistem CA'larına güvenir (uygulama `network_security_config` ile aksini söylemedikçe).
2. **Android 14 (API 34):** Sistem CA'ları `/system/etc/security/cacerts` yerine güncellenebilir **Conscrypt APEX modülünden** (`/apex/com.android.conscrypt/cacerts`) okunur. Root olsa bile eski "sistem deposuna dosya kopyala" yöntemi çalışmaz; her süreç için mount namespace düzeyinde müdahale gerekir.
3. **Proxy'yi yok sayan uygulamalar:** Bazı ağ yığınları (ör. Flutter/Dart'ın varsayılan HTTP istemcisi) sistem proxy ayarını kullanmaz.
4. **Sertifika sabitleme (pinning):** Uygulama belirli sertifika/anahtar bekler; proxy sertifikasını reddeder.

### 7.2 Yakalama Yolu (Trafik proxy'ye nasıl gelir?)

| Mod | Nasıl | Artı | Eksi |
|---|---|---|---|
| `system_proxy` (varsayılan) | `adb reverse tcp:P tcp:P` + `settings put global http_proxy 127.0.0.1:P` | Basit, root gerektirmez, guard ile geri alınır | Proxy'yi yok sayan uygulamaları yakalamaz |
| `wireguard` | mitmproxy `--mode wireguard` + emülatöre WireGuard istemci uygulaması + mitmproxy'nin ürettiği yapılandırma | Şeffaf; proxy ayarını yok sayan uygulamaları da yakalar; uygulama bazlı tünel mümkün | Ek uygulama kurulumu; VPN izni diyaloğu (bir kez, snapshot'a kaydedilir) |
| `none` | Ağ yakalama yok | — | Ağ oracle'ları kapalı; rapora sınırlama yazılır |

> **Neden `10.0.2.2` yerine `adb reverse`?** Emülatörde host'a `10.0.2.2` ile ulaşılabilir; ama `adb reverse` fiziksel cihazlarda da aynı şekilde çalışır ve host güvenlik duvarı sorunlarını azaltır. `10.0.2.2` yedek olarak desteklenir.

### 7.3 Güven Stratejisi (Uygulama proxy sertifikasına nasıl güvenir?)

> **Güncelleme (ADR 0031):** aşağıdaki `system_store_root` ve `apex_inject` satırları tek stratejide birleşti
> (`system_store_root`, API 30+): CA yalnızca hedef uygulamanın süreçlerine bağlanır, sistem bölümüne yazılmaz.

| Strateji | Ön koşul | Nasıl | Önerilen |
|---|---|---|---|
| **`debug_overrides`** | Kendi uygulamanın debug build'i | Projeye `network_security_config` eklenir (aşağıda). İki varyant: (a) `src="@raw/aegis_debug_ca"` — CA'yı uygulamaya gömmek, cihazda kurulum gerekmez; (b) `src="user"` — CA kullanıcı deposuna kurulur. `debug-overrides` yalnızca `android:debuggable=true` iken etkindir; release build'i etkilemez. | **Evet, birincil** |
| `system_store_root` | API ≤ 33, Google APIs imajı, `-writable-system` | `adb root` → `adb remount` → CA'yı `<subject_hash_old>.0` adıyla `/system/etc/security/cacerts/` altına kopyala → yeniden başlat | Release build test etmek gerekiyorsa |
| `apex_inject` (deneysel) | API 34+, root | `/system/etc/security/cacerts` + CA kopyası bir tmpfs'e bağlanır, Zygote ve çalışan uygulama süreçlerinin mount namespace'lerine `nsenter` ile bind-mount yapılır (HTTP Toolkit'in yayınladığı yöntem). API 35 emülatörlerde çalıştığı topluluk kaynaklarıyla doğrulanmış; API 36 için doğrulanmış kaynak yok (2026-12) | Yalnızca ileri kullanıcı; kararsız olabilir |
| `none` | — | Yalnızca düz HTTP ve TLS hata sinyalleri | |

**`debug_overrides` için projeye eklenecekler (araç `aegis cert export` ile üretir):**

```xml
<!-- app/src/debug/res/xml/network_security_config.xml  (yalnızca debug source set!) -->
<network-security-config>
    <debug-overrides>
        <trust-anchors>
            <certificates src="@raw/aegis_debug_ca" />   <!-- varyant (a): gömülü CA -->
            <certificates src="user" />                   <!-- varyant (b): kullanıcı CA -->
            <certificates src="system" />
        </trust-anchors>
    </debug-overrides>
</network-security-config>
```

```xml
<!-- app/src/debug/AndroidManifest.xml (manifest birleştirme ile yalnızca debug'a eklenir) -->
<application android:networkSecurityConfig="@xml/network_security_config" />
```

```bash
aegis cert export --format android-res --out app/src/debug/res/raw/aegis_debug_ca.pem
```

> **Dikkat:** Release `network_security_config`'inde `<certificates src="user"/>` **base-config** içinde bulunması bir güvenlik açığıdır; statik analiz bunu `STATIC-AND-NSC-002` (HIGH) olarak raporlar. `debug-overrides` içindeki değil.

**Kullanıcı CA kurulumu (varyant b) otomasyonu:** Android 11+ kullanıcı CA'larının Ayarlar üzerinden elle kurulmasını şart koşar. Araç seçenekleri: (1) root'lu emülatörde CA'yı `/data/misc/user/0/cacerts-added/<hash>.0` yoluna kopyalar; (2) root yoksa sertifikayı `/sdcard/Download/` altına koyar ve kullanıcıya tek seferlik yönerge gösterir; kurulum AVD'de kalıcıdır (ve snapshot'a girer).

### 7.4 Doğrulama: Yakalama Gerçekten Çalışıyor mu?

Preflight kesin karar veremez; bu yüzden **çalışma zamanı doğrulaması** yapılır:
- LAUNCH sonrası ilk `network.verify_window_s` (varsayılan 30 s) içinde:
  - Hedef uygulamadan en az bir **başarılı HTTPS** akışı → "HTTPS yakalama doğrulandı".
  - mitmproxy `tls_failed_client` olayları (istemci el sıkışmayı reddetti) → `NET-TLS-001` (INFO) + rapor sınırlaması: "Uygulama proxy CA'sına güvenmiyor veya pinning kullanıyor; HTTPS içeriği görülemedi. Çözüm: debug-overrides."
  - Hiç akış yok → "Uygulama ağ kullanmıyor veya proxy'yi yok sayıyor; `--network-mode wireguard` deneyin."
- Bu sonuç `report.json.limitations`'a ve HTML'de üst kısımda gösterilir.

---

## 8. APK Statik Analizi

### 8.1 Akış

```text
1. Güvenli açma: ZIP üye sayısı ≤ 20.000, toplam açılmış boyut ≤ 2 GB, yol geçişi kontrolü
2. androguard.core.apk.APK(path)          → manifest, izinler, bileşenler, imza, dosyalar
3. Ağ güvenlik yapılandırması XML'i       → kural değerlendirmesi
4. (opsiyonel, zaman sınırlı) AnalyzeAPK  → DEX sınıf/metot/string çapraz referansları
5. Sır tarayıcı                            → DEX string'leri + res/values + assets + raw
6. DynamicHints üretimi                    → exported bileşenler, deep link'ler, ekran listesi, hostlar
```

**Performans:** Tam DEX analizi (`AnalyzeAPK`) büyük uygulamalarda dakikalar ve GB'larca bellek alabilir. Bu yüzden iki seviye vardır: `static.depth: manifest` (saniyeler; yalnızca 1–3 ve 5'in kaynak kısmı) ve `static.depth: full` (DEX dahil; `static.timeout_s` varsayılan 300 s; aşılırsa kısmi sonuç + sınırlama).

### 8.2 Kural Kataloğu

| Rule ID | Kontrol | Şiddet | Güven |
|---|---|---|---|
| `STATIC-AND-001` | `android:debuggable="true"` (release imzalıysa) | HIGH | CONFIRMED |
| `STATIC-AND-002` | `android:allowBackup="true"` veya belirtilmemiş + `targetSdk < 31` (yedekleme kuralları yoksa) | LOW | CONFIRMED |
| `STATIC-AND-003` | `usesCleartextTraffic="true"` | MEDIUM | CONFIRMED |
| `STATIC-AND-004` / `STATIC-AND-004-SENSITIVE` | Exported Activity, izin koruması yok (aşağıdaki exported mantığına göre); hassas adlı (`Admin`, `Debug`, `Settings`, `Payment`) olanlar `-SENSITIVE` kimliğiyle | INFO (sayı) / MEDIUM (hassas adlı) | CONFIRMED |
| `STATIC-AND-005` | Exported Service izin korumasız | MEDIUM | CONFIRMED |
| `STATIC-AND-006` | Exported BroadcastReceiver izin korumasız | LOW | CONFIRMED |
| `STATIC-AND-007` | Exported ContentProvider izin korumasız (`readPermission`/`writePermission` yok) | HIGH | CONFIRMED |
| `STATIC-AND-008` | Provider `grantUriPermissions=true` + geniş `path` | MEDIUM | LIKELY |
| `STATIC-AND-009` | FileProvider `paths` XML'inde `<root-path>` veya `path="."` ile `<external-path>` | MEDIUM | CONFIRMED |
| `STATIC-AND-010` | Özel izin `protectionLevel="normal"` ile tanımlanıp hassas bileşeni koruyor | LOW | LIKELY |
| `STATIC-AND-011` | Düşük `targetSdkVersion` (Play'in güncel zorunlu seviyesinin 2+ altında; seviye `static.required_target_sdk` yapılandırmasından, 2026-12 itibarıyla 36) | LOW | CONFIRMED |
| `STATIC-AND-012` | `minSdkVersion < 24` (kullanıcı CA güveni varsayılan açık eski cihazlar) | INFO | CONFIRMED |
| `STATIC-AND-013` | Activity `taskAffinity` boş olmayan + `launchMode=singleTask` (task hijacking ipucu) | LOW | POSSIBLE |
| `STATIC-AND-014` | Tehlikeli izinler listesi (`READ_SMS`, `SYSTEM_ALERT_WINDOW`, `REQUEST_INSTALL_PACKAGES`, `QUERY_ALL_PACKAGES`, `MANAGE_EXTERNAL_STORAGE`, `READ_CONTACTS`, `ACCESS_BACKGROUND_LOCATION` ...) | INFO (gerekçe kontrolü önerisi) | CONFIRMED |
| `STATIC-AND-015` | Deep link `autoVerify` olmadan `http/https` şemalı intent filter (App Link doğrulanmamış) | LOW | CONFIRMED |
| `STATIC-AND-016` | Özel şemalı deep link'ler (bilgi + dinamik fuzz hedefi) | INFO | CONFIRMED |
| `STATIC-AND-NSC-001` | NSC `base-config cleartextTrafficPermitted="true"` | MEDIUM | CONFIRMED |
| `STATIC-AND-NSC-002` | NSC `base-config` veya `domain-config` içinde `<certificates src="user"/>` (debug-overrides dışında) | HIGH | CONFIRMED |
| `STATIC-AND-NSC-003` | Domain bazlı cleartext izni (liste) | LOW | CONFIRMED |
| `STATIC-AND-NSC-004` / `STATIC-AND-NSC-004-EXPIRED` | `pin-set` var (bilgi, olumlu) / `pin-set` süresi geçmiş (`expiration`) | INFO / MEDIUM | CONFIRMED |
| `STATIC-AND-CODE-001` | Boş gövdeli `checkServerTrusted` (X509TrustManager her şeye güveniyor) | HIGH | LIKELY |
| `STATIC-AND-CODE-002` | `HostnameVerifier` her zaman `true` / `ALLOW_ALL_HOSTNAME_VERIFIER` | HIGH | LIKELY |
| `STATIC-AND-CODE-003` | `WebView.setJavaScriptEnabled(true)` + `addJavascriptInterface` | MEDIUM | LIKELY |
| `STATIC-AND-CODE-004` | `WebSettings.setAllowFileAccessFromFileURLs/UniversalAccessFromFileURLs(true)` | HIGH | CONFIRMED |
| `STATIC-AND-CODE-005` | `onReceivedSslError` içinde `proceed()` | HIGH | LIKELY |
| `STATIC-AND-CODE-006` | `Cipher.getInstance("AES")` veya `".../ECB/..."` | MEDIUM | CONFIRMED |
| `STATIC-AND-CODE-007` | `MessageDigest.getInstance("MD5"|"SHA-1")` | LOW | POSSIBLE (bütünlük için kullanılıyor olabilir) |
| `STATIC-AND-CODE-008` | Sabit IV (`IvParameterSpec` + sabit dizi) | MEDIUM | POSSIBLE |
| `STATIC-AND-CODE-009` | `MODE_WORLD_READABLE/WRITEABLE` | HIGH | CONFIRMED |
| `STATIC-AND-CODE-010` | `Runtime.exec` / `ProcessBuilder` | INFO | CONFIRMED |
| `STATIC-AND-CODE-011` | `SQLiteDatabase.rawQuery/execSQL` + string birleştirme izi | MEDIUM | POSSIBLE |
| `STATIC-AND-CODE-012` | `Log.d/v/i` çağrılarında `password|token|secret` adlı değişken/sabit string | MEDIUM | POSSIBLE (dinamik canary ile doğrulanır) |
| `STATIC-AND-CODE-013` | Hedefsiz Intent ile, `FLAG_IMMUTABLE` olmadan kurulan `PendingIntent` (ADR 0102) | MEDIUM | LIKELY |
| `STATIC-AND-SIG-001` | Yalnızca v1 (JAR) imzası | MEDIUM | CONFIRMED |
| `STATIC-AND-SIG-002` | Release paketi "Android Debug" sertifikasıyla imzalı | HIGH | CONFIRMED |
| `STATIC-SECRET-*` | Gömülü sırlar (ortak sır tarayıcı) | Desene göre | POSSIBLE/LIKELY |
| `STATIC-AND-NATIVE-001` | Native kütüphane listesi + ABI (bilgi) | INFO | CONFIRMED |
| `STATIC-AND-NATIVE-002` | 64 bit native kütüphane 16 KB bellek sayfasını desteklemiyor | MEDIUM | CONFIRMED |

> **Şiddet tablosu notu (A1):** Şiddet `config/severity_rules.yaml`'da kural kimliği başına tektir (ADR 0006). Bu yüzden iki şiddetli kurallar alt kimlikle ayrılır: `STATIC-AND-004-SENSITIVE`, `STATIC-AND-NSC-004-EXPIRED`.

**Exported tespiti mantığı (yanlış yapmak çok kolay):**

```text
exported = android:exported özniteliği varsa → onun değeri
           yoksa: bileşenin en az bir <intent-filter>'ı var mı?
                    targetSdk >= 31 → (Android 12+) exported özniteliği ZORUNLU; yoksa kurulum başarısız olurdu → "belirsiz" + uyarı
                    targetSdk <  31 → intent-filter varsa TRUE, yoksa FALSE
           ContentProvider için: targetSdk <= 16 → varsayılan TRUE, sonrası FALSE
izin_korumalı = android:permission (veya provider için readPermission/writePermission) tanımlı
                ve o iznin protectionLevel'i signature|signatureOrSystem|dangerous
launcher Activity (MAIN/LAUNCHER) exported olmak zorundadır → bulgu üretmez
```

**Kod kuralları uygulama notu:** androguard `Analysis` nesnesinde `dx.find_methods(classname=..., methodname=...)` ile çağıran metotlar (xref) bulunur. Sonuç **konum** içerir (`sınıf->metot`); rapora "kod konumu" olarak yazılır (kaynak satır numarası yok — APK'da yalnızca bytecode var). Kütüphane paketleri (`androidx.`, `com.google.`, `okhttp3.`, `kotlin.`) `static.ignore_packages` ile varsayılan olarak hariç tutulur; aksi halde yanlış pozitif yağar.

### 8.3 `DynamicHints` (Android)

v2.1: Bu modeller `core/hints.py`'dedir (ADR 0015); statik analizör üretir, motor (`COMPONENTS` fazı) tüketir.

```python
class ComponentHint(_Model):
    kind: Literal["activity", "service", "receiver", "provider"]
    name: str                         # tam sınıf adı
    exported: bool | None             # None = belirsiz
    permission_protected: bool
    intent_filters: tuple[IntentFilterHint, ...]
    authorities: tuple[str, ...] = () # provider

class IntentFilterHint(_Model):
    actions: tuple[str, ...]
    categories: tuple[str, ...]
    schemes: tuple[str, ...]
    hosts: tuple[str, ...]
    paths: tuple[str, ...]            # path, pathPrefix, pathPattern birleşik gösterim
    mime_types: tuple[str, ...]
```

---

## 9. Statikten Dinamiğe: Bileşen ve Deep Link Fuzzing

Bu, Android'e özgü ve UI fuzzing'in ulaşamadığı yolları test eden en değerli eklerden biridir. `engine/component_fuzzer.py` ayrı bir faz (`COMPONENTS`) olarak, keşiften önce veya sonra (yapılandırmayla) çalışır. Varsayılan bütçe: toplam sürenin %10'u.

### 9.1 Exported Activity Fuzzing

Her exported (izin korumasız veya hedef pakete ait) Activity için:

```text
1. Boş başlatma:      am start -W -n <pkg>/<cls>
2. Filtre eşleşmeli:  her intent-filter için -a <action> -c <category> (-d <örnek uri>)
3. Extra mutasyonu:   payloads/intent_extras.yaml'dan anahtar/tip kombinasyonları
                       --es <key> <payload>   (string)
                       --ei <key> -1 / 2147483647
                       --ez <key> true
                       --eu <key> <bozuk uri>
                       --esa <key> a,b (dizi)
                       --es <key> ""  (boş)
4. Her başlatmadan sonra: settle 1.5 s → çökme/ANR oracle'ları → BACK / force-stop
```

**Extra anahtarlarını tahmin etme:** Statik analiz `full` derinlikte ise Activity sınıfında `getStringExtra("x")`, `getIntExtra("y", ...)`, `getParcelableExtra(...)` çağrılarının sabit string argümanları toplanır → gerçek anahtar adları. Bulunamazsa genel sözlük (`id`, `url`, `user_id`, `token`, `data`, `extra_*`).

**Not:** `getParcelableExtra` gerektiren ve parcel bekleyen extra'lar `am start` ile verilemez; bunlar için yalnızca "eksik extra" durumu test edilir (çoğu NPE buradan çıkar).

### 9.2 Service ve Receiver

- Service: `am start-foreground-service` / `am startservice -n <pkg>/<cls>` + extra mutasyonu. API 26+ arka plan servis kısıtlamaları nedeniyle `IllegalStateException` dönebilir (bu sistem davranışıdır, bulgu değildir; ayıklanır).
- Receiver: `am broadcast -n <pkg>/<cls> -a <action>` + extra mutasyonu.

### 9.3 ContentProvider

- Exported ve korumasız provider'lar için: `content query --uri content://<authority>/` + bilinen yollar (statikten `UriMatcher` sabitleri, yoksa `/`, `/users`, `/1`).
- Enjeksiyon: `content query --uri ... --where "1=1) --"` (SQLi ipucu), `--projection "*"`.
- Path traversal: `content read --uri content://<authority>/../../databases/x.db`.
- Oracle: yanıtta veri dönmesi (`STATIC-AND-007`'yi dinamik olarak **doğrular** → güven CONFIRMED'a yükselir ve şiddet HIGH/CRITICAL), çökme.

### 9.4 Deep Link Fuzzing

Statikten gelen her şema/host/yol deseni için:

```text
Taban:  notes://open/123
Mutasyonlar (payload kütüphanesinden):
  notes://open/                     (eksik segment)
  notes://open/abc                  (tip uyumsuzluğu)
  notes://open/-1, /99999999999999999999
  notes://open/../../etc            (yol geçişi)
  notes://open/123?redirect=https://evil.example   (açık yönlendirme ipucu)
  notes://open/<%00>, unicode, 10.000 karakter
  https://<applink-host>/<path>?q=<xss payload>   (WebView'e taşınıyorsa)
```

- Komut: `am start -W -a android.intent.action.VIEW -c android.intent.category.BROWSABLE -d <uri> <pkg>` (her URI `shlex.quote`).
- Oracle'lar: çökme (`STAB-CRASH-001`, `origin=static`, açıklamada "deep link ile tetiklendi"), WebView'de payload yansıması (ağ veya UI metninde), açık yönlendirme (uygulamanın dış hosta istek atması/tarayıcı açması → `LEFT_TARGET_APP` + hedef URL eşleşmesi → `DL-REDIR-001`, MEDIUM, POSSIBLE).

---

## 10. Orkestratör, Keşif, Fuzzing ve Stres — Android'e Özgü Notlar

Genel tasarım için Doküman 1 Bölüm 6–9 ile aynıdır; burada Android'e özgü kararlar:

| Konu | Android kararı |
|---|---|
| Faz sırası | `PREFLIGHT → STATIC → SETUP → (snapshot) → LAUNCH → SETUP_FLOWS → COMPONENTS? → EXPLORE ⇄ FUZZ → STRESS → NET_CHAOS → TEARDOWN → REPORT` |
| Settle (UI oturma) | Varsayılan 300 ms; `adaptive_settle`: aksiyon sonrası ağaç iki kez (100 ms arayla) aynı hash'i verirse beklemeyi bitir, en fazla 2 s. Animasyonlar kapalı olduğundan çoğu geçiş < 300 ms. |
| Ekran soyutlama | L1 varsayılan; **Compose/tek Activity** uygulamalarda Activity adı değişmediği için uyarlamalı L2 sık devreye girer. Yapılandırma: `abstraction_level: auto`. |
| Keşifte kapsam ölçüsü | `declared_screens` = manifest Activity'leri (launcher hariç, kütüphane Activity'leri hariç). Ziyaret edilen Activity oranı raporda. Compose uygulamaları için bu oran anlamsızdır (tek Activity) → rapor ekran hash sayısını ana metrik yapar. |
| Klavye | Yazılım klavyesi ekranın yarısını kaplar ve öğeleri gizler. Girdi sonrası `d.press("back")` **yapılmaz** (formdan çıkabilir); bunun yerine `hide_keyboard` (uiautomator2) veya hedef buton görünür değilse kaydırma. |
| Bildirim çekmecesi | Keşif sırasında yanlışlıkla açılırsa (swipe yukarıdan) `LEFT_TARGET_APP` → BACK. Swipe başlangıç noktaları ekranın üst %8'inden başlamaz. |
| Döndürme | `ROTATE` sonrası ekran boyutları değişir; `Bounds` locator'ları geçersizleşir. Replay'de bounds yalnızca son çare olduğu için sorun olmaz. |
| Stres hedefi | Gönderim adayları; ağ açıksa son 60 s içinde POST/PUT/DELETE tetiklemiş butonlar öncelikli (ağ-UI korelasyonu). |
| Bellek baskısı | `am send-trim-memory <pkg> RUNNING_CRITICAL` ve `BACKGROUND` → `am kill <pkg>` (arka planda öldürme; Android'in süreç öldürmesini taklit) → FOREGROUND: **süreç ölümü sonrası durum geri yükleme** testi. Bu Android'e özgü ve değerli bir hata sınıfıdır (`savedInstanceState` hataları). |
| Toast / Snackbar | Kısa ömürlü; `error_dialog` oracle'ı Snackbar metinlerini de tarar (`com.google.android.material.snackbar` sınıfı). |

**"Süreç ölümü sonrası geri yükleme" stres senaryosu (Android'e özel):**

```text
1. Hedef bir ekranda form doldur (canary ile)
2. BACKGROUND (HOME)
3. am kill <pkg>            # yalnızca arka plandaki süreci öldürür, görevi korur
4. FOREGROUND (son görevlerden geri dönüş: monkey launcher değil, `am start` ile değil;
   `input keyevent KEYCODE_APP_SWITCH` + son görev seçimi, yedek: monkey)
5. Oracle: çökme? form verisi kayboldu mu? (bilgi) ekran aynı mı?
```

---

## 11. Oracle'lar (Android)

Doküman 1 Bölüm 10'daki katalog geçerlidir. Android'e özgü kaynak eşlemesi:

| Rule ID | Android kaynak(lar)ı |
|---|---|
| `STAB-CRASH-001` | crash buffer `FATAL EXCEPTION` + `am_crash` + exit-info `CRASH` |
| `STAB-CRASH-002` | crash buffer `DEBUG` tombstone + exit-info `CRASH_NATIVE` |
| `STAB-CRASH-003` | LAUNCH sırasında veya `am start -W` sonrası 5 s içinde çökme |
| `STAB-ANR-001` | `am_anr` + `ANR in` + exit-info `ANR` + "yanıt vermiyor" diyaloğu |
| `STAB-DEATH-001` | `pidof` kayboldu / `am_proc_died` + exit-info sebebi |
| `STAB-OOM-001` | exit-info `LOW_MEMORY` / `am_kill` lmk |
| `PERF-MEM-001/002` | `dumpsys meminfo` trendi / `Activities` nesne sayısı |
| `PRIV-LOG-001/002/003` | `main,system` buffer canary eşleşmesi |
| `PRIV-STORE-001/002` | `run-as` ile prefs/db/files |
| `CMP-CRASH-001` | Bileşen/deep link fuzz'ı sırasında çökme (aynı parmak izi UI'da da görüldüyse birleştirilir, `origin` listesi tutulur) |
| `CMP-PROV-001` | Exported provider veri döndürdü (dinamik doğrulama) — HIGH, CONFIRMED |
| `DL-REDIR-001` | Deep link parametresiyle dış hosta yönlendirme |

---

## 12. Ağ Kaosu, Offline Mock ve IDOR (Android Bağlamı)

Tasarım Doküman 1 Bölüm 14 ile aynıdır. Android'e özgü notlar:

- **Backend erişimi:** AegisTarget backend'i host'ta `127.0.0.1:8000` üzerinde çalışır; emülatör içinden `adb reverse tcp:8000 tcp:8000` ile `127.0.0.1:8000` olarak erişilir (veya `10.0.2.2:8000`). `scope.yaml`'da `allowed_hosts` bu adresleri içerir.
- **Kimlik materyali:** Android uygulamaları genelde `Authorization: Bearer` başlığı veya OkHttp `CookieJar` kullanır; her ikisi de `SessionStore` tarafından yakalanır.
- **İki kullanıcı:** `setup_flows.login_user_a` ve `login_user_b`; Authz modülü A ile gezinme kaydı yaptıktan sonra `CLEAR_DATA` → B ile giriş → B'nin token'ı yakalanır. Alternatif: kullanıcı token'ları doğrudan `scope.yaml`'a ortam değişkeni referansıyla verir.
- **Kaos + çökme korelasyonu:** OkHttp/Retrofit/Gson/Moshi/kotlinx.serialization istisnaları (`JsonDataException`, `JsonSyntaxException`, `SerializationException`, `SocketTimeoutException`) yakalanmamışsa çökme olur; `NET-CHAOS-001` açıklamasında kural ve istisna eşleşmesi gösterilir ("`chaos.drop_field` → `items` alanı silindi → `JsonDataException: Required value 'items' missing`").

---

## 13. Kanıt ve Raporlama (Android)

- **Ekran görüntüsü:** `d.screenshot(format="raw")` (PNG baytları) birincil; yedek `adb exec-out screencap -p`. Ortalama 150–400 ms.
- **UI ağacı kanıtı:** Ham XML (`evidence/trees/`), bulgu anında ve yeni ekranlarda.
- **Log kanıtı:** Çökme bloğu (stack trace) ayrı dosya; ±5 s log penceresi ayrı dosya.
- **Android'e özel rapor alanları:** `app.package`, `version_name/code`, `min/target SDK`, `debuggable`, cihaz API ve ABI, Activity kapsama oranı, "HTTPS yakalama durumu" rozeti (doğrulandı / reddedildi / akış yok / kapalı), exported bileşen fuzz özeti (test edilen bileşen sayısı, çöken sayısı), deep link fuzz özeti.
- **MASVS eşlemesi:** Bulgular OWASP MASVS v2 kontrol gruplarıyla eşlenir (`MASVS-STORAGE`, `MASVS-CRYPTO`, `MASVS-AUTH`, `MASVS-NETWORK`, `MASVS-PLATFORM`, `MASVS-CODE`, `MASVS-RESILIENCE`) — raporda gruplama seçeneği.

---

## 14. Yapılandırma ve CLI (Android)

### 14.1 Android'e özgü yapılandırma bloğu

```yaml
platform:
  android:
    device_serial: null              # birden çok cihaz varsa zorunlu
    avd_name: aegis34                # verilirse ve cihaz yoksa emülatör başlatılır
    headless: false
    boot_timeout_s: 180
    use_snapshot: true
    snapshot_name: auto              # aegis_<pkg>_<port>_<apkhash8>
    disable_animations: true
    grant_runtime_permissions: true  # install -g
    allow_uninstall_existing: false
    permission_dialog_policy: {allow: 0.8, deny: 0.2}
    ui:
      dump_timeout_s: 10
      fallback_uiautomator_cli: true
      allowed_foreign_apps: ["com.google.android.permissioncontroller", "com.android.permissioncontroller", "com.android.documentsui"]
    input:
      long_text_chunk: 1000
      hide_keyboard_after_input: true
    telemetry:
      meminfo_every_n_actions: 5
      fd_metrics: auto               # debuggable ise açık
    storage:
      scan: auto                     # debuggable ise açık
      scan_interval_s: 120
    components:
      enabled: true
      budget_ratio: 0.10
      include: [activity, service, receiver, provider]
      deep_links: true
    stress:
      process_death_restore: true    # am kill senaryosu
network:
  mode: system_proxy                 # system_proxy | wireguard | none
  ca_strategy: debug_overrides       # auto | debug_overrides | system_store_root | none (ADR 0031)
  verify_window_s: 30
static:
  depth: manifest                    # manifest | full
  required_target_sdk: 36            # STATIC-AND-011 eşiği (Play zorunlu seviyesi, 2026-12)
  timeout_s: 300
  ignore_packages: ["androidx.", "android.support.", "com.google.", "kotlin.", "kotlinx.", "okhttp3.", "okio.", "retrofit2.", "com.squareup."]
```

### 14.2 Komut örnekleri

```bash
# Ortam kontrolü
aegis doctor --platform android

# AI'sız, 5 dakikalık agresif stres + ağ kaosu (orijinal örneğin karşılığı)
aegis run --platform android --artifact ./samples/note_app.apk \
  --duration 300 --mode aggressive --enable-proxy --enable-proxy-chaos --seed 424242

# Hızlı duman testi (CI)
aegis run --platform android --artifact app-debug.apk --mode quick --fail-on high --format html,json,junit

# Yalnızca statik
aegis static --artifact app-release.apk --depth full --format sarif

# Bulguyu yeniden üret ve küçült
aegis replay reports/com.example.notes_20261208T174512 --until F-0002
aegis minimize reports/com.example.notes_20261208T174512 --finding F-0002

# Debug build için CA kaynağını projeye çıkar
aegis cert export --format android-res --out app/src/debug/res/raw/aegis_debug_ca.pem

# IDOR (kuru çalıştırma)
aegis authz --run reports/com.example.notes_20261208T174512 --scope config/scope.yaml --dry-run
```

---

## 15. AegisTarget — Android Referans Hedef Uygulaması

AegisTarget, **hataları bilinen** küçük bir not uygulamasıdır. Derleme ayarları (v2.1): `minSdk 26`, `targetSdk 34`, `compileSdk 37.2` (Compose BOM 2026.12 kütüphaneleri 37.1+ şart koşuyor; compileSdk çalışma davranışını değiştirmez), AGP 9.x (yerleşik Kotlin), Compose BOM, JDK 17. Aracın her özelliği, bu uygulamadaki belirli bir hatayı bulabildiğiyle kanıtlanır. Kotlin + Jetpack Compose (bir ekranı klasik View sistemiyle; iki UI teknolojisini de test etmek için).

### 15.1 Ekranlar

| Ekran | Teknoloji | İçerik |
|---|---|---|
| `LoginActivity` | View | e-posta, parola, "Giriş" (backend'e POST /login) |
| `MainActivity` (Compose) | Compose, `testTagsAsResourceId = true` | Not listesi (GET /notes), "Yeni Not" FAB, ayarlar |
| `EditorFragment` (MainActivity içinde) | View tabanlı Fragment | başlık, içerik, "Kaydet" |
| `HeavyScreen` | Compose | "Ağır işlem" butonu |
| `LeakyActivity` | View | Her açılışta kendini statik listeye ekler |
| `NativeScreen` | Compose + JNI | "Native test" alanı |
| `ExportedDebugActivity` | View, `exported=true`, izin yok | `intent.getStringExtra("user_id")!!` |
| `DeepLinkActivity` | View | `notes://open/{id}` |
| `SettingsActivity` | View | "Hesabı sil" (tehlikeli aksiyon testi), "Çıkış" |

### 15.2 Enjekte Hatalar ve Beklenen Bulgular (`expected_findings.yaml`)

```yaml
version: 1
app: com.aegis.target
expected:
  - {id: T01, rule_id: STAB-CRASH-001, hint: "EditorFragment title length > 5000 → IllegalArgumentException", via: fuzz}
  - {id: T02, rule_id: STAB-ANR-001,   hint: "HeavyScreen button sleeps 10s on main thread", via: explore}
  - {id: T03, rule_id: STAB-CRASH-001, hint: "rotate during save → IllegalStateException fragment not attached", via: stress}
  - {id: T04, rule_id: STAB-CRASH-002, hint: "NativeScreen input 'boom' → abort()", via: fuzz}
  - {id: T05, rule_id: PERF-MEM-002,   hint: "LeakyActivity static list", via: explore}
  - {id: T06, rule_id: NET-DUP-001,    hint: "Save without debounce → duplicate POST /notes", via: stress, requires: network}
  - {id: T07, rule_id: PRIV-LOG-001,   hint: "Log.d(TAG, \"login $email $password\")", via: setup_flow|fuzz}
  - {id: T08, rule_id: PRIV-STORE-001, hint: "prefs.putString(\"pwd\", password)", via: fuzz, requires: debuggable}
  - {id: T09, rule_id: NET-CLEAR-002,  hint: "POST http://127.0.0.1:8000/login (cleartext)", via: setup_flow, requires: network}
  - {id: T10, rule_id: CMP-CRASH-001,  hint: "ExportedDebugActivity without user_id extra → NPE", via: components}
  - {id: T11, rule_id: CMP-CRASH-001,  hint: "notes://open/abc → NumberFormatException", via: components}
  - {id: T12, rule_id: NET-CHAOS-001,  hint: "GET /notes without 'items' → JsonDataException", via: net_chaos, requires: network}
  - {id: T13, rule_id: STATIC-AND-002, hint: "allowBackup=true", via: static}
  - {id: T14, rule_id: STATIC-AND-004-SENSITIVE, hint: "ExportedDebugActivity", via: static}
  - {id: T15, rule_id: STATIC-SECRET-AWS, hint: "fake AWS key in strings.xml: AKIA + 16 chars", via: static}
  - {id: T16, rule_id: STAB-CRASH-001, hint: "process death restore: EditorFragment draft lateinit not restored", via: stress}
  - {id: T17, rule_id: AUTHZ-IDOR-001, hint: "backend GET /notes/{id} no ownership check", via: authz, requires: [network, scope]}
  - {id: T18, rule_id: AUTHZ-NOAUTH-001, hint: "backend GET /admin/stats unauthenticated", via: authz, requires: [network, scope]}
negative:                                  # BULUNMAMASI gerekenler (yanlış pozitif kontrolü)
  - {rule_id: NET-TLS-001, reason: "debug-overrides ile CA güvenilir olmalı"}
  - {rule_id: PRIV-STORE-001, location: "EncryptedSharedPreferences 'secure_prefs'"}
```

### 15.3 Backend (`test-targets/backend`, FastAPI)

| Uç nokta | Hata |
|---|---|
| `POST /login` | Düz HTTP üzerinden de çalışır (T09); token döner |
| `GET /notes` | Normal; kaos ile `items` silinince istemci çöker (T12) |
| `POST /notes` | İdempotent değil, debounce yok (T06) |
| `GET /notes/{id}` | **Sahiplik kontrolü yok** (T17) |
| `GET /admin/stats` | **Kimlik doğrulama yok** (T18) |
| `GET /search?q=` | SQL hata mesajını 500 gövdesinde döndürür (`NET-5XX-002`) |

Backend tek dosyalık, SQLite tabanlı, `uvicorn` ile `127.0.0.1:8000`'de çalışır; testlerden önce sıfırlanır (`POST /__reset`, yalnızca test modunda).

---

## 16. Test Stratejisi ve Fixture'lar

### 16.1 Cihazsız birim testleri (her commit)

| Modül | Fixture | Test edilen |
|---|---|---|
| `logcat.py` ayrıştırıcıları | `tests/fixtures/android/logcat/{java_crash,java_crash_caused_by,native_abort,native_segv,anr_input,anr_broadcast,am_events,interleaved_two_pids}.txt` | Doğru olay sayısı/tipi/PID, kök neden, frame listesi, çift sayım birleştirme |
| `exit_info.py` | `dumpsys_exit_info_api30.txt`, `_api33.txt`, `_api34.txt` | Sebep eşleme, toleranslı ayrıştırma |
| `telemetry.py` | `meminfo_api30.txt`, `meminfo_api34.txt`, `proc_stat.txt` | PSS, heap, Activities, CPU hesabı |
| `ui.py` | `ui_view_login.xml`, `ui_compose_main.xml`, `ui_flutter_empty.xml`, `ui_permission_dialog.xml`, `ui_crash_dialog.xml`, `ui_webview.xml` | Öğe sayısı, tipler, editable, tree_available, diyalog tanıma |
| `screen_abstraction.py` | Aynı ekranın farklı metinli/kaydırılmış 2 XML'i; farklı ekranlar | L1/L2 eşitlik/farklılık |
| `android_apk.py` | Küçük test APK'ları (AegisTarget debug/release), bozuk ZIP, zip-slip ZIP | Kural sonuçları, güvenli açma |
| `adb.py` | — | Tırnaklama: zararlı payload listesiyle `shlex` round-trip (cihazsız: komut satırı oluşturma testi) |
| `fingerprint.py` | Aynı çökmenin satır numarası farklı 2 versiyonu | Aynı parmak izi |
| `device_state.py` | Sahte AdbClient | Guard sırası, geri yükleme tersten, çökme sonrası restore |

### 16.2 Sözleşme testi (Fake + Android)

`tests/contract/test_driver_contract.py` her sürücü için: `capabilities()` beyan ettiği her ActionType için `perform` `UNSUPPORTED` dönmemeli; `get_screen()` geçerli `ScreenState` döndürmeli; `drain_events()` bloklamamalı (< 50 ms); `teardown()` iki kez çağrılabilmeli; `teardown()` sonrası guard'daki tüm ayarlar orijinal değerde.

### 16.3 Cihaz entegrasyon (gecelik, `-m device`)

- Emülatör başlat (snapshot'tan) → AegisTarget kur → her alt sistem için hedefli test (ör. `test_logcat_catches_T10` exported activity'yi doğrudan başlatır ve olay bekler).

### 16.4 Uçtan uca tespit matrisi (sürüm öncesi, `-m e2e`)

- `aegis run --mode standard --duration 900 --seed {1,2,3} --enable-proxy --enable-proxy-chaos` + `aegis authz`.
- `expected_findings.yaml` ile karşılaştırma: **bulundu / kaçırıldı / beklenmeyen**. Kabul: 3 seed'in en az 2'sinde T01–T16'nın ≥ %85'i; `negative` listesinden hiçbiri.

---

## 17. Performans Bütçesi

| İşlem | Hedef süre (API 34 x86_64, KVM/WHPX) |
|---|---|
| Emülatör soğuk açılış | < 60 s |
| Snapshot yükleme | < 10 s |
| APK kurulum (20 MB) | < 10 s |
| UI ağacı okuma | p50 < 400 ms, p95 < 1.2 s |
| TAP + settle | < 500 ms |
| INPUT_TEXT (256 karakter) | < 600 ms; (10.000) < 5 s |
| Ekran görüntüsü | < 400 ms |
| `dumpsys meminfo` | < 600 ms |
| Ortalama aksiyon hızı (keşif) | ≥ 1 aksiyon/s |
| Statik analiz (manifest) | < 10 s; (full, 30 MB APK) < 300 s |
| 5 dakikalık koşu toplam ek yükü (kurulum+rapor) | < 90 s |

Bu hedefler gecelik koşularda ölçülür; `run.json` içinde süreler (`timings`) tutulur ve gerilemeler grafiklenebilir.

---

## 18. Riskler ve Bilinen Sınırlamalar

| # | Risk / sınırlama | Etki | Azaltma |
|---|---|---|---|
| A1 | Release build'de HTTPS görülemez (API 34+, root yok) | Ağ oracle'ları kör | `limitations` + `NET-TLS-001`; debug build önerisi |
| A2 | uiautomator2 servisi düşer/yavaşlar | Aksiyon kaybı | Watchdog, servis yeniden başlatma, CLI dump yedeği |
| A3 | Flutter (semantics kapalı) / oyunlar ağaç vermez | Keşif zayıf | `coordinate_grid`, algısal hash; raporda belirtilir |
| A4 | Compose'da resource-id yok (testTag kapalı) | Locator kırılgan → replay zayıf | content_desc/text/structural_path; kullanıcıya `testTagsAsResourceId` önerisi |
| A5 | Emülatör dili İngilizce/Türkçe değil | Sistem diyalogları tanınmaz | Preflight uyarısı; desenler yapılandırılabilir |
| A6 | RAPID_TAP zamanlaması garanti değil | Yarış hataları kaçabilir | Gerçek aralıkları ölç ve raporla |
| A7 | Logcat akışı kopması | Çökme kaçabilir | Exit-info ile çapraz doğrulama; kopma aralığı raporda |
| A8 | `pm clear` izinleri de siler | İzin diyalogları geri gelir | Kurulumda verilen izinleri yeniden `pm grant` |
| A9 | Null byte ve bazı kontrol karakterleri UI'dan girilemez | Bazı girdi hataları test edilemez | `ui_injectable: false` → ağ mutasyonunda kullanılır; sınırlama raporu |
| A10 | API 34+ `apex_inject` kararsız | Ağ yakalama başarısız | Deneysel bayrak; birincil yol debug-overrides |
| A11 | Gerçek backend'e fuzz verisi yazılır | Kirli veri | Staging/yerel backend; canary önekiyle temizlik; `submit_after_input: false` seçeneği |
| A12 | WireGuard modu VPN izin diyaloğu ister | İlk kurulumda elle onay | Bir kez onaylanıp snapshot'a kaydedilir |
| A13 | (v2.1) uiautomator2 3.x API'si 2.x'ten farklı (IME, atx-agent, `current_app`) | İnternetteki eski örnekler yanıltır | Yalnızca `ui.py`/`input.py` adaptörü; 3.x sözleşme testleri |
| A14 | (v2.1) Geliştirme Windows host'ta, CI Linux'ta | Yol, hızlandırma ve süreç başlatma farkları | CI'da Windows unit test işi; `spawn` uyumlu ProxyManager; `doctor` her iki host için ipucu |
