# AegisLocal — Teknik Tasarım Dokümanı (Tam Proje)

| Alan | Değer |
|---|---|
| **Proje** | AegisLocal: Yerel-Öncelikli, Çok Platformlu Güvenlik, Stres ve Kaos Testi Orkestratörü |
| **Doküman** | 1 / 4 — Tam proje teknik tasarımı (TDD) |
| **Sürüm** | 2.1 (v2.0 + araştırma revizyonu; v1.0 taslağının gözden geçirilmiş, genişletilmiş hali) |
| **Tarih** | 9 Aralık 2026 (v2.0: 8 Aralık 2026) |
| **Dil / Ekosistem** | Python 3.12+ (CI: 3.12 ve 3.13), Pydantic v2, Typer |
| **Platformlar** | Android (birincil), Windows (ikincil), iOS (statik + macOS simülatör, son faz) |
| **Bağlı dokümanlar** | Doküman 2: Android TDD · Doküman 3: Tam proje yol haritası · Doküman 4: Android yol haritası |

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

## İçindekiler

1. Özet ve amaç
2. Kapsam, hedefler ve hedef olmayanlar
3. v1.0 taslağından yapılan değişiklikler
4. Mimari genel bakış
5. Çekirdek sözleşmeler
6. Orkestratör ve çalışma döngüsü
7. Ekran soyutlama ve keşif
8. Fuzzing motoru, payload kütüphanesi ve canary sistemi
9. Stres (Chaos Monkey) modu
10. Oracle kataloğu
11. Kurtarma (recovery) ve durum sıfırlama
12. Platform sürücüleri (Android, Windows, iOS)
13. Statik analiz motoru
14. Ağ katmanı: yakalama, kaos, mock ve yetkilendirme (IDOR) testleri
15. Opsiyonel yerel LLM danışmanı
16. Kanıt deposu ve raporlama
17. Replay ve minimizasyon
18. Yapılandırma, kapsam dosyası ve CLI
19. Güvenlik, gizlilik ve etik sınırlar
20. Test stratejisi ve referans hedef uygulama (AegisTarget)
21. Performans, eşzamanlılık ve kaynak yönetimi
22. CI/CD entegrasyonu ve paketleme
23. Risk kaydı
24. Mimari karar kayıtları (ADR) listesi
25. Sözlük

---

## 1. Özet ve Amaç

AegisLocal, derlenmiş uygulama paketlerini (`.apk`, `.exe`, `.ipa`/`.app`) **tamamen yerel** bir ortamda çalıştırıp şu dört işi tek bir koşuda birleştiren modüler bir test orkestratörüdür:

1. **Statik analiz:** Uygulama çalışmadan önce paket içindeki yapılandırma hatalarını, tehlikeli izinleri, gömülü sırları ve zayıf güvenlik bayraklarını bulur.
2. **UI keşfi, fuzzing ve stres:** Uygulamanın ekranlarını otomatik gezer, giriş alanlarına sınır/tip/enjeksiyon girdileri basar, butonlara agresif ardışık dokunur, ekranı döndürür, uygulamayı arka plana atıp geri getirir.
3. **Telemetri ve çökme yakalama:** Çökmeleri, ANR/donmaları, native çökmeleri, bellek büyümesini ve hassas veri sızıntılarını yakalar; her bulguyu ekran görüntüsü, log kesiti ve tekrar üretme adımlarıyla kanıtlar.
4. **Ağ testleri:** Trafiği yakalar, API haritası çıkarır, sunucu yanıtlarını bozarak istemcinin dayanıklılığını ölçer; izinli kapsamda iki kullanıcı arasında yetkilendirme (IDOR) testi yapar.

**Projenin farkı:** Statik analiz (MobSF vb.) ve rastgele UI testi (Monkey, Fastbot) için olgun araçlar zaten var. AegisLocal'ın değeri bunları **tek bir olay zaman çizelgesinde birleştirmesidir**: "Kaydet butonuna 50 ms aralıkla 20 kez basıldı → proxy aynı `POST /notes` isteğini 3 kez gördü → sunucu 3 kayıt oluşturdu" gibi **katmanlar arası** bulgular yalnızca bu birleşimle görülebilir.

### 1.1 Temel Tasarım İlkeleri

| # | İlke | Somut karşılığı |
|---|---|---|
| 1 | **Sıfır bulut** | Hiçbir ikili, trafik, ekran görüntüsü veya log dış sunucuya gitmez. LLM yalnızca `localhost` Ollama'ya bağlanır ve bu kod seviyesinde zorlanır. |
| 2 | **Sürücü soyutlaması** | Motor işletim sistemini bilmez; `BaseDriver` + `Capability` bayraklarıyla konuşur. |
| 3 | **Önce deterministik** | AI olmadan tam işlev. LLM yalnızca öneri üretir, kararı ve şiddeti asla belirlemez. |
| 4 | **Kanıt yoksa bulgu yok** | Her bulgu en az bir kanıt (ekran, log, akış, stack trace) ve tekrar üretme bilgisi taşır. |
| 5 | **Tekrarlanabilirlik** | Tohum + olay günlüğü + replay komutu. "Bende oluyordu" kabul edilmez. |
| 6 | **Güvenli izolasyon** | Hedef uygulama emülatör/sandbox/VM içinde çalışır; cihaz ayarları guard ile geri alınır. |
| 7 | **Kapsam disiplini** | Aktif ağ saldırıları yalnızca açık izin listesi ve yetki beyanıyla çalışır. |

---

## 2. Kapsam, Hedefler ve Hedef Olmayanlar

### 2.1 Hedefler (v2.0 sonunda)

- Android APK (tek veya split) için uçtan uca: statik → kurulum → keşif → fuzzing → stres → ağ → rapor.
- Windows masaüstü `.exe` (taşınabilir, kurulum gerektirmeyen) için UI fuzzing + bellek/handle sızıntısı + çökme yakalama.
- iOS için `.ipa` statik analiz; macOS üzerinde simülatör `.app` build'i için temel dinamik test.
- Her bulguda: kanıt, şiddet, güven seviyesi, tekrar üretme komutu.
- CI içinde başsız (headless) çalışma, çıkış kodlarıyla başarısız/başarılı karar.

### 2.2 Hedef Olmayanlar (bilinçli olarak kapsam dışı)

| Kapsam dışı | Sebep / alternatif |
|---|---|
| Sertifika sabitleme (pinning) atlatma, root tespiti atlatma, obfuscation çözme | Bu araç **kendi uygulamanı** test etmek içindir; debug build'de pinning kapatılır. Üçüncü taraf uygulama "kırma" hedef değildir. |
| Gerçek (fiziksel) cihaz çiftliği yönetimi | Emülatör birinci sınıf. Fiziksel cihaz "çalışabilir ama garanti yok" seviyesindedir. |
| Kurulum sihirbazlı Windows yükleyicileri (`setup.exe`, MSI) otomatik kurulumu | v2'de yalnızca taşınabilir exe veya önceden kurulmuş uygulama yolu desteklenir. |
| Oyun motorlarının (Unity/Unreal) iç nesne ağacı | Erişilebilirlik ağacı yoksa koordinat/ızgara moduna düşülür; derin oyun testi hedef değildir. |
| Bulut tabanlı kod kapsama/analitik | İlke 1 gereği. |
| Sunucu tarafı tam DAST taraması (OWASP ZAP benzeri) | Ağ modülü **uygulamanın kendi trafiğine** odaklıdır; genel web tarayıcı değildir. |
| Kod kapsama (JaCoCo) entegrasyonu | Gelecek fikir; v2'de ekran/Activity kapsaması ölçülür. |

### 2.3 Hedef Kullanıcı ve Varsayımlar

- **Birincil kullanıcı:** Kendi mobil/masaüstü uygulamasını geliştiren tek geliştirici veya küçük ekip.
- **Varsayım A:** Kullanıcı hedef uygulamanın **debug build'ine** erişebilir. Ağ yakalama ve depolama incelemesi bu varsayıma dayanır; release build ile de çalışır ama bazı özellikler kapanır (araç bunu `preflight` raporunda açıkça söyler).
- **Varsayım B:** Test için en az iki test hesabı oluşturulabilir (IDOR testi için).
- **Varsayım C:** Makinede donanım hızlandırmalı emülatör çalıştırılabilir (Linux KVM, Windows WHPX/Hyper-V, macOS Hypervisor.framework).

---

## 3. v1.0 Taslağından Yapılan Değişiklikler

| # | v1.0 taslağı | v2.0 kararı | Gerekçe |
|---|---|---|---|
| 1 | IDOR testi FastAPI mock sunucuda yapılır | IDOR **gerçek (yerel/staging) backend'e** karşı, kapsam dosyası + yetki beyanıyla yapılır | Mock'un döndüğü 200/403 gerçek sunucu hakkında hiçbir şey söylemez. |
| 2 | Kaos testleri FastAPI mock üzerinden | Kaos (gecikme, hata kodu, bozuk JSON) **mitmproxy eklentisi içinde, akış sırasında** uygulanır. FastAPI yalnızca opsiyonel "durumlu mock" için kalır | Daha az hareketli parça; gerçek yanıt şemasını bozmak sahte şema üretmekten daha gerçekçidir. |
| 3 | `settings put global http_proxy` ile HTTPS yakalama | Üç yakalama yolu (sistem proxy, WireGuard, yok) + üç güven stratejisi (debug-overrides, root'lu ≤13 emülatör sistem CA, Android 14+ APEX yöntemi) | Android 7+ kullanıcı sertifikalarına varsayılan olarak güvenmez; Android 14+ sistem CA'larını güncellenebilir Conscrypt APEX modülüne taşıdı. |
| 4 | Payload basmak = test | Her test bir **oracle** ile eşleşir; bulguyu oracle üretir | Başarı ölçütü olmadan SQLi/XSS dizisi basmak çoğunlukla yalnızca çökme yakalar. |
| 5 | `crash_logs` telemetri içinde | Ayrı `DeviceEvent` akışı (`drain_events`) | Çökme olaydır, periyodik ölçüm değildir. |
| 6 | `get_ui_tree()` öğe listesi | `get_screen()` → `ScreenState` (hash, ön plan uygulaması, ağaç var mı, güvenli pencere) | Motorun keşif ve kurtarma için bu bağlama ihtiyacı var. |
| 7 | Tekrarlanabilirlik tanımsız | Ana tohum + alt tohumlar + `events.jsonl` + `aegis replay` + minimizasyon | Rapordaki "yeniden üretme adımları" buna dayanır. |
| 8 | Tekilleştirme yok | Parmak izi tabanlı tekilleştirme | Aynı çökme 50 kez rapor edilmez. |
| 9 | Durum sıfırlama yok | `ResetLevel` (restart / clear_data / reinstall / snapshot) + giriş akışları (setup flows) | Login arkasındaki ekranlar ve kirlenmiş durum için zorunlu. |
| 10 | Arka plan/ön plan aksiyonu arayüzde yok | `BACKGROUND`/`FOREGROUND` aksiyonları + `Capability` | 4.3'te istenen davranış arayüzde karşılıksızdı. |
| 11 | UI ağacı boş uygulamalar düşünülmemiş | `tree_available=False` → koordinat ızgarası modu | Flutter (bazı durumlar), oyun, canvas arayüzler. |
| 12 | Windows'ta "izole çalışma dizini" | Windows Sandbox / Hyper-V VM **içinde çalışan sürücü ajanı** + RPC | Ayrı dizin izolasyon sağlamaz; UIA otomasyonu aynı oturumda çalışmak zorunda. |
| 13 | iOS fazı tutarsız (klasörde Faz 3, planda Faz 4) | iOS = son faz; statik her yerde, dinamik yalnızca macOS + simülatör | Tutarlılık. |
| 14 | Sabit port 8080 / 9000 | Varsayılan 8080 ama boşsa; doluysa otomatik boş port | Paralel koşu ve çakışma. |
| 15 | `fuzz_strings.txt` düz liste | `fuzz_payloads.yaml`: kimlik, kategori, UI'dan girilebilir mi, beklenen oracle | Replay için payload kimliği; null byte gibi UI'dan girilemeyen girdiler ayrışır. |
| 16 | Klasör yapısı düz `core/` | `src/aegis/` altında katmanlı paketler + içe aktarma kuralları | Büyüdükçe bağımlılık karmaşasını önler. |
| 17 | Canary yok | Benzersiz canary değerleri ile log/disk/ağ sızıntısı tespiti | Gizlilik bulgularının en güvenilir oracle'ı. |
| 18 | Yetkisiz kullanım riski ele alınmamış | `scope.yaml`, yetki beyanı, ScopeGuard | Aktif ağ testleri başkasının sistemine zarar verebilir. |

---

## 4. Mimari Genel Bakış

### 4.1 Katmanlar

```text
┌───────────────────────────────────────────────────────────────────────────┐
│ CLI (Typer)  — composition root: yapılandırmayı okur, bileşenleri bağlar   │
├───────────────────────────────────────────────────────────────────────────┤
│ ENGINE                                                                    │
│  Orchestrator (durum makinesi) ─ Budget ─ Recovery ─ ScreenGraph          │
│  Strategies (keşif) ─ Fuzzer ─ Stress ─ Replay ─ Minimizer                │
├──────────────────────┬──────────────────────┬─────────────────────────────┤
│ ORACLES              │ EVIDENCE             │ REPORTING                   │
│ çökme, ANR, bellek,  │ içerik adresli depo, │ JSON, HTML, SARIF, JUnit    │
│ canary, ağ, authz    │ halka tampon ekranlar│                             │
├──────────────────────┴──────────────────────┴─────────────────────────────┤
│ DRIVERS (BaseDriver)          │ NETWORK                │ STATIC           │
│  android / windows / ios /    │ ProxyManager (ayrı     │ APK / PE / IPA   │
│  fake  (+ rpc istemci/sunucu) │ süreç), Chaos, Mock,   │ analizörleri,    │
│                               │ Authz, ScopeGuard      │ sır tarayıcı     │
├───────────────────────────────┴────────────────────────┴──────────────────┤
│ CORE: models · findings · events · config · scope · errors · seeds ·      │
│       clock · rundir · redaction · fingerprint · registry                 │
└───────────────────────────────────────────────────────────────────────────┘
        LLM (opsiyonel, yalnızca localhost Ollama) — engine ve reporting'e
        "danışman" olarak bağlanır, devre dışıyken hiçbir kod yolu ona bağlı değildir.
```

### 4.2 Çalışma Zamanı Süreç Modeli

```text
 Host makine
 ├─ aegis (ana süreç, tek thread'li ana döngü)
 │   ├─ Orchestrator  ──(Python çağrısı veya RPC)──►  Driver
 │   │                                                 ├─ [Android] adb + uiautomator2 sunucusu (cihazda)
 │   │                                                 │    └─ logcat okuyucu thread'leri → iç kuyruk
 │   │                                                 ├─ [Windows] RPC → Sandbox/VM içindeki aegis-agent
 │   │                                                 └─ [iOS] WebDriverAgent (simülatör, macOS)
 │   ├─ EventBus → Oracles (aynı thread, deterministik sıra)
 │   ├─ EvidenceStore (disk)
 │   └─ ProxyManager ──multiprocessing──► mitmproxy süreci (asyncio)
 │                                         ├─ RecorderAddon → flows.jsonl + flows.mitm
 │                                         ├─ ChaosAddon ← kural kuyruğu
 │                                         └─ ReplayResponderAddon (offline mock)
 └─ (opsiyonel) Ollama  http://127.0.0.1:11434
```

**Neden mitmproxy ayrı süreçte?** mitmproxy kendi asyncio döngüsünü yönetir; ana döngüyle aynı süreçte çalışması zamanlama hatalarına ve bir taraftaki çökmenin diğerini öldürmesine yol açar. Süreçler arası iletişim iki `multiprocessing.Queue` ile yapılır: akış özetleri dışarı, kaos kuralları içeri.

**Neden ana döngü tek thread?** Determinizm. Oracle'lar olayları her zaman aynı sırayla görür. Arka plan thread'leri yalnızca kuyruğa yazar; ana döngü her "tick"te kuyrukları boşaltır ve olayları `seq` numarasıyla sıralar.

### 4.3 Bir "Tick"in Anatomisi

```text
1. drain: driver.drain_events() + proxy kuyruğu  → RunEvent'ler (device_event, network_flow)
2. observe: driver.get_screen()                    → screen_observed (+ ham ağaç kanıta)
3. check: hedef uygulamada mıyız? ağaç var mı? sistem diyaloğu var mı?  → gerekirse recovery
4. decide: aktif faz (explore/fuzz/stress) bir Action üretir             → action_planned
5. act: driver.perform(action)                                           → action_performed
6. settle: yapılandırılan bekleme (UI'ın oturması için, varsayılan 300 ms; adaptif)
7. sample: her N tick'te driver.collect_telemetry()                      → telemetry
8. judge: tüm yeni olaylar oracle'lara dağıtılır                         → FindingCandidate
9. record: aday bulgular tekilleştirilir, kanıt istekleri karşılanır     → finding
10. budget: süre/aksiyon/bulgu bütçesi kontrolü                          → faz geçişi?
```

### 4.4 Dizin Yapısı

```text
aegis-local/
├── pyproject.toml                  # uv/hatch; bağımlılık grupları: android, windows, ios, network, llm, dev
├── README.md
├── LICENSE
├── .importlinter                   # katman kuralları
├── docs/
│   ├── tdd/                        # bu dokümanlar
│   └── adr/                        # 0001-... mimari karar kayıtları
├── config/
│   ├── default_profile.yaml
│   ├── profiles/
│   │   ├── quick.yaml              # 2 dk duman testi
│   │   ├── standard.yaml
│   │   └── aggressive.yaml
│   ├── severity_rules.yaml
│   └── scope.example.yaml
├── payloads/
│   ├── fuzz_payloads.yaml
│   ├── chaos_rules.yaml
│   ├── secret_patterns.yaml
│   └── prompt_injection.yaml
├── src/aegis/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli/
│   │   ├── app.py                  # Typer kökü
│   │   └── commands/{run,static,replay,minimize,report,doctor,devices,payloads,net,authz}.py
│   ├── core/
│   │   ├── models.py  findings.py  events.py  errors.py
│   │   ├── config.py  scope.py  seeds.py  clock.py
│   │   ├── rundir.py  redaction.py  fingerprint.py  registry.py  hints.py
│   ├── engine/
│   │   ├── orchestrator.py  state_machine.py  budget.py  recovery.py
│   │   ├── screen_abstraction.py  screen_graph.py
│   │   ├── strategies/{base,random_walk,unvisited_first,weighted_novelty,coordinate_grid,llm_assisted}.py
│   │   ├── fuzzer.py  payloads.py  canary.py  field_inference.py
│   │   ├── stress.py  setup_flows.py  replay.py  minimizer.py
│   ├── oracles/
│   │   ├── base.py  registry.py
│   │   ├── crash.py  anr.py  process_death.py  memory_trend.py  cpu_hang.py
│   │   ├── ui_stuck.py  error_dialog.py  input_length.py
│   │   ├── canary_leak.py  storage_plaintext.py
│   │   └── network/{cleartext,duplicate_request,server_error,reflection,chaos_resilience,tls_failure}.py
│   ├── drivers/
│   │   ├── base.py
│   │   ├── fake/{driver.py, app_model.py}
│   │   ├── android/{driver,adb,emulator,ui,input,logcat,telemetry,device_state,system_dialogs,components,storage,cert}.py
│   │   ├── windows/{driver,uia,process,wer,sandbox,agent_main}.py
│   │   ├── ios/{driver,wda,simctl}.py
│   │   └── rpc/{protocol,client,server}.py
│   ├── static/
│   │   ├── base.py  secrets.py
│   │   ├── android_apk.py  android_rules/
│   │   ├── windows_pe.py
│   │   └── ios_ipa.py
│   ├── network/
│   │   ├── proxy_manager.py  addon_recorder.py  addon_chaos.py  addon_replay.py
│   │   ├── flow_model.py  endpoint_map.py  schema_infer.py  scope_guard.py
│   │   ├── mock_server.py                      # opsiyonel FastAPI durumlu mock
│   │   └── authz/{sessions,planner,executor,comparator}.py
│   ├── evidence/{store,screenshots,log_window}.py
│   ├── reporting/{builder,json_report,html_report,sarif,junit}.py + templates/report.html.j2
│   └── llm/{advisor,ollama_client,cache,schemas}.py + prompts/
├── tests/
│   ├── unit/  contract/  integration/  e2e/
│   └── fixtures/                   # örnek logcat çıktıları, UI XML'leri, PE dosyaları
└── test-targets/
    ├── android/AegisTarget/        # bilerek hatalı Kotlin uygulaması
    ├── backend/                    # bilerek IDOR'lu küçük FastAPI backend
    └── windows/AegisTargetWin/     # bilerek hatalı WinForms/WPF uygulaması
```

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

## 6. Orkestratör ve Çalışma Döngüsü

### 6.1 Durum Makinesi

```text
INIT ─► PREFLIGHT ─► STATIC ─► SETUP ─► LAUNCH ─► SETUP_FLOWS ─► ┌─────────────┐
  │         │ blocker                                          │ EXPLORE      │◄─┐
  │         ▼                                                  │ FUZZ         │  │ faz planı
  │      ABORTED                                               │ STRESS       │──┘
  │                                                            │ NET_CHAOS    │
  │                                                            └──────┬──────┘
  │                                   RECOVER ◄── herhangi bir fazdan ─┘ (hata/çıkış/çökme)
  │                                      │ başarısız x N
  ▼                                      ▼
TEARDOWN ◄──────────── bütçe bitti / Ctrl+C / kurtarılamaz hata
  │
  ▼
REPORT ─► DONE
```

| Durum | Yaptığı | Çıkış koşulu |
|---|---|---|
| `INIT` | Yapılandırmayı birleştirir (varsayılan < profil < ortam değişkeni < CLI), koşu dizinini oluşturur, `run_started` yazar | Her zaman `PREFLIGHT` |
| `PREFLIGHT` | Sürücü, proxy, statik analizör ön kontrolleri | Blocker varsa `ABORTED` (çıkış kodu 4) |
| `STATIC` | Statik analiz; sonuçlar hem bulgu hem **dinamik ipucu** üretir (exported bileşenler, deep link şemaları, ağ yapılandırması) | `--skip-static` ile atlanabilir |
| `SETUP` | Kurulum, cihaz hazırlığı (animasyon kapatma vb.), ağ modu | Hata → `TEARDOWN` |
| `LAUNCH` | Uygulamayı başlatır, ilk ekranı bekler (`launch_timeout_s`) | Uygulama açılmazsa bulgu (başlangıç çökmesi) + `TEARDOWN` |
| `SETUP_FLOWS` | Yapılandırmadaki ön koşul akışlarını (giriş yap vb.) çalıştırır | Akış başarısızsa uyarı, keşif login ekranında başlar |
| `COMPONENTS` | (Yalnızca `COMPONENT_LAUNCH`/`DEEP_LINK` yeteneği olan sürücülerde, ör. Android) statikten gelen exported bileşenleri ve deep link'leri bozuk girdilerle doğrudan çağırır | Bütçe (varsayılan %10) bitince |
| `EXPLORE/FUZZ/STRESS/NET_CHAOS` | **Faz planına** göre sırayla veya iç içe | Faz bütçesi bitince sonraki faz |
| `RECOVER` | Bkz. Bölüm 11 | Başarılı → önceki faza dön; art arda `max_recoveries` başarısız → `TEARDOWN` |
| `TEARDOWN` | `driver.teardown()`, proxy kapatma, guard geri yükleme | **Her koşulda** çalışır (`try/finally` + sinyal işleyici) |
| `REPORT` | `events.jsonl` → `findings.json` → `report.json/html/sarif/junit` | Rapor hatası çıkış kodu 2 |

### 6.2 Faz Planı ve Bütçe

Mod (`--mode quick|standard|aggressive`) bir faz planı seçer. Toplam süre (`--duration`) fazlara oranla dağıtılır:

| Mod | Keşif | Fuzz | Stres | Ağ kaosu | Notlar |
|---|---|---|---|---|---|
| `quick` | %70 | %30 | — | — | 2–5 dk duman testi, CI'da her commit |
| `standard` | %40 | %35 | %15 | %10 (proxy açıksa) | Gecelik koşu |
| `aggressive` | %25 | %35 | %25 | %15 | Rapid tap sayısı ve rotasyon sıklığı artar |

`Budget` nesnesi şunları izler: toplam süre, faz süresi, aksiyon sayısı, ekran başına aksiyon üst sınırı (tek ekranda takılmayı önler), bulgu üst sınırı (`max_findings`, varsayılan 200 — kaçak durumlar için), ardışık kurtarma sayısı. **Fazlar iç içe geçebilir:** keşif sırasında yeni bir giriş alanı görülürse fuzz bütçesinden küçük bir dilim hemen harcanır (yapılandırılabilir `inline_fuzz: true`); bu, fuzzing'in yalnızca keşfin ulaştığı ekranlarla sınırlı kalmasını engeller.

### 6.3 Kesinti ve Sinyaller

- `Ctrl+C` (SIGINT) ilk basışta: mevcut aksiyon tamamlanır, `TEARDOWN → REPORT` çalışır. İkinci basışta: rapor atlanır, yalnızca teardown. Üçüncü: zorla çıkış (guard dosyası `doctor --restore` için kalır).
- Ana süreç beklenmedik şekilde ölürse bir sonraki `aegis run` başlangıcında yarım kalmış koşu dizinleri taranır ve uyarı verilir: "Önceki koşu temizlenmeden kapandı: `aegis doctor --restore reports/...`".

---

## 7. Ekran Soyutlama ve Keşif

### 7.1 Ekran Kimliği (`screen_hash`)

Keşfin kalitesi tamamen "iki ekran aynı mı?" sorusunun doğru cevaplanmasına bağlıdır. Çok ince hash → her kaydırma yeni ekran sayılır, keşif patlar. Çok kaba hash → farklı ekranlar birleşir, keşif erken biter. Bu yüzden **soyutlama seviyeleri** tanımlanır:

| Seviye | Hash'e giren | Hash'e GİRMEYEN | Kullanım |
|---|---|---|---|
| L0 | Ön plan uygulaması + pencere/Activity adı | Her şey | Çok kaba; yalnızca kapsama ölçümü |
| L1 (varsayılan) | L0 + etkileşimli öğelerin (`clickable/editable/scrollable/checkable`) `class_name` + `resource_id` kümesi (sıralı, tekrar sayısı tavanlı: liste öğeleri 3'te kesilir) | Metinler, sınırlar, liste uzunluğu | Genel keşif |
| L2 | L1 + statik metinler (buton etiketleri, başlıklar); kullanıcı girdisi ve sayılar maskelenir | Sınırlar, dinamik içerik | Aynı Activity'de çok farklı ekranlar (tek Activity + Fragment/Compose uygulamaları) |
| L3 | L2 + `checked/enabled` durumları | Sınırlar | Form doğrulama durumları |

**Uyarlamalı inceltme:** Bir L1 hash'i altında farklı L2 hash'leri sayısı belirli eşiği geçerse (ör. tek Activity'li Compose uygulaması), o pencere için otomatik L2'ye geçilir. Bu karar `screen_observed` olayına yazılır ki replay aynı kararı versin.

**Normalizasyon kuralları (L2+ için metin maskeleme):** rakam dizileri → `#`, e-posta → `<email>`, tarih/saat → `<dt>`, 24+ karakterlik hex/base64 → `<tok>`, canary değerleri → `<canary>`.

### 7.2 Ekran Grafiği (`ScreenGraph`)

- Düğüm: `screen_hash`; kenar: `(aksiyon_imzası) → hedef screen_hash`, gözlem sayısı ile.
- Aksiyon imzası: `ActionType + Locator'ın kararlı kısmı` (resource_id veya class+text; bounds değil).
- Grafik `screen_graph.json` olarak kaydedilir; raporda keşif haritası olarak gösterilir.
- "Geri dönüş yolu": herhangi bir ekrana dönmek için kök ekrandan en kısa aksiyon dizisi (BFS). Kurtarmadan sonra fuzz edilecek ekrana dönmek için kullanılır.

### 7.3 Keşif Stratejileri

| Strateji | Davranış | Ne zaman |
|---|---|---|
| `random_walk` | Etkileşimli öğelerden eşit olasılıklı seçim; %5 BACK | Taban çizgisi, karşılaştırma |
| `unvisited_first` (varsayılan) | Bu ekranda hiç denenmemiş aksiyonlar önce; hepsi denendiyse en az denenen; hepsi doymuşsa bilinen yoldan **ziyaret sayısı en az olan ekrana** git | Genel amaç |
| `weighted_novelty` | Aksiyonlara ağırlık: yeni ekrana götürme geçmişi (+), metni "Sil/Çıkış/Logout" olanlar (–, ama sıfır değil), dış uygulamaya götürenler (– –) | Derin uygulamalar |
| `coordinate_grid` | Ağaç yoksa ekranı N×M ızgaraya böler, hücre merkezlerine dokunur; ekran görüntüsü farkı (algısal hash) ile ekran kimliği | Canvas/oyun |
| `llm_assisted` | `unvisited_first` + çok adımlı formlar için LLM'den alan değerleri ister | `enable_llm: true` |

**Tehlikeli aksiyon listesi:** Metni/resource-id'si yapılandırmadaki `dangerous_patterns` ile eşleşen öğeler (`logout|sign out|çıkış|delete account|hesabı sil|factory reset`) varsayılan olarak **düşük olasılıkla** tıklanır ve tıklandığında ardından `setup_flows` yeniden çalıştırılır. `avoid_patterns` ile tamamen yasaklanabilir.

**Uygulama dışına çıkma:** Ön plan uygulaması hedef değilse (`is_target_app=False`) `LEFT_TARGET_APP` olayı üretilir; önce BACK, olmazsa `FOREGROUND` (Android: `am start` launcher). İzin verilmiş dış paketler (ör. sistem izin diyaloğu `com.google.android.permissioncontroller`, belge seçici) `allowed_foreign_apps` listesindedir ve orada sınırlı aksiyon yapılır (izin ver/reddet seçimi rastgele ama tohumlu).

---

## 8. Fuzzing Motoru, Payload Kütüphanesi ve Canary Sistemi

### 8.1 Alan Tipi Çıkarımı (`field_inference.py`)

Her düzenlenebilir alan için olası anlamı çıkarılır; payload seçimi buna göre ağırlıklanır:

| Sinyal | Örnek | Çıkarım |
|---|---|---|
| `password=True` | Android `password` özelliği | `password` |
| Android `inputType` (attributes içinde) | `textEmailAddress`, `number`, `phone` | `email`, `number`, `phone` |
| hint/resource_id/content_desc anahtar kelimeleri (TR+EN) | `email`, `e-posta`, `tel`, `search`, `ara`, `url`, `amount`, `tutar` | ilgili tip |
| Çevredeki etiket metni | Alanın hemen üstündeki TextView | ilgili tip |
| Hiçbiri | — | `free_text` |

### 8.2 Payload Kütüphanesi (`payloads/fuzz_payloads.yaml`)

```yaml
version: 1
payloads:
  - id: len.256
    category: boundary
    generator: repeat            # sabit değer yerine üreteç: repeat, unicode_mix, canary, template
    params: {char: "A", count: 256}
    ui_injectable: true
    targets: [free_text, email, password, search]
    expect_oracles: [crash, anr, input_length]
  - id: len.10000
    category: boundary
    generator: repeat
    params: {char: "A", count: 10000}
    ui_injectable: true
    targets: ["*"]
  - id: unicode.rtl_override
    category: encoding
    value: "‮evil.txt"
    ui_injectable: true
  - id: unicode.emoji_zwj
    category: encoding
    value: "👩‍👩‍👧‍👦👩‍👩‍👧‍👦👩‍👩‍👧‍👦"
  - id: unicode.combining_flood
    category: encoding
    generator: template
    params: {template: "a{combining*500}"}
  - id: type.number_symbols
    category: type_mismatch
    value: "-0.0e-999999"
    targets: [number, phone]
  - id: ctrl.null_byte
    category: encoding
    value: "abc\u0000def"
    ui_injectable: false          # IME ile girilemez → yalnızca ağ mutasyonu ve intent extra'larında
  - id: fmt.printf
    category: format_string
    value: "%s%s%s%n%x%x"
  - id: sqli.quote
    category: injection
    value: "' OR '1'='1' --"
    expect_oracles: [crash, server_error, reflection]
  - id: xss.basic
    category: injection
    value: "<img src=x onerror=alert(1)>"
    expect_oracles: [reflection, webview_dialog]
  - id: path.traversal
    category: injection
    value: "../../../../../../etc/hosts"
  - id: canary.free
    category: canary
    generator: canary
    params: {kind: free_text}
  - id: canary.password
    category: canary
    generator: canary
    params: {kind: password}
    targets: [password]
```

Kurallar:
- `ui_injectable: false` payload'lar UI fuzz'da asla seçilmez; ağ kaosu ve Android intent fuzz'da kullanılır.
- Her `INPUT_TEXT` aksiyonu `payload_id` taşır; replay payload'u yeniden üretmek için kimliği ve tohumu kullanır (üreteçli payload'lar deterministiktir).
- Sınır aşımı girdilerinden sonra alan geri okunur (`text_after`); girilen uzunluk ile okunan uzunluk farkı `input_length` oracle'ına gider (ör. `maxLength` yok → INFO; 10.000 karakter kabul edilip kaydedildi → sunucu tarafı limit testi için ipucu).
- Prompt injection şablonları (`payloads/prompt_injection.yaml`) yalnızca alan bağlamı "sohbet/asistan" gibi görünüyorsa (hint/etiket: `ask`, `sor`, `chat`, `message the assistant`) seçilir; oracle'ı yanıt metninde canary/sistem talimatı sızıntısı aramaktır.

### 8.3 Form Gönderimi

Fuzzing yalnızca alanı doldurmak değildir; **gönderim** de gerekir. Her ekran için "gönderim adayı" butonlar sezgisel olarak bulunur (metin: `save|kaydet|submit|gönder|login|giriş|ok|tamam|next|ileri`, veya ekrandaki tek birincil buton). Fuzz döngüsü:

```text
for alan in düzenlenebilir_alanlar(ekran):
    for payload in seç(alan.tipi, bütçe, rng):
        CLEAR_TEXT(alan) → INPUT_TEXT(alan, payload) → [diğer alanlara geçerli değer] → TAP(gönder)
        → settle → gözlem → (gerekirse) geri dönüş yolu ile ekrana dön
```

"Diğer alanlara geçerli değer" (ör. e-postaya `test+<canary>@example.com`) verilmezse form istemci doğrulamasında takılır ve payload sunucuya hiç ulaşmaz. Geçerli değer sözlüğü yapılandırmada (`valid_values`) ve LLM açıksa LLM'den gelir.

### 8.4 Canary Sistemi (`canary.py`)

Canary, fuzzer'ın ürettiği, **dünyada başka hiçbir yerde olmayan** işaretli değerdir: `AGC-<run6>-<seq4>-<crc2>` (ör. `AGC-7f3a91-0042-x9`). Parola alanları için harf-rakam-sembol karışık sürümü üretilir.

`CanaryRegistry` her canary'yi şu bilgilerle tutar: hangi alana, hangi aksiyonla, hangi tipte (parola/e-posta/serbest) girildiği.

Canary'nin **görülmemesi gereken** yerler ve oracle'ları:

| Kanal | Nasıl aranır | Bulgu |
|---|---|---|
| Sistem logları (Android logcat / Windows Event Log / OutputDebugString) | Log okuyucu her satırı registry'deki canary'lerle eşler (Aho-Corasick) | Parola canary'si → `PRIV-LOG-001` (HIGH); diğer → MEDIUM |
| Uygulama depolaması (Android `run-as` ile `shared_prefs/*.xml`, `databases/*.db`, `files/`; Windows `%APPDATA%`) | Koşu sonunda ve her N dakikada bir tarama | Parola düz metin → `PRIV-STORE-001` (HIGH) |
| Ağ trafiği – düz HTTP | Proxy akışında | Parola canary'si cleartext'te → `NET-CLEAR-002` (CRITICAL) |
| Ağ trafiği – kapsam dışı hostlar | Proxy akışında, host üçüncü taraf ise (analitik SDK) | `PRIV-3P-001` (MEDIUM): kullanıcı girdisi üçüncü tarafa gidiyor |
| Başka kullanıcının yanıtı | Authz modülünde B'nin yanıtında A'nın canary'si | `AUTHZ-IDOR-001` (CRITICAL, CONFIRMED) |
| Pano (clipboard) | Android'de sınırlı; opsiyonel | INFO |

---

## 9. Stres (Chaos Monkey) Modu

| Aksiyon | Parametreler (varsayılan / aggressive) | Hedeflenen hata sınıfı | Gerekli yetenek |
|---|---|---|---|
| `RAPID_TAP` | 20×50 ms / 40×30 ms | Çift gönderim, yarış durumu, null fragment | `RAPID_TAP` (yoksa motor TAP döngüsüne düşer, ama zamanlama garantisi yoktur ve bu rapora yazılır) |
| `ROTATE` | işlem sırasında (TAP'ten 100–500 ms sonra) | Activity yeniden oluşturma, kayıp durum, IllegalStateException | `ROTATE` |
| `BACKGROUND` → bekle → `FOREGROUND` | 1 s / 0.2–5 s rastgele | Yaşam döngüsü, kayıtlı durum geri yükleme | `BACKGROUND_FOREGROUND` |
| Ağ kesintisi (proxy üzerinden bağlantı reddi) | istek sırasında | Hata işleme eksikliği | `NETWORK_PROXY` |
| Hızlı BACK | 5×100 ms | Yarım işlem sonrası çökme | `BACK` |
| Arka arkaya ekran geçişi + geri | — | Bellek sızıntısı (Activity/Fragment sızıntısı) | — |
| Bellek baskısı (Android `am send-trim-memory <pkg> RUNNING_CRITICAL`) | opsiyonel | Düşük bellek işleme | Android'e özel `KEY_EVENT` dışı komut; sürücü `params` ile destekler |

**Hedef seçimi:** Stres yalnızca rastgele butonlara değil, **önce gönderim adaylarına** (kaydet/gönder/öde) uygulanır; çünkü çift gönderim hatası orada anlamlıdır. Proxy açıksa `duplicate_request` oracle'ı rapid tap penceresi içinde aynı yöntem+yol+gövde hash'ine sahip **idempotent olmayan** (POST/PUT/PATCH/DELETE) istekleri sayar.

---

## 10. Oracle Kataloğu

| Rule ID | Oracle | Tetikleyici | Varsayılan şiddet | Güven |
|---|---|---|---|---|
| `STAB-CRASH-001` | crash | `CRASH_MANAGED` olayı hedef PID/pakette | HIGH | CONFIRMED |
| `STAB-CRASH-002` | crash | `CRASH_NATIVE` | HIGH | CONFIRMED |
| `STAB-CRASH-003` | crash | Başlangıçta (LAUNCH) çökme | CRITICAL | CONFIRMED |
| `STAB-ANR-001` | anr | `ANR` olayı veya "yanıt vermiyor" diyaloğu | MEDIUM | CONFIRMED |
| `STAB-DEATH-001` | process_death | PID değişti/kayboldu, çökme olayı yok, sebep `EXIT_INFO`'dan | MEDIUM | LIKELY |
| `STAB-OOM-001` | process_death | Çıkış sebebi düşük bellek / OOM | MEDIUM | CONFIRMED |
| `STAB-SAVE-001` | save_file (Android) | Arka planda süreci öldürülen uygulamanın kayıt dosyası boş, bozuk ya da kayıp; yeniden açılınca da onarılmıyor (ADR 0060) | MEDIUM | LIKELY; dosya kayıpsa POSSIBLE |
| `STAB-STATE-001` | form_state (Android) | Arka planda süreci öldürülen uygulama son görevlerden aynı forma döndü ya da sistem teması / yazı boyutu değişip geri geldi; yazılan metin iki denemede de yoktu (ADR 0092, 0093) | LOW | LIKELY |
| `PERF-MEM-001` | memory_trend | Kayan pencerede doğrusal regresyon eğimi > eşik ve R² > 0.8, ≥ 12 örnek | MEDIUM | POSSIBLE |
| `PERF-MEM-002` | memory_trend (Android) | Aynı ekrana dönüldüğü halde `Activities` nesne sayısı artmaya devam ediyor; bellek dökümü ekranı uygulamanın tuttuğunu gösteriyor (ADR 0061) | MEDIUM | CONFIRMED; döküm yoksa POSSIBLE |
| `PERF-CPU-001` | cpu_hang | CPU > %90 ve UI ağacı 3 ardışık örnekte değişmiyor | MEDIUM | LIKELY |
| `PERF-START-001` | slow_start (Android) | Soğuk açılışların ortancası ≥ 5 sn; yalnız iki ölçüm varsa ikisi de (ADR 0096) | LOW | POSSIBLE |
| `PERF-HANDLE-001` | memory_trend (Windows) | Handle/GDI sayısı sürekli artış | MEDIUM | POSSIBLE |
| `UX-STUCK-001` | ui_stuck | N aksiyon boyunca ekran hash'i değişmiyor ve hiçbir aksiyon etki etmiyor | LOW | POSSIBLE |
| `UX-BLANK-001` | blank_screen | Daha önce içerik göstermiş ağaçsız ekran (oyun) ≥ 10 sn ve ≥ 5 aksiyon boyunca tek renk (ADR 0057) | LOW | POSSIBLE |
| `UX-ADS-001` | offline_ads (Android) | İnternet izni olmayan uygulama ekranda ödüllü reklam ya da reklam izleme sunuyor (ADR 0063) | LOW | LIKELY |
| `UX-A11Y-001` | unnamed_taps (Android) | Dokunulabilir öğenin metni, açıklaması ve içinde yazısı yok; uygulama başına tek bulgu (ADR 0094) | LOW | LIKELY |
| `UX-A11Y-002` | small_taps (Android) | Dokunulabilir öğenin iki kenarı da 48 dp'den küçük; uygulama başına tek bulgu (ADR 0097) | LOW | LIKELY |
| `UX-FREEZE-001` | frozen_picture (Android) | Sürekli çizen oyun yüzeyi ≥ 10 sn ve ≥ 3 ölçüm boyunca hiç yeni kare üretmiyor (ADR 0058) | MEDIUM | POSSIBLE |
| `UX-ERRDLG-001` | error_dialog | Ekranda "beklenmeyen hata / something went wrong / null" metinli diyalog | LOW | LIKELY |
| `INP-LEN-001` | input_length | Alan 10.000 karakteri kesmeden kabul etti | INFO | CONFIRMED |
| `PRIV-LOG-001` | canary_leak | Parola canary'si sistem logunda | HIGH | CONFIRMED |
| `PRIV-LOG-002` | canary_leak | Diğer canary'ler sistem logunda | MEDIUM | CONFIRMED |
| `PRIV-LOG-003` | canary_leak | Canary, hedef uygulamaya ait olmayan bir sistem sürecinin logunda | INFO | CONFIRMED |
| `PRIV-STORE-001` | storage_plaintext | Parola canary'si uygulama depolamasında düz metin | HIGH | CONFIRMED |
| `PRIV-STORE-002` | storage_plaintext | Diğer canary'ler depolamada (bilgi) | INFO | CONFIRMED |
| `PRIV-3P-001` | canary_leak | Kullanıcı girdisi üçüncü taraf hosta gitti | MEDIUM | CONFIRMED |
| `NET-CLEAR-001` | cleartext | Düz HTTP isteği (localhost hariç) | MEDIUM | CONFIRMED |
| `NET-CLEAR-002` | cleartext | Düz HTTP'de kimlik bilgisi/parola canary'si/Authorization başlığı | CRITICAL | CONFIRMED |
| `NET-DUP-001` | duplicate_request | Rapid tap penceresinde aynı idempotent olmayan istek ≥ 2 | MEDIUM | LIKELY |
| `NET-5XX-001` | server_error | Fuzz payload'ı içeren istekten sonra 5xx | MEDIUM | POSSIBLE |
| `NET-5XX-002` | server_error | 5xx gövdesinde SQL/stack trace izi (`SQLSTATE`, `Traceback`, `at java.`) | HIGH | LIKELY |
| `NET-REFL-001` | reflection | Enjeksiyon payload'ı yanıtta kodlanmadan geri döndü | MEDIUM | POSSIBLE |
| `NET-CHAOS-001` | chaos_resilience | Kaos kuralı uygulandıktan sonra `window_s` içinde çökme | HIGH | CONFIRMED |
| `NET-CHAOS-002` | chaos_resilience | Kaos sonrası UI sonsuz yükleniyor (spinner, ui_stuck) | LOW | POSSIBLE |
| `NET-TLS-001` | tls_failure | İstemci proxy CA'sını reddetti (pinning veya güvenmeme) | INFO | CONFIRMED |
| `AUTHZ-IDOR-001` | authz | B kimliğiyle A'nın kaynağı alındı ve A'nın canary'si yanıtta | CRITICAL | CONFIRMED |
| `AUTHZ-IDOR-002` | authz | B kimliğiyle A'nın kaynağına 200 + yanıt A'nınkine ≥ %90 benzer | HIGH | LIKELY |
| `AUTHZ-NOAUTH-001` | authz | Kimlik bilgisi çıkarıldığında da 200 + aynı veri | CRITICAL | LIKELY |
| `CMP-CRASH-001` | crash (Android bileşen fuzz) | Exported bileşen veya deep link ile başlatmada çökme | MEDIUM | CONFIRMED |
| `CMP-PROV-001` | component (Android) | Korumasız exported ContentProvider sorguya veri döndürdü | HIGH | CONFIRMED |
| `DL-REDIR-001` | deep_link (Android) | Deep link parametresi uygulamayı dış hosta yönlendirdi | MEDIUM | POSSIBLE |
| `STATIC-*` | statik | Bkz. Bölüm 13 | kural tablosu | çoğunlukla CONFIRMED/POSSIBLE |

**Zaman korelasyonu:** Çökme bir aksiyona bağlanırken "çökme zamanından önceki son aksiyon" yetmez; uygulama asenkron çöker. Kural: çökmeden önceki `correlation_window_s` (varsayılan 5 s) içindeki tüm aksiyonlar `related_action_ids`'e eklenir; repro zinciri ise koşu başından (veya son reset'ten) çökmeye kadar olan aksiyonlardır. Minimizer (Bölüm 17) bunu kısaltır.

**Cihaz saati senkronu:** Cihaz log zaman damgaları cihaz saatindedir. `setup` sırasında `clock_offset_ms` ölçülür (3 ölçümün medyanı) ve tüm cihaz olayları host saatine çevrilir.

---

## 11. Kurtarma (Recovery) ve Durum Sıfırlama

### 11.1 Kurtarma Merdiveni

Bir sorun algılandığında (uygulama öldü, dışarı çıkıldı, ekran donuk, sürücü zaman aşımı) en ucuz adımdan başlanır:

```text
1. Sistem diyaloğu var mı? → kapat ("Uygulamayı kapat" / "Bekle" / izin diyaloğu)
2. Hedef dışındaysak       → BACK (en fazla 2), sonra FOREGROUND
3. Süreç ölü mü?            → LAUNCH (RESTART)
4. Ekran N aksiyondur donuk → RESTART
5. Restart sonrası hemen çöküyor (çökme döngüsü) → CLEAR_DATA + setup_flows
6. Hâlâ → REINSTALL (veya yetenek varsa SNAPSHOT)
7. Sürücü yanıt vermiyor   → sürücüyü yeniden başlat (Android: uiautomator2 servisini yeniden başlat; cihaz bağlantısını yenile)
8. max_recoveries aşıldı   → TEARDOWN (rapor yine üretilir)
```

Her adım `recovery` olayı olarak kaydedilir. Kurtarma aksiyonları `origin="recovery"` taşır ve replay'de yeniden oynatılmaz, **yeniden tetiklenir** (çünkü aynı koşullar oluşursa aynı kurtarma gerekir).

**Çökme döngüsü koruması:** Aynı parmak izli çökme 3 kez art arda başlangıçta olursa uygulama "kalıcı bozuk durum"dadır; `CLEAR_DATA` sonrası da sürerse koşu sonlandırılır ve bu durum ayrı bulgu olur (`STAB-CRASH-003` + "kalıcı veri bozulması" notu) — bu genellikle uygulamanın bozuk veriyi diske yazdığını gösterir ve kritik bir bulgudur.

### 11.2 Ön Koşul Akışları (Setup Flows)

Login gerektiren uygulamalarda keşif ve fuzz login ekranında takılır. Çözüm, yapılandırmada tanımlı **deklaratif** akışlardır:

```yaml
setup_flows:
  login_user_a:
    when: [after_launch, after_clear_data]
    steps:
      - {action: tap, locator: {resource_id: "com.x:id/email"}}
      - {action: input_text, locator: {resource_id: "com.x:id/email"}, value: "${env:AEGIS_USER_A_EMAIL}"}
      - {action: input_text, locator: {resource_id: "com.x:id/password"}, value: "${env:AEGIS_USER_A_PASSWORD}", secret: true}
      - {action: tap, locator: {text: "Giriş"}}
      - {expect: {window_name_contains: "Home", timeout_s: 15}}
```

- `secret: true` değerler loglara/rapora maskelenerek yazılır.
- `${env:...}` sözdizimi parolaların YAML dosyasına yazılmasını önler.
- Akışlar ayrıca kayıt modunda üretilebilir: `aegis record-flow --name login_user_a` (kullanıcı emülatörde elle yapar, araç aksiyonları kaydeder) — Faz sonrası iyileştirme.

---

## 12. Platform Sürücüleri

### 12.1 Yetenek Matrisi

| Yetenek | Android | Windows | iOS (simülatör) | Fake |
|---|---|---|---|---|
| UI_TREE | ✓ (uiautomator2) | ✓ (UIA) | ✓ (WDA) | ✓ |
| SCREENSHOT | ✓ | ✓ | ✓ | ✓ (boş PNG) |
| TAP / LONG_PRESS / SWIPE / SCROLL | ✓ | ✓ / sağ tık / sürükle / ✓ | ✓ | ✓ |
| INPUT_TEXT | ✓ (FastInputIME / set_text) | ✓ (ValuePattern / type_keys) | ✓ | ✓ |
| BACK | ✓ | ~ (Esc / pencere kapatma; ayarlanabilir) | ~ (gezinme çubuğu) | ✓ |
| ROTATE | ✓ | ✗ | ✓ | ✓ |
| BACKGROUND_FOREGROUND | ✓ | ~ (minimize/restore) | ✓ | ✓ |
| RAPID_TAP (zamanlama garantili) | ✓ (cihaz tarafı) | ✓ (SendInput döngüsü) | ~ | ✓ |
| RESET_RESTART / CLEAR_DATA / REINSTALL | ✓ / ✓ / ✓ | ✓ / ~ (AppData silme) / ✓ (kopyala) | ✓ / ✓ / ✓ | ✓ |
| RESET_SNAPSHOT | ✓ (emülatör) | ✓ (VM checkpoint) / ✗ (Sandbox) | ✗ | ✓ |
| NETWORK_PROXY | ✓ | ✓ (local capture / WinINET) | ✓ (macOS proxy) | ✗ |
| MEMORY / CPU | ✓ | ✓ | ✓ | ✓ |
| CRASH_EVENTS / EXIT_REASON | ✓ / ✓ (API 30+) | ✓ / ✓ (WER) | ✓ / ~ | ✓ |
| DEEP_LINK / COMPONENT_LAUNCH | ✓ / ✓ | ~ (protokol işleyici) / ✗ | ✓ / ✗ | ✗ |
| APP_STORAGE_READ | ✓ (debug build, run-as) | ✓ | ✓ (simülatör dizini) | ✓ |
| HANDLE_METRICS | ✗ | ✓ | ✗ | ✗ |

### 12.2 Android Sürücüsü (özet — tüm ayrıntı Doküman 2'de)

- **Bağlantı:** `adb` (Android SDK Platform-Tools), `uiautomator2` Python kütüphanesi (cihaza kendi sunucu jar'ını kurar). Birden çok cihazda `--device <serial>` zorunlu.
- **Önerilen emülatör:** x86_64 **Google APIs** imajı (Google Play imajı değil; `adb root` için). Birincil API 34; uyumluluk için API 30 ikincil.
- **Cihaz hazırlığı (guard'lı):** animasyonlar 0, ekran açık kalsın, otomatik döndürme kapalı, proxy ayarı, IME.
- **UI:** `dump_hierarchy()` XML → `UIElement` normalizasyonu; sistem diyaloğu tespiti; WebView içeriği kısmi.
- **Girdi:** `set_text` (erişilebilirlik) birincil, uiautomator2'nin FastInputIME'si ikincil; uzun metin parçalı gönderilir.
- **Olaylar:** `logcat -b crash` (çökmeler), `logcat -b events` (`am_anr`, `am_crash`, `am_proc_died`), `logcat -b main,system` (canary eşleme, `ANR in`), `dumpsys activity exit-info <pkg>` (API 30+ çıkış sebebi), `pidof <pkg>` (canlılık).
- **Telemetri:** `dumpsys meminfo <pkg>` (TOTAL PSS, Java/Native heap), `/proc/<pid>/stat` CPU tick farkı.
- **Sıfırlama:** `am force-stop`, `pm clear` (+ izinleri yeniden ver), yeniden kurulum, `adb emu avd snapshot load`.
- **Ağ:** `adb reverse tcp:<port> tcp:<port>` + `settings put global http_proxy 127.0.0.1:<port>`; veya mitmproxy WireGuard modu + WireGuard istemci uygulaması.
- **Android'e özgü ek saldırı yüzeyi:** exported Activity/Service/Receiver'ları `am start/startservice/broadcast` ile doğrudan başlatma + bozuk intent extra'ları; deep link fuzzing (`am start -a android.intent.action.VIEW -d <uri>`).

### 12.3 Windows Sürücüsü

#### 12.3.1 Neden ajan mimarisi?

UI Automation (UIA) otomasyonu, hedef uygulamayla **aynı masaüstü oturumunda** çalışmak zorundadır. Windows Sandbox veya bir Hyper-V VM içindeki uygulamayı host'taki pywinauto göremez. Bu yüzden:

```text
Host: aegis (Orchestrator) ── RpcDriverClient ──TCP (127.0.0.1 → VM port yönlendirme)──►
VM/Sandbox: aegis-agent (Python gömülü dağıtım) ── RpcDriverServer ── WindowsDriver (pywinauto + psutil)
```

- `drivers/rpc/protocol.py`: JSON-RPC 2.0 benzeri; her `BaseDriver` metodu bir RPC metodudur; argüman ve dönüşler Pydantic modellerinin JSON hali. Sözleşme kuralı 1 (serileştirilebilirlik) bu yüzden vardır.
- Kimlik doğrulama: her koşuda üretilen rastgele token (Sandbox `.wsb` yapılandırmasıyla paylaşılan klasör üzerinden aktarılır).
- Ekran görüntüleri ve büyük dosyalar RPC içinde base64 değil, **paylaşılan klasör** üzerinden aktarılır; RPC yalnızca yolu döner.
- **Yerel mod:** İzolasyon gerekmiyorsa (`windows.isolation: none`) sürücü doğrudan aynı süreçte çalışır; aynı kod, RPC katmanı yok. Bu mod geliştirme içindir ve `preflight` uyarı verir: "Hedef uygulama ana sisteminizde izolasyonsuz çalışacak".

#### 12.3.2 İzolasyon seçenekleri

| Mod | Nasıl | Artı | Eksi |
|---|---|---|---|
| `none` | Doğrudan host | Basit, hızlı | Hiç izolasyon yok |
| `sandbox` | Windows Sandbox (`.wsb` dosyası: paylaşılan klasör, açılışta `aegis-agent` başlatma komutu, ağ açık/kapalı) | Her açılışta temiz, ücretsiz (Pro/Enterprise) | Snapshot yok; her koşu ~20–40 s açılış; Home sürümünde yok |
| `hyperv` | Hyper-V VM + checkpoint | Snapshot ile hızlı reset, tam kontrol | Kurulum maliyeti, VM imajı yönetimi |

#### 12.3.3 UI katmanı

- `pywinauto.Application(backend="uia").start(cmd)` veya `connect(process=pid)`.
- Ağaç: hedef sürecin tüm üst düzey pencereleri (`Desktop(backend="uia").windows(process=pid)`); diyaloglar ayrı pencere olarak gelir.
- Eşleme: `ControlType` → `ElementType` (Button→BUTTON, Edit/Document→INPUT, Text→TEXT, List/DataGrid/Tree→LIST, CheckBox→CHECKBOX, ...). `AutomationId` → `Locator.resource_id`, `Name` → `content_desc`/`text`.
- `BACK` eşlemesi yapılandırılabilir: varsayılan `Esc`; modal diyalogda "İptal/Cancel/Kapat" butonu; ana pencerede no-op.
- Ağaç taraması pahalıdır (büyük DataGrid'lerde saniyeler): derinlik sınırı (`max_depth: 12`), öğe sınırı (`max_elements: 600`) ve **zaman sınırı** uygulanır; aşılırsa kısmi ağaç + uyarı.

#### 12.3.4 Telemetri ve çökme tespiti

| Sinyal | Kaynak |
|---|---|
| Canlılık, çıkış kodu | `psutil.Process.wait(timeout=0)`; çıkış kodu ≠ 0 veya NTSTATUS (0xC0000005 erişim ihlali vb.) |
| Çökme dökümü | WER LocalDumps: `HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\<exe>` altında `DumpFolder`, `DumpType=1` (guard'lı yazılır, teardown'da silinir) |
| Çökme olayı | Windows Event Log, Application kanalı: Event ID 1000 (Application Error), 1026 (.NET Runtime), 1002 (Application Hang) |
| Donma | `IsHungAppWindow(hwnd)` + `SendMessageTimeout(WM_NULL, 5000 ms)` |
| Bellek | `psutil` `memory_full_info().private` (Private Bytes), `rss` |
| Handle / GDI / USER nesneleri | `psutil.Process.num_handles()`, `GetGuiResources(hProcess, GR_GDIOBJECTS/GR_USEROBJECTS)` |
| Alt süreçler | `children(recursive=True)`; alt süreç çökmeleri de izlenir |

#### 12.3.5 Ağ

- mitmproxy **local capture** modu (Windows'ta yerleşik, sürücü düzeyinde belirli süreci yakalar) — tercih edilen yöntem; proxy ayarını yok sayan uygulamaları da yakalar.
- Alternatif: WinINET sistem proxy'si (guard'lı) + mitmproxy CA'sının **yalnızca sandbox içindeki** kullanıcı kök deposuna eklenmesi. Host'un sertifika deposuna CA eklenmez (izolasyonsuz modda kullanıcıya açık onay sorulur).

### 12.4 iOS

- **Statik (her platformda çalışır):** `.ipa` bir ZIP'tir; `Payload/<App>.app/Info.plist` (`plistlib`), gömülü `embedded.mobileprovision` (CMS içindeki plist), Mach-O ikilisi (`LIEF`): PIE, stack canary (`___stack_chk_guard`), ARC (`_objc_release`), şifreli mi (`LC_ENCRYPTION_INFO cryptid`), zayıf API kullanımı (`_strcpy`, `_rand`, `CC_MD5`).
- **Dinamik (yalnızca macOS + Xcode):** Simülatör için derlenmiş `.app` (cihaz `.ipa`'sı simülatörde çalışmaz). `xcrun simctl install/launch/terminate/io screenshot`, UI için WebDriverAgent (`facebook-wda` Python istemcisi), loglar `xcrun simctl spawn booted log stream --predicate 'process == "<App>"'`, çökme raporları `~/Library/Logs/DiagnosticReports/*.ips`.
- **Sınırlar:** Gerçek cihaz dinamik testi kapsam dışı. Simülatörde Keychain davranışı ve bazı donanım API'leri farklıdır; rapor bunu belirtir.

### 12.5 Fake Sürücü (test altyapısı, ilk günden)

`drivers/fake/app_model.py` YAML ile tanımlanan bir **sahte uygulama** modelidir: ekranlar, öğeler, geçişler ve **enjekte edilmiş hatalar**:

```yaml
screens:
  home:
    elements:
      - {id: add, type: button, text: "Yeni Not", goto: editor}
      - {id: list, type: list}
  editor:
    elements:
      - {id: title, type: input}
      - {id: save, type: button, text: "Kaydet", goto: home}
bugs:
  - {when: {screen: editor, input: {element: title, length_gt: 5000}}, then: crash_managed, exception: "java.lang.OutOfMemoryError"}
  - {when: {screen: editor, rapid_tap: {element: save, count_gt: 3}}, then: duplicate_request, endpoint: "POST /notes"}
  - {when: {screen: home, rotate: true}, then: crash_managed, exception: "java.lang.IllegalStateException"}
```

Motor, oracle'lar ve raporlayıcı **gerçek cihaz olmadan** bu modelle saniyeler içinde test edilir. Her yeni motor özelliği önce Fake sürücüde bir hata senaryosuyla test edilir.

---

## 13. Statik Analiz Motoru

### 13.1 Arayüz

```python
class StaticAnalyzer(ABC):
    platform: ClassVar[Platform]
    def analyze(self, artifact: Path, ctx: StaticContext) -> StaticResult: ...

class StaticResult(_Model):
    app_info: AppInfo
    findings: tuple[FindingCandidate, ...]
    hints: "DynamicHints"        # dinamik fazlara aktarılan ipuçları

class DynamicHints(_Model):          # v2.1: core/hints.py'de tanımlıdır (ADR 0015)
    exported_components: tuple[ComponentHint, ...] = ()   # Android
    deep_link_patterns: tuple[str, ...] = ()              # "notes://open/{id}", "https://x.com/app/*"
    declared_screens: tuple[str, ...] = ()
    network_security: dict[str, Any] = {}                 # cleartext izinli domainler, kullanıcı CA güveni
    candidate_hosts: tuple[str, ...] = ()                 # koddaki URL'lerden çıkarılan hostlar
    urls_in_code: tuple[str, ...] = ()
```

**Statik → dinamik köprüsü** aracın farkıdır: statik analizde bulunan exported Activity'ler dinamik fazda doğrudan başlatılır ve çökerse "exported bileşen bozuk girdiyle çöküyor" bulgusu üretilir; deep link şemaları fuzz edilir; koddaki hostlar `scope.yaml` taslağına önerilir.

### 13.2 Android (APK) kuralları — özet

Tam liste Doküman 2'de. Kategoriler: manifest (debuggable, allowBackup, cleartext, exported bileşenler, eksik izin koruması, düşük targetSdk, task hijacking ipuçları), network security config (release'te kullanıcı CA güveni, cleartext domainler, pinning varlığı — bilgi), kod (TrustManager her şeye güveniyor, HostnameVerifier her şeyi kabul ediyor, WebView JS + `addJavascriptInterface`, `MODE_WORLD_READABLE`, ECB modu, MD5/SHA1 parola özeti, sabit IV, `Random` ile token), sırlar (bkz. 13.5), imza (yalnızca v1 imzası, debug sertifikası ile imzalı release).

### 13.3 Windows (PE) kuralları

| Kural | Kontrol (`pefile`) | Şiddet |
|---|---|---|
| `STATIC-WIN-001` ASLR yok | `OPTIONAL_HEADER.DllCharacteristics & DYNAMIC_BASE == 0` | MEDIUM |
| `STATIC-WIN-002` Yüksek entropili ASLR yok (64 bit) | `HIGH_ENTROPY_VA` | LOW |
| `STATIC-WIN-003` DEP/NX yok | `NX_COMPAT` | MEDIUM |
| `STATIC-WIN-004` CFG yok | `GUARD_CF` | LOW |
| `STATIC-WIN-005` SafeSEH yok (32 bit) | Load Config `SEHandlerTable` | LOW |
| `STATIC-WIN-006` İmzasız ikili | Security directory boş | INFO |
| `STATIC-WIN-007` Gömülü sırlar | String çıkarma (ASCII + UTF-16LE) + sır desenleri | HIGH (POSSIBLE) |
| `STATIC-WIN-008` .NET derlemesi: debug yapılandırması | CLR başlığı + `DebuggableAttribute` (dnfile ile) | LOW |
| `STATIC-WIN-009` Tehlikeli içe aktarmalar | `strcpy`, `sprintf`, `gets` | INFO |
| `STATIC-WIN-010` Manifest: `requireAdministrator` | Gömülü manifest kaynağı | INFO |

### 13.4 iOS (IPA) kuralları

`NSAllowsArbitraryLoads=true` (MEDIUM), domain bazlı ATS istisnaları (LOW), `NSAllowsArbitraryLoadsInWebContent` (LOW), özel URL şemaları (INFO + deep link ipucu), `get-task-allow=true` entitlement'ı release'te (HIGH), PIE yok (MEDIUM), stack canary yok (LOW), gömülü sırlar (HIGH, POSSIBLE), `NSFileProtectionNone` (MEDIUM), izin açıklama metinleri (bilgi).

### 13.5 Sır Tarayıcı (`static/secrets.py`) — tüm platformlar ortak

- Desenler `payloads/secret_patterns.yaml`: Google API anahtarı (`AIza[0-9A-Za-z\-_]{35}`), AWS erişim anahtarı (`AKIA[0-9A-Z]{16}`), Firebase URL (`[a-z0-9-]+\.firebaseio\.com`), özel anahtar başlıkları (`-----BEGIN (RSA|EC|OPENSSH) PRIVATE KEY-----`), Slack/Stripe/GitHub token önekleri, JWT (`eyJ[...]\.[...]\.[...]`), genel "anahtar kelime + yüksek entropi" kuralı.
- **Yanlış pozitif azaltma:** Shannon entropisi eşiği; bilinen örnek/placeholder değerler listesi (`YOUR_API_KEY`, `xxxx`); test dizinleri; aynı değer 20+ yerde → kütüphane sabiti olasılığı.
- Google API anahtarı gibi **istemcide bulunması normal** anahtarlar için şiddet LOW + "kısıtlamalarını kontrol edin" notu; özel anahtar/AWS gizli anahtarı HIGH.
- Rapora **değerin tamamı yazılmaz:** ilk 4 + son 4 karakter + uzunluk + sha256 kısaltması.

---

## 14. Ağ Katmanı

### 14.1 Proxy Yöneticisi

- `ProxyManager.start(spec)`: boş port seçer, mitmproxy'yi `multiprocessing.Process` içinde `DumpMaster` ile başlatır, eklentileri yükler, hazır olduğunu (port dinleniyor + sağlık isteği) doğrular.
- `ProxyManager.stop()`: önce düzgün kapatma, 5 s sonra `terminate`, 10 s sonra `kill`. Kayıt dosyaları kapatılır.
- mitmproxy CA'sı **koşuya özel bir confdir** içinde tutulur (`~/.aegis/mitm-ca/`) — kullanıcının kendi `~/.mitmproxy`'sine dokunulmaz.
- Sürüm: mitmproxy 12.x hedeflenir; eklenti API'si `requirements` içinde alt/üst sınırla sabitlenir (`mitmproxy>=12.2,<13`), büyük sürüm geçişi ayrı ADR ile yapılır.

### 14.2 Akış Modeli ve Uç Nokta Haritası

```python
class FlowSummary(_Model):
    flow_id: str
    ts_request: float
    ts_response: float | None
    client_app: str | None           # WireGuard/local capture'da süreç adı bilinebilir
    scheme: Literal["http", "https"]
    host: str
    port: int
    method: str
    path: str
    path_template: str               # /notes/{id}
    query_keys: tuple[str, ...]
    req_headers_redacted: dict[str, str]
    req_body_sha256: str | None
    req_body_excerpt: str | None     # en fazla 4 KB, maskelenmiş
    status: int | None
    resp_body_sha256: str | None
    resp_body_excerpt: str | None
    tls_error: str | None
    chaos_rule_id: str | None        # bu akışa kaos uygulandıysa
    canaries_found: tuple[str, ...]  # istek/yanıtta bulunan canary'ler
```

- **Yol şablonlama:** sayısal segment → `{id}`, UUID → `{uuid}`, 16+ hex → `{hex}`, base64-url 20+ → `{token}`, e-posta → `{email}`. Aynı konumda 5+ farklı değer gören segment de `{var}` olur.
- **Şema çıkarımı:** JSON gövdeler için `genson` ile JSON Schema; aynı uç nokta için birleştirilir. Sonuç OpenAPI 3.1 belgesi olarak dışa aktarılır (`network/openapi.json`).
- **Kimlik materyali tespiti:** `Authorization`, `Cookie`, `X-Api-Key`, `X-Auth-Token` başlıkları ve yanıtlardaki `Set-Cookie`, JSON'da `access_token|refresh_token|id_token` alanları → `SessionStore` (Authz modülü için). Rapora maskeli yazılır.

### 14.3 Kaos Motoru (`addon_chaos.py`)

```yaml
# payloads/chaos_rules.yaml
version: 1
rules:
  - id: chaos.delay.5s
    match: {host: "*", method: "*", path: "*", probability: 0.15}
    effect: {type: delay, ms: 5000}
  - id: chaos.http500
    match: {method: "GET", probability: 0.10}
    effect: {type: status, code: 500, body: '{"error":"internal"}'}
  - id: chaos.http429
    match: {probability: 0.05}
    effect: {type: status, code: 429, headers: {"Retry-After": "120"}}
  - id: chaos.drop_field
    match: {content_type: "application/json", probability: 0.10}
    effect: {type: json_mutation, op: drop_random_field}
  - id: chaos.type_flip
    match: {content_type: "application/json", probability: 0.10}
    effect: {type: json_mutation, op: flip_type}        # int→"str", obj→null, list→{}
  - id: chaos.truncate
    match: {probability: 0.05}
    effect: {type: truncate_body, keep_ratio: 0.5}
  - id: chaos.malformed
    match: {probability: 0.05}
    effect: {type: replace_body, body: '{"data": [1, 2,'}
  - id: chaos.empty_200
    match: {probability: 0.05}
    effect: {type: replace_body, body: ''}
  - id: chaos.reset
    match: {probability: 0.03}
    effect: {type: kill_connection}
  - id: chaos.huge
    match: {probability: 0.02}
    effect: {type: inflate_json_array, factor: 1000}    # 10 öğelik liste → 10.000
```

- Olasılık kararı mitmproxy sürecinde, ana tohumdan türetilen alt tohumla (`derive_seed(master, "chaos")`) verilir; her uygulanan kural akışa `chaos_rule_id` olarak yazılır.
- `chaos_resilience` oracle'ı: kaos uygulanan akıştan sonraki `window_s` (varsayılan 8 s) içindeki çökme → `NET-CHAOS-001`; kanıt olarak orijinal ve mutasyona uğramış yanıt birlikte saklanır.
- Kaos **yalnızca NET_CHAOS fazında** aktiftir; diğer fazlarda proxy pasif kayıt yapar. Böylece "çökme kaostan mı, UI'dan mı?" karışıklığı olmaz.

### 14.4 Offline Mock (Kayıt ve Yeniden Oynatma)

- `addon_replay.py`: daha önce kaydedilmiş `flows.mitm` dosyasından, `method + path_template + (opsiyonel) gövde hash'i` anahtarıyla yanıt verir. Eşleşme yoksa: yapılandırmaya göre `404`, `502` veya gerçek sunucuya geçir (`passthrough`).
- Kullanım: backend yokken/kapalıyken UI fuzz'ı sürdürmek; deterministik replay (ağ verisi sabit → replay sapması azalır).
- **Opsiyonel FastAPI durumlu mock (`mock_server.py`):** Basit CRUD davranışı gereken durumlar için (POST ile oluşturulan kaydın GET ile dönmesi). Çıkarılmış OpenAPI'den rotalar üretir, bellek içi depo kullanır. v1'de opsiyoneldir; çoğu ihtiyaç kayıt-oynatma ile karşılanır.

### 14.5 Yetkilendirme (IDOR) Modülü

> **Bu modül gerçek bir sunucuya istek gönderir.** Yalnızca `scope.yaml` içinde açıkça izin verilen hostlarda ve yetki beyanı doldurulmuşsa çalışır. Varsayılan kapalıdır.

**Akış:**

```text
1. Oturum toplama: setup_flow login_user_a ile A olarak gezin → A'nın kimlik materyali + A'nın akışları
                   (A'nın oluşturduğu kayıtlar canary içerir: not başlığı "AGC-...")
                   setup_flow login_user_b → B'nin kimlik materyali
2. Planlama (planner.py): A'nın akışlarından "kaynak taşıyan" istekleri seç
   - path_template'te {id}/{uuid} olanlar, gövde/sorguda *_id alanı olanlar
   - varsayılan yalnızca GET/HEAD; allow_mutating: true ise PUT/PATCH/DELETE (yalnızca staging!)
3. Yürütme (executor.py), her istek için 3 varyant:
   a) A kimliğiyle (taban çizgisi — kaynak hâlâ var mı?)
   b) B kimliğiyle (IDOR)
   c) kimliksiz (eksik kimlik doğrulama)
   Hız sınırı: varsayılan 2 istek/s, en fazla max_requests (varsayılan 300)
4. Karşılaştırma (comparator.py):
   - b) 2xx ve yanıtta A'nın canary'si → AUTHZ-IDOR-001 CONFIRMED
   - b) 2xx ve normalize JSON benzerliği (A yanıtına) ≥ 0.9 → AUTHZ-IDOR-002 LIKELY
   - c) 2xx ve benzerlik ≥ 0.9 → AUTHZ-NOAUTH-001
   - 401/403/404 → geçti (rapor: test edilen uç nokta listesi)
5. Kuru çalıştırma: --dry-run planı listeler, hiçbir istek göndermez.
```

`ScopeGuard` her giden isteği (executor dahil, mitmproxy değil — aktif istekler ayrı `httpx` istemcisiyle gider) host izin listesine karşı denetler; ihlalde `ScopeViolation` fırlatır ve koşu durur.

---

## 15. Opsiyonel Yerel LLM Danışmanı

| Kural | Uygulama |
|---|---|
| Varsayılan kapalı | `llm.enabled: false` |
| Yalnızca loopback | `base_url` ayrıştırılır; host `127.0.0.1`, `::1` veya `localhost` değilse `ConfigError` |
| Kritik yolda değil | Her çağrı zaman aşımlı (varsayılan 30 s); hata/zaman aşımında deterministik yedek |
| Yapılandırılmış çıktı | Ollama `/api/chat` + `format` (JSON şeması); Pydantic ile doğrulanır; geçersizse 1 yeniden deneme sonra yedek |
| Tekrarlanabilirlik | `temperature: 0`, `seed: derive_seed(master, "llm")`; istem hash'i → yanıt önbelleği (`~/.aegis/llm-cache/`); her çağrı `llm_call` olayı olarak (istem hash'i + yanıt) kaydedilir → replay LLM'siz çalışır |
| Yetki sınırı | LLM şiddet, güven veya bulgu varlığına **karar vermez**; yalnızca (a) form değerleri önerir, (b) rapor için kök neden/çözüm metni üretir (`llm_notes`, "AI tarafından üretildi" etiketiyle) |
| Gizlilik | Gönderilen istemler maskelenmiş içerikle oluşturulur; yerel olsa bile parolalar gönderilmez |

**Görevler:**
1. **Akıllı form doldurma:** Girdi: ekrandaki öğelerin kısa özeti (tip, hint, etiket). Çıktı şeması: `{fields: [{element_id, value, rationale}]}`.
2. **Rapor zenginleştirme:** Girdi: bulgu + stack trace kesiti + son 10 aksiyon. Çıktı: `{probable_cause, suggested_fix, confidence_note}`.
3. **(Opsiyonel, VLM) Ağaçsız ekranlar:** Ekran görüntüsünden tıklanabilir bölge önerisi (koordinat ızgarası stratejisini besler).

Önerilen yerel modeller (kullanıcının donanımına göre, rapor dışı tavsiye): 7–14B parametreli talimat modelleri metin görevleri için yeterlidir; VLM görevi daha ağırdır ve opsiyoneldir.

---

## 16. Kanıt Deposu ve Raporlama

### 16.1 Kanıt Deposu

- **İçerik adresli:** Dosya sha256'sı hesaplanır; aynı içerik iki kez yazılmaz (aynı ekran 100 kez görülse de tek PNG).
- **Halka tampon:** Son `ring_size` (varsayılan 10) ekran görüntüsü bellekte/diske geçici tutulur; bir bulgu oluşunca bulgudan önceki ekranlar "kalıcı" işaretlenir. Bulgu yoksa tampon döner; disk dolmaz.
- **Ekran görüntüsü politikası:** her aksiyonda değil; (a) yeni ekran hash'inde, (b) bulgu anında, (c) halka tampon için her N aksiyonda. Bu, Android'de aksiyon başına ~150–300 ms tasarruf sağlar.
- **Log penceresi:** `log_window:-5s:+2s` isteği, ilgili zaman aralığındaki logları (maskelenmiş) bir kanıt dosyasına keser.
- **Disk kotası:** `evidence.max_mb` (varsayılan 500 MB); aşılırsa en eski kalıcı olmayan kanıtlar silinir, kalıcı olanlar korunur, rapora uyarı düşülür.

### 16.2 `report.json` (şema sürümlü)

```json
{
  "schema_version": "1.0",
  "run": {"run_id": "...", "app": {...AppInfo}, "device": {...DeviceInfo}, "started_at": "...", "duration_s": 300,
          "mode": "aggressive", "master_seed": 424242, "tool_version": "0.1.0"},
  "summary": {"screens_discovered": 23, "declared_screens": 31, "screen_coverage": 0.74,
              "actions": 912, "findings_by_severity": {"critical": 1, "high": 3, "medium": 5, "low": 2, "info": 7},
              "peak_memory_kb": 412000, "crashes": 4, "unique_crashes": 2, "network_flows": 380, "endpoints": 17},
  "findings": [ {...Finding} ],
  "static": {"analyzer_version": "...", "findings": [...]},
  "network": {"endpoints": [...], "chaos_rules_applied": {...}, "authz": {"tested": 22, "failed": 1}},
  "coverage": {"screen_graph_ref": "screen_graph.json", "unvisited_declared_screens": [...]},
  "limitations": ["HTTPS yakalanamadı: uygulama kullanıcı CA'sına güvenmiyor (NET-TLS-001)", "..."]
}
```

**`limitations` alanı zorunludur.** Aracın yapamadıklarını açıkça söylemek, yanlış güven hissini önler ("0 ağ bulgusu" ≠ "ağ güvenli", eğer trafik hiç yakalanamadıysa).

### 16.3 `report.html`

- Tek dosya, harici kaynak yok (CSS/JS satır içi; ekran görüntüleri küçük önizleme olarak base64, tam boyut `evidence/` göreli bağlantı). Jinja2 şablonu.
- Bölümler: Yönetici özeti (kartlar + şiddet dağılımı), Sınırlamalar, Bulgular (filtrelenebilir; her kart: şiddet/güven rozeti, açıklama, kanıt galerisi, stack trace katlanır blok, aksiyon zinciri, replay komutu kopyala butonu, CWE/MASVS), Keşif haritası (ekran grafiği, basit SVG), Bellek/CPU zaman çizelgesi (satır içi SVG), Ağ uç noktaları tablosu, Statik bulgular, Koşu meta verisi.
- Erişilebilirlik ve yazdırma: koyu/açık tema, `@media print` desteği.
- HTML'e yazılan tüm dış veriler (uygulama metinleri, log satırları, yanıt gövdeleri) **kaçırılır** (Jinja2 autoescape); fuzz payload'ları rapora XSS olarak sızmamalıdır.

### 16.4 SARIF ve JUnit

- SARIF 2.1.0: statik bulgular (dosya/bileşen konumlu) ve dinamik bulgular (konumsuz, `properties` içinde kanıt bağlantıları). GitHub code scanning gibi araçlara yüklenebilir.
- JUnit XML: her oracle kategorisi bir test durumu; eşik üstü bulgu = başarısız test.

---

## 17. Replay ve Minimizasyon

### 17.1 Replay

```bash
aegis replay reports/note_app_20261208T174512 --until F-0003 [--speed 1.0] [--device emulator-5554]
```

1. `run.json`'dan yapılandırma, seed ve uygulama sürümü okunur; kurulu sürüm farklıysa uyarı.
2. Cihaz aynı başlangıç durumuna getirilir (reinstall/clear_data veya snapshot) ve aynı `setup_flows` çalışır.
3. `events.jsonl`'daki `origin ∈ {explorer, fuzzer, stress, static, llm, setup_flow}` aksiyonları sırayla uygulanır; recovery aksiyonları yeniden üretilmez, gerektiğinde yeniden tetiklenir.
4. Her adımdan önce `screen_hash_before` karşılaştırılır. Uyuşmazlık → yapılandırmaya göre `strict` (dur), `tolerant` (locator ile devam et, sapmayı kaydet).
5. Hedef bulgunun parmak izi tekrar görülürse "yeniden üretildi" (✔), görülmezse "üretilemedi" + sapma noktası raporlanır.
6. Replay'in kendisi de yeni bir koşu dizini üretir (karşılaştırma için).

### 17.2 Minimizasyon (Delta Debugging)

Repro zinciri 400 aksiyon olabilir. `aegis minimize <run> --finding F-0003`:
- ddmin algoritması: zinciri parçalara böl, parçaları çıkararak replay et, bulgu hâlâ oluşuyorsa küçült.
- Her deneme gerçek cihazda replay olduğu için pahalıdır: `--max-attempts` (varsayılan 30) ve `--time-budget`.
- Snapshot yeteneği varsa her deneme snapshot'tan başlar (büyük hızlanma).
- Sonuç `ReproInfo(minimized=True)` ile bulguya yazılır; HTML'de "minimal adımlar" olarak gösterilir.

---

## 18. Yapılandırma, Kapsam Dosyası ve CLI

### 18.1 `config/default_profile.yaml`

```yaml
schema_version: 1
run:
  duration_s: 300
  mode: standard                 # quick | standard | aggressive
  master_seed: null              # null → rastgele, run.json'a yazılır
  phases: auto                   # veya [explore, fuzz, stress, net_chaos]
  max_findings: 200
  max_recoveries: 15
  settle_ms: 300
  adaptive_settle: true          # UI ağacı iki ardışık okumada aynıysa beklemeyi kısalt
  correlation_window_s: 5
  output_dir: reports
explore:
  strategy: unvisited_first
  abstraction_level: auto        # 1 | 2 | 3 | auto
  max_actions_per_screen: 40
  dangerous_patterns: ["(?i)log ?out|sign ?out|çıkış|oturumu kapat", "(?i)delete account|hesabı sil"]
  avoid_patterns: []
  allowed_foreign_apps: ["com.google.android.permissioncontroller", "com.android.permissioncontroller", "com.android.documentsui"]
  inline_fuzz: true
fuzz:
  payload_file: payloads/fuzz_payloads.yaml
  categories: [boundary, encoding, type_mismatch, injection, format_string, canary]
  max_payloads_per_field: 12
  submit_after_input: true
  valid_values:
    email: "aegis+{canary}@example.com"
    phone: "+905551112233"
    number: "42"
    free_text: "Aegis {canary}"
stress:
  rapid_tap: {count: 20, interval_ms: 50}
  rotate_probability: 0.15
  background_probability: 0.10
  background_duration_ms: [200, 5000]
telemetry:
  sample_every_n_actions: 5
  memory_trend: {min_samples: 12, slope_kb_per_min: 2048, r2: 0.8}
evidence:
  screenshot_on_new_screen: true
  ring_size: 10
  max_mb: 500
network:
  enabled: false
  mode: system_proxy             # system_proxy | wireguard | local_capture | none
  port: 8080                     # doluysa otomatik boş port
  ca_strategy: auto              # auto | debug_overrides | system_store_root | apex_inject | none
  chaos:
    enabled: false
    rules_file: payloads/chaos_rules.yaml
    window_s: 8
  record_offline_mock: true
authz:
  enabled: false                 # scope.yaml olmadan açılamaz
  scope_file: config/scope.yaml
llm:
  enabled: false
  base_url: http://127.0.0.1:11434
  model: ""
  timeout_s: 30
redaction:
  patterns: ["(?i)bearer\\s+[a-z0-9._-]+", "(?i)\"password\"\\s*:\\s*\"[^\"]*\""]
platform:
  android:
    device_serial: null
    avd_name: null               # verilirse emülatör otomatik başlatılır
    use_snapshot: true
    disable_animations: true
  windows:
    isolation: sandbox           # none | sandbox | hyperv
    back_mapping: escape
  ios:
    simulator_udid: null
```

**Öncelik sırası:** kod içi varsayılanlar < `default_profile.yaml` < `profiles/<mode>.yaml` < `--config dosya.yaml` < `AEGIS_*` ortam değişkenleri (`AEGIS_RUN__DURATION_S=600`) < CLI bayrakları. Son birleşmiş yapılandırma `run.json`'a (maskelenmiş) yazılır ve sha256'sı `run_started`'a eklenir.

### 18.2 `config/scope.example.yaml`

```yaml
schema_version: 1
authorization:
  statement: "Bu sistemlerin sahibiyim veya yazılı test yetkim var."
  owner: "Ad Soyad"
  date: "2026-12-08"
targets:
  apps: ["com.example.notes"]
network:
  allowed_hosts: ["api-staging.example.com", "127.0.0.1", "10.0.2.2"]
  denied_hosts: ["*.google.com", "*.googleapis.com", "*.facebook.com"]
  active_tests:
    authz: true
    allow_mutating_methods: false
    max_requests: 300
    rate_limit_rps: 2
```

`authorization` bölümü boşsa aktif testler başlamaz. Bu bir hukuki koruma değildir; kullanıcının ne yaptığının farkında olduğunu belgeler.

### 18.3 CLI

| Komut | Amaç |
|---|---|
| `aegis doctor [--platform android] [--restore <run_dir>]` | Ortam kontrolü (adb, emülatör, Python paketleri, mitmproxy, Ollama); yarım kalan koşunun cihaz ayarlarını geri yükleme |
| `aegis devices` | Bağlı cihaz/emülatör/simülatör listesi |
| `aegis static --artifact X` | Yalnızca statik analiz |
| `aegis run --platform android --artifact X --duration 300 --mode aggressive [--enable-proxy] [--enable-proxy-chaos] [--seed N] [--config f.yaml]` | Tam koşu |
| `aegis replay <run_dir> [--until F-0003]` | Yeniden oynatma |
| `aegis minimize <run_dir> --finding F-0003` | Minimum repro |
| `aegis report <run_dir> [--format html,json,sarif,junit]` | Raporları events'ten yeniden üret |
| `aegis diff <run_a> <run_b>` | İki koşu arasında yeni/kapanan bulgular (parmak izine göre) |
| `aegis net record --platform android --artifact X` | Yalnızca trafik kaydı + uç nokta haritası |
| `aegis authz --run <run_dir> --scope config/scope.yaml [--dry-run]` | IDOR testi |
| `aegis payloads list|validate` | Payload dosyalarını doğrulama |

**Çıkış kodları:** `0` eşik üstü bulgu yok · `1` eşik üstü bulgu var (`--fail-on high`) · `2` araç hatası · `3` yapılandırma hatası · `4` preflight blocker · `130` kullanıcı kesmesi.

---

## 19. Güvenlik, Gizlilik ve Etik Sınırlar

1. **Kendi uygulaman / yetkili hedef:** Araç, kullanıcının sahibi olduğu veya test yetkisi bulunan uygulamalar için tasarlanmıştır. Aktif ağ testleri kapsam dosyası ve yetki beyanı olmadan çalışmaz.
2. **Aracın kendi güvenliği:**
   - Hedef uygulama ikilisi host'ta **asla çalıştırılmaz** (Windows `isolation: none` açık onay ve uyarı ister).
   - Statik analiz ikiliyi çalıştırmaz; ZIP açarken yol geçişi (zip slip) ve sıkıştırma bombası korumaları (toplam açılmış boyut ve dosya sayısı sınırı) uygulanır.
   - Rapordaki tüm uygulama kaynaklı metinler HTML kaçışlı.
   - RPC ajanı rastgele token ile kimlik doğrular, yalnızca loopback/sanal ağ arayüzünde dinler.
   - mitmproxy CA özel anahtarı `~/.aegis/mitm-ca/` altında `0600` izinle; koşu bitince cihazdaki geçici CA kaldırılır.
3. **Veri minimizasyonu:** Kanıtlarda parolalar/token'lar maskelenir; rapor paylaşılmadan önce `aegis report --redact-strict` ile ekstra maskeleme (ekran görüntülerinde parola alanlarının bulanıklaştırılması — sınırlar bilinen alanlar için).
4. **Hiçbir telemetri yok:** Aracın kendisi kullanım verisi göndermez; güncelleme kontrolü yapmaz.

---

## 20. Test Stratejisi ve Referans Hedef Uygulama

### 20.1 Test Piramidi

| Katman | Kapsam | Araç | Ne zaman |
|---|---|---|---|
| Birim | Modeller, fingerprint normalizasyonu, yol şablonlama, payload üreteçleri, logcat/dumpsys ayrıştırıcıları (fixture dosyalarıyla), severity eşleme | pytest | Her commit |
| Sözleşme | Her `BaseDriver` gerçekleştirmesi ortak sözleşme testlerinden geçer (`tests/contract/test_driver_contract.py`, parametrik) | pytest | Her commit (Fake), gecelik (Android) |
| Motor entegrasyon | Orkestratör + Fake sürücü + oracle'lar + rapor; enjekte hatalar bulunuyor mu | pytest + FakeClock | Her commit |
| Cihaz entegrasyon | Android sürücü + gerçek emülatör + AegisTarget | pytest -m device | Gecelik / elle |
| Uçtan uca | `aegis run` CLI → rapor; **tespit matrisi** karşılaştırması | pytest -m e2e | Sürüm öncesi |

Statik kalite: `ruff` (lint+format), `mypy --strict` (core, engine, drivers/base), `import-linter`, `pip-audit` (bağımlılık açıkları).

### 20.2 AegisTarget — Bilerek Hatalı Referans Uygulamalar

Aracın "çalıştığını" kanıtlamanın tek yolu, **hataları bilinen** bir hedefe karşı ölçmektir.

**Android `AegisTarget` (Kotlin, debug build, `network_security_config` debug-overrides ile kullanıcı CA güveni):**

| # | Enjekte hata | Beklenen rule_id |
|---|---|---|
| 1 | Not başlığı 5.000+ karakterde `OutOfMemoryError`/`IllegalArgumentException` | STAB-CRASH-001 |
| 2 | "Ağır işlem" butonu ana thread'de 10 s uyur | STAB-ANR-001 |
| 3 | Ekran döndürülünce null fragment çökmesi | STAB-CRASH-001 |
| 4 | Native kütüphanede belirli girdiyle `abort()` | STAB-CRASH-002 |
| 5 | Her açılışta statik listeye Activity ekleyen sızıntı ekranı | PERF-MEM-001 / PERF-MEM-002 |
| 6 | Kaydet butonu debounce'suz → çift POST | NET-DUP-001 |
| 7 | Giriş parolasını `Log.d` ile yazar | PRIV-LOG-001 |
| 8 | Parolayı `SharedPreferences`'a düz yazar | PRIV-STORE-001 |
| 9 | Bir uç nokta düz HTTP | NET-CLEAR-001/002 |
| 10 | Exported Activity, extra yoksa NPE | CMP-CRASH-001 |
| 11 | Deep link `notes://open/{id}` sayısal olmayan id'de çöker | CMP-CRASH-001 |
| 12 | Liste yanıtında `items` alanı eksikse çöker | NET-CHAOS-001 |
| 13 | Manifest: `allowBackup=true`, exported provider, gömülü sahte AWS anahtarı | STATIC-AND-xxx |
| 14 | Login arkasındaki ekranda gizli çökme | Setup flow çalışıyorsa STAB-CRASH-001 |

**Backend `test-targets/backend` (FastAPI):** `GET /notes/{id}` sahiplik kontrolü yapmaz (IDOR), `GET /admin/stats` kimlik doğrulamasız, `POST /notes` idempotent değil, SQL hata mesajını yanıtta döndüren bir uç nokta.

**Windows `AegisTargetWin` (WinForms veya WPF):** uzun girdide çökme, handle sızıntısı (her tıklamada kapatılmayan `Font`/`Brush`), donma butonu, erişim ihlali (P/Invoke ile), parolayı `%APPDATA%`'ya düz yazma.

**Tespit matrisi testi:** E2E testi koşuyu yapar ve `expected_findings.yaml` ile karşılaştırır: bulunan / kaçırılan / beklenmeyen. Hedef: v1.0'da Android matrisinin ≥ %85'i, 3 ardışık koşuda tutarlı. Kaçırılan her madde ya bir hata kaydıdır ya da `limitations`'a eklenir.

---

## 21. Performans, Eşzamanlılık ve Kaynak Yönetimi

| Konu | Hedef / kural |
|---|---|
| Aksiyon hızı (Android, uiautomator2) | 1–2 aksiyon/s (ağaç okuma ~200–800 ms). Stres fazında ağaç her aksiyonda değil, her N aksiyonda okunur. Karşılaştırma için: model tabanlı araçlar (Fastbot gibi) saniyede ~12 aksiyona çıkabiliyor; AegisLocal hızdan çok **gözlem derinliği** için tasarlandı. |
| `dumpsys meminfo` maliyeti | ~200–600 ms; her 5 aksiyonda bir (yapılandırılabilir) |
| Bellek (araç) | Olaylar akış halinde diske; bellekte yalnızca son pencere (varsayılan 2.000 olay) + ekran grafiği |
| Windows host | mitmproxy süreci `multiprocessing` ile Windows'ta `spawn` yöntemiyle başlar: sürece aktarılan her nesne picklable olmalı (kuyruklar, yapılandırma modeli). Emülatör hızlandırması WHPX (Hyper-V ile birlikte çalışır) veya AEHD (Hyper-V kapalıyken). |
| Zaman aşımları | Her adb/RPC çağrısı `subprocess.run(timeout=...)`; asılı kalan `uiautomator2` çağrısı ayrı watchdog thread'iyle kesilir ve sürücü yeniden başlatılır |
| Paralel koşu | v2'de tek cihaz/tek koşu. Tasarım hazırlığı: port, koşu dizini ve guard dosyaları koşuya özel; sabit global durum yok. İleride `aegis run --devices a,b` her cihaz için ayrı süreç olarak çalışır. |
| Disk | Kanıt kotası; `flows.mitm` büyürse (> 200 MB) döndürme |
| Büyük UI ağaçları | Öğe sınırı ve derinlik sınırı; aşılınca rapor uyarısı |

---

## 22. CI/CD Entegrasyonu ve Paketleme

- **Paketleme:** `pyproject.toml` ile ekstra bağımlılık grupları: `pip install aegis-local[android,network]`, `[windows]`, `[ios]`, `[llm]`. Windows ajanı için gömülü Python dağıtımıyla zip (`aegis-agent-win.zip`).
- **Docker (Linux, Android):** İmaj: Python + Android SDK cmdline-tools + emulator + bir sistem imajı; KVM gerektirir (`--device /dev/kvm`). Başsız emülatör: `emulator -avd aegis34 -no-window -no-audio -no-boot-anim -gpu swiftshader_indirect -read-only`.
- **GitHub Actions örneği:** Linux runner + KVM etkinleştirme + emülatör başlat + `aegis run --mode quick --fail-on high` + raporu artifact olarak yükle + SARIF'i code scanning'e gönder.
- **Sürümleme:** SemVer; `SCHEMA_VERSION` ve `FINGERPRINT_VERSION` ayrı tutulur; değişiklikler `CHANGELOG.md`'de.

---

## 23. Risk Kaydı

| # | Risk | Olasılık | Etki | Azaltma |
|---|---|---|---|---|
| R1 | HTTPS yakalanamıyor (CA güveni/pinning) | Yüksek | Yüksek | Debug build + debug-overrides yönergesi; `NET-TLS-001` ile açıkça raporla; ağ modülü olmadan da değer üret |
| R2 | uiautomator2 kararsızlığı (servis düşmesi, yavaş dump) | Orta | Yüksek | Watchdog + servis yeniden başlatma; ağaç okumada zaman aşımı; adb tabanlı `uiautomator dump` yedeği |
| R3 | Keşif bir ekranda takılıyor / patlıyor | Orta | Orta | Soyutlama seviyeleri, ekran başı aksiyon sınırı, geri dönüş yolu, kapsam metrikleri ile görünür kılma |
| R4 | Yanlış pozitifler (sır tarama, bellek trendi) | Yüksek | Orta | Güven seviyesi alanı; POSSIBLE bulgular raporda ayrı; kural bazlı bastırma (`suppressions.yaml`) |
| R5 | Replay sapması | Yüksek | Orta | Snapshot, offline mock, tolerant mod; dürüst "üretilemedi" raporu |
| R6 | Windows Sandbox kullanılamıyor (Home sürüm) | Orta | Orta | Hyper-V veya `none` (uyarılı); belgelenmiş gereksinim |
| R7 | Kapsam dışı hosta aktif istek | Düşük | Çok yüksek | ScopeGuard en alt katmanda; dry-run; varsayılan kapalı; testlerde zorunlu negatif test |
| R8 | Cihaz ayarlarının geri alınmaması | Orta | Orta | Guard dosyası + `doctor --restore` + başlangıçta yarım koşu tespiti |
| R9 | Bağımlılık API kırılması (mitmproxy, androguard, uiautomator2) | Orta | Orta | Sürüm aralığı sabitleme; adaptör katmanları (`adb.py`, `ui.py`, `proxy_manager.py`); sözleşme testleri |
| R10 | Kapsam genişliği tek kişiye fazla | Yüksek | Yüksek | Faz planı; Android v1.0 bağımsız değerli bir sürüm; Windows/iOS opsiyonel ileri fazlar |
| R11 | Fuzz girdisi gerçek backend'de kalıcı çöp veri bırakır | Orta | Orta | Staging/yerel backend önerisi; canary önekiyle temizlik betiği ipucu; `fuzz.submit_after_input` kapatılabilir |
| R12 | Hedef uygulama tehlikeli aksiyon yapar (ödeme, SMS) | Düşük | Yüksek | Test ortamı hesapları; `avoid_patterns`; emülatörde SIM/ödeme yok |

---

## 24. Mimari Karar Kayıtları (ADR) Listesi

Her ADR `docs/adr/NNNN-baslik.md` formatında: Bağlam, Karar, Alternatifler, Sonuçlar.

| No | Karar |
|---|---|
| 0001 | Python 3.12+ (v2.1), Pydantic v2 sözleşme modelleri, `src/` düzeni |
| 0002 | Sürücü arayüzü serileştirilebilir; RPC'ye hazır |
| 0003 | `events.jsonl` tek gerçek kaynağı; raporlar türetilir |
| 0004 | Ana döngü tek thread; arka plan yalnızca kuyruğa yazar |
| 0005 | Yetenek bayrakları; platform dalı yasak |
| 0006 | Oracle şiddet belirlemez; şiddet tablosu yapılandırmada |
| 0007 | mitmproxy ayrı süreçte; kaos eklenti içinde |
| 0008 | IDOR yalnızca gerçek backend + kapsam dosyası |
| 0009 | Ekran soyutlama seviyeleri ve uyarlamalı inceltme |
| 0010 | Canary tabanlı gizlilik oracle'ları |
| 0011 | Windows izolasyonu için ajan mimarisi |
| 0012 | LLM yalnızca loopback, karar yetkisi yok, yanıtlar kaydedilir |
| 0013 | Parmak izi normalizasyonu ve `FINGERPRINT_VERSION` |
| 0014 | Android CA stratejisi: debug-overrides birincil |
| 0015 | (v2.1) Katmanlar arası paylaşılan modeller core'da (`FindingCandidate`, `RunEvent`, `DynamicHints`) |
| 0016 | (v2.1) Olay türü kaydı (`EVENT_KINDS`) + `technical` olay türü |
| 0017 | (v2.1) Canary eşlemesi için `BaseDriver.watch_strings` |

---

## 25. Sözlük

| Terim | Anlamı |
|---|---|
| **ANR** | Application Not Responding — Android'de ana thread'in ~5 s yanıt vermemesi |
| **Canary** | Sızıntı tespiti için girilen benzersiz işaretli değer |
| **Capability** | Sürücünün desteklediği yetenek bayrağı |
| **Exported bileşen** | Başka uygulamaların başlatabildiği Android Activity/Service/Receiver/Provider |
| **Fingerprint** | Bulgu tekilleştirme anahtarı |
| **Guard** | Cihazda değiştirilen ayarların orijinal değerlerinin kaydı |
| **IDOR** | Insecure Direct Object Reference — başka kullanıcının kaynağına ID değiştirerek erişim |
| **Oracle** | Bir gözlemin bulgu olup olmadığına karar veren bileşen |
| **PSS** | Proportional Set Size — paylaşılan belleği orantılı sayan bellek ölçüsü |
| **Replay** | Kaydedilmiş aksiyon zincirini yeniden oynatma |
| **Screen hash** | Ekranın yapısal kimliği |
| **Setup flow** | Login gibi ön koşul aksiyon dizisi |
| **Snapshot** | Emülatör/VM'in kaydedilmiş tam durumu |
| **Tick** | Orkestratörün bir gözlem-karar-eylem döngüsü |
| **WER** | Windows Error Reporting |
