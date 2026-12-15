# AegisLocal — Faz Faz Geliştirme Planı (Windows Sürümü)

| Alan | Değer |
|---|---|
| **Doküman** | 5 — Windows yol haritası |
| **Sürüm** | 1.0 |
| **Tarih** | 15 Aralık 2026 |
| **Dayandığı tasarım** | Doküman 1: Tam proje TDD (atıflar "TDD-1 §12.3" biçimindedir); Doküman 3, Faz 15–17 |
| **Hedef** | Windows v2.0: taşınabilir `.exe` için PE statik analizi + keşif + fuzz + stres + çökme/donma/sızıntı + gizlilik + ağ; izolasyonlu (Windows Sandbox / Hyper-V) çalışma |
| **Teslim biçimi** | Her faz = bir PR (`phase/wN-...` dalı → `main`) |
| **Önceki sürüm** | Android v1.0.0 (Doküman 4, A0–A16) |

> **Araştırma notları (15 Aralık 2026).** TDD-1 §12.3 ve Doküman 3'teki Windows varsayımları güncel sürümlerle ve GitHub'daki
> bir denemeyle karşılaştırıldı. Değişenler (gerekçeler ADR 0011'de):
> 1. **UIA katmanı pywinauto değil, doğrudan UI Automation (comtypes).** pywinauto'nun son sürümü 0.6.9 (Ocak 2025);
>    comtypes etkin (1.5.0, Kasım 2026). Önbellekli tek çağrıyla (`FindAllBuildCache`) bütün ağaç okunur: Notepad'in 27
>    öğesi GitHub makinesinde 25 ms. pywinauto her öğe için ayrı COM çağrısı yapar.
> 2. **GitHub'ın Windows makinesinde masaüstü testleri çalışıyor.** `windows-latest` (Windows Server 2025) etkileşimli bir
>    oturumda (`runneradmin`, console) koşar: UIA ağacı, ValuePattern ile yazma, gerçek fare ve klavye girdisi, ön plan
>    penceresi, ekran görüntüsü (siyah değil, 1024×768) ve `IsHungAppWindow` denendi, hepsi çalıştı. .NET 10 SDK kurulu.
> 3. **GitHub'ın standart makinelerinde iç içe sanallaştırma yok** (SLAT kapalı ölçüldü). Windows Sandbox ve Hyper-V
>    testleri orada koşamaz; W9–W10 kabulü için yer ayrıca kararlaştırılır (§0.5).
> 4. **Windows Sandbox'ın komut satırı aracı (`wsb`).** Windows 11 24H2'den beri `wsb start/exec/ip/share/stop` var;
>    `.wsb` dosyası + `LogonCommand` yerine ajan bununla başlatılır, `wsb` yoksa `.wsb` yoluna düşülür.
> 5. **Uygulama başlatıcıları.** Windows 11'in yeni Notepad'i gibi uygulamalarda başlatılan süreç pencereyi açan süreç
>    değildir. Sürücü hedefi yalnızca başlattığı PID ile değil, pencere sahibi süreç ve alt süreç ağacıyla izler.
> 6. **Yönetici yetkisi isteyen parçalar.** WER LocalDumps (`HKLM`) ve mitmproxy'nin `local` modu (WinDivert) yönetici ister.
>    İzolasyonsuz modda yetki yoksa bu parçalar devre dışı kalır ve rapor bunu sınırlama olarak yazar; Sandbox içinde ajan
>    yöneticidir.
> 7. **Hedef uygulama `self-contained` yayımlanır.** Sandbox temiz bir Windows'tur, .NET çalışma zamanı yoktur. AegisTargetWin
>    çalışma zamanını içeren taşınabilir bir klasör olarak derlenir; bu aynı zamanda `REINSTALL` = klasörü yeniden kopyalamak.

---

## 0. Bu Planı Nasıl Kullanmalı

### 0.1 Genel bakış

**13 faz (W0 – W12), 3 kilometre taşı.** Motor, oracle'lar, kanıt deposu ve rapor Android'de olduğu gibi kullanılır;
Windows'a özgü kod `drivers/windows/`, `static/windows_pe.py` ve `drivers/rpc/` altındadır. Motor değişikliği yalnızca
W2'de yapılır; sonraki fazlarda motor değişikliği gerekirse bu bir W2 kaçağıdır ve ADR ile kaydedilir.

| Kilometre taşı | Fazlar | Sonuç | Tahmini süre* |
|---|---|---|---|
| **M0 — Hazırlık** | W0–W2 | Sürücü ayrı süreçte çalışabiliyor; motor platformdan bağımsız | 2–3 hafta |
| **M1 — Windows (izolasyonsuz) → v1.1** | W3–W8 | AegisTargetWin, Windows sürücüsü, çökme/donma/sızıntı, PE statik analizi | 5–6 hafta |
| **M2 — İzolasyon ve ağ → v2.0** | W9–W12 | Sandbox ve Hyper-V ajanı, Windows ağ yakalama, sürüm | 4–5 hafta |

\* Tek geliştirici + Claude; kaba tahmin, taahhüt değil.

### 0.2 Doküman 3 ile eşleme

| Windows fazı (bu doküman) | Tam proje fazı (Doküman 3) |
|---|---|
| W0 | — (plan, araştırma, ADR 0011) |
| W1, W2 | Faz 15 |
| W3–W8 | Faz 16 → v1.1 |
| W9–W12 | Faz 17 → v2.0 |

### 0.3 Bağımlılık grafiği

```text
W0 ─► W1 (RPC) ─► W2 (platform bağımsızlığı) ─► W4 (sürücü: süreç + UI) ─► W5 (çökme/donma) ─► W6 (telemetri/gizlilik) ─► W8 (kabul, v1.1)
                                    W3 (AegisTargetWin) ─┘                                  W7 (PE statik) ─┘
W8 ─► W9 (ajan + Sandbox) ─► W10 (Hyper-V) ─► W11 (Windows ağı) ─► W12 (v2.0)
```

W3 (hedef uygulama) W1'den bağımsızdır; Android'deki gibi **hedef araçtan önce hazır olsun** diye W4'ten önce biter.
W7 (PE statik) yalnızca W2'ye bağlıdır, W4–W6 ile paralel yürüyebilir.

### 0.4 Her faz için "Tamamlandı" tanımı

Doküman 3 §0.3 ve Android'de uygulanan kurallar aynen geçerli:

- Faz bir PR'dır; açıklaması Türkçe; kabul ölçütleri ve tohumlar **koşudan önce** yazılır, başarısız turlar da kayda geçer.
- `ruff`, `mypy`, `lint-imports`, birim testleri Linux ve Windows'ta yeşil.
- Yeni davranışın Fake sürücüde testi var (K10). Yeni `rule_id` `severity_rules.yaml`'da ve rapor şablonunda.
- Cihazda (burada: Windows masaüstünde) değiştirilen her ayar guard'lıdır ve teardown sonrası özgün hâline döner (K5).
- `docs/yapilanlar.md`, CHANGELOG ve gerekiyorsa ADR güncel.

### 0.5 Test stratejisi

| Test | Nerede | Not |
|---|---|---|
| Birim + entegrasyon (Fake, RPC) | Yerel + GitHub (Linux, Windows) | Hafif |
| Windows sürücüsü, AegisTargetWin, tespit matrisi (`isolation: none`) | GitHub `windows-latest` | Makine her işte sıfırdan gelir; izolasyonsuz mod orada güvenlidir |
| PE statik analizi | Yerel + GitHub (Linux, Windows) | Cihaz gerekmez |
| Windows Sandbox, Hyper-V (W9–W10) ve izolasyonlu kabul (W12) | **Karar bekliyor** | GitHub'ın standart makinelerinde iç içe sanallaştırma yok |

Sandbox ve Hyper-V testleri için seçenekler (W9'a gelince karar verilecek):

| Seçenek | Artı | Eksi |
|---|---|---|
| Geliştirme bilgisayarı, elle başlatılan kısa koşular | Ücretsiz; Windows 11 Pro'da Sandbox ve Hyper-V var | Bilgisayarı meşgul eder; Sandbox özelliğini açmak yönetici yetkisi ve yeniden başlatma ister |
| GitHub'ın büyük (ücretli) makineleri | Bilgisayar boş kalır | Ücretli; Windows'ta iç içe sanallaştırma desteği ayrıca doğrulanmalı |
| Bilgisayarda kendi barındırılan GitHub koşucusu | İş akışları aynı kalır | Yine bilgisayar meşgul olur; açık depoda güvenlik riski (dışarıdan PR'lar kod çalıştırabilir) |

### 0.6 Windows'a özgü altın kurallar

Doküman 3 §0.4'teki K1–K10'a ek olarak:

| # | Kural | Neden |
|---|---|---|
| W-K1 | Hedef uygulama ana sistemde yalnızca `isolation: none` + açık onayla çalışır | TDD-1 §19: hedef ikili host'ta asla izinsiz çalıştırılmaz |
| W-K2 | Kayıt defteri, ortam ve sistem ayarı değişiklikleri guard'lıdır; teardown öncesi/sonrası karşılaştırılır | K5'in Windows karşılığı |
| W-K3 | UIA, Win32 ve COM çağrıları yalnızca `drivers/windows/` altındaki adaptörlerde | K9; `comtypes`/`pywin32` başka yerde import edilmez (`lint-imports`) |
| W-K4 | Yönetici yetkisi isteyen her parça yetki yokken çalışmayı durdurmaz; devre dışı kalır ve rapora sınırlama yazar | Kullanıcıların çoğu aracı yönetici olarak çalıştırmaz |
| W-K5 | RPC ajanı yalnızca loopback'te ya da Sandbox/VM'nin sanal ağ arayüzünde dinler, her koşuda yeni token ister | TDD-1 §19 |

---

## M0 — HAZIRLIK

### W-Faz 0 — Plan, Araştırma ve Mimari Kararı

**Görevler:**
- [x] Bu doküman; `docs/sonraki-platformlar.md` güncellemesi.
- [x] GitHub `windows-latest` üzerinde UIA, girdi, ekran görüntüsü ve sanallaştırma denemesi (sonuçlar yukarıda).
- [x] ADR 0011: Windows ajan mimarisi, izolasyon modları, UIA katmanı.

**Kabul kriterleri:**
- Plan ve ADR inceleme sonrası birleşti.

---

### W-Faz 1 — Sürücü RPC Protokolü ve Ajan

**Amaç:** Herhangi bir `BaseDriver`'ı ayrı bir süreçte ya da makinede çalıştırabilmek (TDD-1 §12.3.1).

**Görevler:**
- [ ] `drivers/rpc/protocol.py`: JSON-RPC 2.0 mesaj modelleri; her `BaseDriver` metodu için istek/yanıt; hata kodları ↔
      `AegisError` alt sınıfları; sürüm el sıkışması (`protocol_version`, `SCHEMA_VERSION`, araç sürümü).
- [ ] `drivers/rpc/server.py`: bir `BaseDriver`'ı TCP üzerinden sunar; token doğrulama (sabit zamanlı karşılaştırma);
      tek istemci; çağrı zaman aşımı; ileti boyutu sınırı.
- [ ] `drivers/rpc/client.py`: `RpcDriverClient(BaseDriver)`; yeniden bağlanma; kopan bağlantı → `DeviceUnavailable`.
- [ ] Büyük dosyalar (ekran görüntüsü, kanıt, depolama taraması) RPC içinde değil **paylaşılan klasör** üzerinden;
      RPC yalnızca göreli yolu döner. Yol geçişi denetlenir.
- [ ] `aegis agent serve --driver fake|android --host 127.0.0.1 --port 0 --token-file x --share-dir y`;
      seçilen port dosyaya yazılır.
- [ ] `aegis run --driver-endpoint host:port --token-file x`: motor uzak sürücüye bağlanır.
- [ ] Sürücü sözleşme testleri ve motor entegrasyon testleri ikinci kez, Fake sürücü RPC arkasındayken koşar.

**Kabul kriterleri:**
- Fake sürücü RPC üzerinden bütün motor entegrasyon testlerini geçiyor; aynı tohumla `events.jsonl` doğrudan çağrıyla
  bayt bayt aynı (determinizm).
- Bağlantı koşu ortasında koparılınca motor `DeviceUnavailable` → kurtarma → başarısızsa düzgün teardown + rapor.
- Yanlış token, eski protokol sürümü ve boyut sınırını aşan ileti reddediliyor (negatif testler).
- Android sürücüsü RPC arkasında bir cihaz turunu geçiyor (GitHub, Linux emülatörü): uzak sürücü yolunun gerçek bir
  sürücüyle de çalıştığının kanıtı.

---

### W-Faz 2 — Platform Bağımsızlığı Denetimi

**Amaç:** Windows sürücüsü eklenirken motorda değişiklik gerekmesin. Bu bir **temizlik** fazıdır.

**Görevler:**
- [ ] `engine/`, `oracles/` (platforma özel adlandırılmış olanlar hariç), `reporting/` ve `evidence/` içinde Android'e özgü
      kavram araması (`adb`, `logcat`, `Activity`, `APK`, paket adı varsayımları). Bulunanlar yeteneklere,
      sürücü metadata'sına ya da platforma özel adlandırılmış modüllere taşınır.
- [ ] `scripts/check_platform_neutral.py`: CI'da yasaklı kavram listesiyle denetim (izinli istisnalar dosyada, gerekçeli).
- [ ] Rapor ve konsol metinleri platformdan bağımsız ("uygulama kimliği", "yapı dosyası"); Android'e özgü bölümler
      yalnızca ilgili veri varsa görünür.
- [ ] `core/config.py`: `platform.windows` bölümü (iskelet: `isolation`, `ui` sınırları, `back_strategy`, `app_data_paths`);
      ayar referansı yeniden üretilir.
- [ ] `aegis run --platform windows --artifact <exe | klasör>` seçimi; artifact türü (tek `.exe`, taşınabilir klasör).
- [ ] `config.schema.json` ve gerekiyorsa `report` şeması; şema değişikliği ADR'si.

**Kabul kriterleri:**
- Denetim betiği CI'da sıfır bulguyla geçiyor.
- Android tam cihaz turu ve tespit matrisi değişmedi (GitHub, v1.0 ile aynı ölçüt).
- Fake sürücüyle `--platform windows` benzeri bir yetenek kümesi (ROTATE, DEEP_LINK, COMPONENT_LAUNCH yok; HANDLE_METRICS var)
  motor entegrasyon testlerini geçiyor: motor eksik yetenekte doğru davranıyor.

---

## M1 — WINDOWS (İZOLASYONSUZ) → v1.1

### W-Faz 3 — AegisTargetWin

**Amaç:** Bilinen hataları olan Windows test uygulaması; araçtan önce hazır.

**Görevler:**
- [ ] `test-targets/windows/AegisTargetWin`: .NET 10 WinForms, `self-contained` taşınabilir klasör (`win-x64`).
- [ ] Giriş ekranı (Android'deki gibi demo hesap) ve birkaç ekranlık gezinme (liste, form, ayarlar).
- [ ] Bilinen hatalar (`expected_findings_win.yaml`, Ek A):
      - **WT01** uzun girdide yakalanmamış istisna (çökme, .NET Runtime 1026).
      - **WT02** erişim ihlali (P/Invoke ile, `0xC0000005`).
      - **WT03** donma düğmesi (UI thread'inde uzun bekleme → "Yanıt vermiyor").
      - **WT04** GDI/handle sızıntısı (her tıklamada kapatılmayan `Font`/`Brush`).
      - **WT05** parolanın `%APPDATA%`'ya düz metin yazılması.
      - **WT06** parolanın `OutputDebugString` ile günlüğe yazılması.
      - **WT07** gömülü sahte API anahtarı (statik).
      - **WT08** ASLR kapalı derleme seçeneği (statik; `DYNAMIC_BASE` biti derleme sonrası kapatılır).
      - **WT09** düz HTTP ile parola gönderimi (ağ, W11).
- [ ] Negatif kontrol: DPAPI ile korunan ikinci bir sır (bulunmamalı).
- [ ] CI: `windows-latest`'te derleme, artifact olarak yükleme; sürüm numarası ve `--fix` benzeri hatası düzeltilmiş
      derleme seçeneği (replay/diff için).

**Kabul kriterleri:**
- Her hata elle (ya da küçük bir betikle) tetiklendiğinde beklenen Windows sinyalini üretiyor: çıkış kodu, Event Log
  kaydı, `IsHungAppWindow`, artan GDI sayacı, dosya içeriği, `DBWIN` çıktısı.
- Negatif kontrol hiçbir kanalda düz metin bırakmıyor.

---

### W-Faz 4 — Windows Sürücüsü: Süreç, UI ve Aksiyonlar

**Amaç:** Keşif ve fuzz'ın Windows'ta çalışması (TDD-1 §12.3.3).

**Görevler:**
- [ ] `drivers/windows/uia.py`: comtypes ile UI Automation; önbellekli ağaç okuma; `ControlType` → `ElementType`;
      `AutomationId` → `resource_id`, `Name` → `content_desc`/`text`; derinlik, öğe ve **zaman** sınırları (aşılırsa kısmi
      ağaç + teknik olay).
- [ ] `drivers/windows/process.py`: taşınabilir klasörü çalışma dizinine kopyalama, başlatma (argümanlar, çalışma dizini),
      süreç ağacı ve **pencere sahibi süreç** takibi (başlatıcı süreçler), psutil canlılık, çıkış kodu.
- [ ] `drivers/windows/input.py`: `SendInput` ile tıklama, sürükleme, tuş; INPUT_TEXT önce ValuePattern, yoksa kaçışlı
      klavye girdisi; CLEAR_TEXT; RAPID_TAP (`SendInput` döngüsü + gerçekleşen aralıklar `achieved`'e).
- [ ] Aksiyon eşleme: TAP (Invoke pattern tercih, yoksa tıklama), SCROLL (ScrollPattern / tekerlek), KEY, BACK
      (yapılandırılabilir: `Esc`, modal diyalogda İptal/Kapat, ana pencerede no-op), BACKGROUND/FOREGROUND
      (simge durumuna küçültme/geri yükleme).
- [ ] Ekran görüntüsü: hedef pencerenin alanı (kanıt deposuna PNG).
- [ ] Sıfırlama: RESTART, CLEAR_DATA (yapılandırılmış AppData yollarını silme), REINSTALL (klasörü yeniden kopyalama).
- [ ] `isolation: none`: açık onay bayrağı (`--allow-unisolated`) + preflight uyarısı; onaysız çalışmaz (W-K1).
- [ ] Windows CI işi: sürücü sözleşme testleri ve AegisTargetWin üzerinde cihaz testleri (`pytest -m windows`).

**Kabul kriterleri:**
- Sürücü sözleşme testleri `windows-latest`'te geçiyor.
- Kısa bir keşif koşusu AegisTargetWin'in ekranlarının ≥ %80'ine ulaşıyor (giriş akışıyla).
- Motor kodunda değişiklik gerekmedi.
- Teardown sonrası çalışma dizini, kopyalanan klasör ve açılan pencereler temizlendi.

---

### W-Faz 5 — Çökme, Donma ve Çıkış Nedeni

**Amaç:** Windows'un çökme ve donma sinyallerini bulguya çevirmek (TDD-1 §12.3.4).

**Görevler:**
- [ ] Çıkış kodu ve NTSTATUS çözümleme (`0xC0000005`, `0xC0000409`, `0xE0434352` .NET istisnası…) → EXIT_REASON.
- [ ] Event Log, Application kanalı: 1000 (Application Error), 1026 (.NET Runtime, yığın izi), 1002 (Application Hang);
      koşu başındaki kayıt numarasından sonrası okunur.
- [ ] WER LocalDumps: guard'lı kayıt defteri anahtarı, döküm klasörü izleme; yönetici yoksa devre dışı + sınırlama (W-K4).
- [ ] Donma: `IsHungAppWindow` + `SendMessageTimeout(WM_NULL)` → ANR karşılığı; "Yanıt vermiyor" başlık eki ve WER
      "çalışmayı durdurdu" penceresi sistem diyaloğu olarak tanınır, kapatılır.
- [ ] Parmak izi: .NET yığın izi ve native "hatalı modül + ofset" normalizasyonu; gerekiyorsa `FINGERPRINT_VERSION` ADR'si.
- [ ] UAC: `requireAdministrator` isteyen uygulama için preflight uyarısı (bloklayıcı diyalog otomasyonla geçilmez).

**Kabul kriterleri:**
- WT01, WT02, WT03 hedefli testlerde bulunuyor; aynı çökmenin tekrarları tek bulguda birleşiyor.
- Teardown sonrası LocalDumps anahtarı yok (ya da özgün değerinde).

---

### W-Faz 6 — Telemetri, Sızıntı ve Gizlilik

**Görevler:**
- [ ] Telemetri: Private Bytes, RSS, handle sayısı, GDI ve USER nesneleri (`GetGuiResources`), thread sayısı, CPU.
- [ ] `PERF-HANDLE-001` (handle/GDI sürekli artış) ve mevcut `PERF-MEM-001`'in Windows ölçüleriyle çalışması.
- [ ] Canary kanalları: `%APPDATA%`, `%LOCALAPPDATA%`, uygulama klasörü (APP_STORAGE_READ, koşu sonunda ve periyodik),
      Event Log, `OutputDebugString` (`DBWIN_BUFFER` yakalayıcı, oturum içi).
- [ ] Gizlilik oracle'larının (`PRIV-LOG-001`, `PRIV-STORE-001`) Windows kanallarıyla çalışması.

**Kabul kriterleri:**
- WT04, WT05, WT06 bulunuyor; negatif kontrol (DPAPI) bulgu üretmiyor.

---

### W-Faz 7 — PE Statik Analizi

**Amaç:** `aegis static --artifact x.exe` (TDD-1 §13.3); cihaz gerekmez, Linux'ta da çalışır.

**Görevler:**
- [ ] `static/windows_pe.py`: `pefile` ile `STATIC-WIN-001`…`010`; .NET tespiti ve `DebuggableAttribute` (`dnfile`).
- [ ] String çıkarma (ASCII + UTF-16LE) → mevcut sır tarayıcı (`STATIC-SECRET-*`), değer maskeli.
- [ ] Taşınabilir klasörde ana `.exe` ve uygulamanın kendi DLL'leri; çalışma zamanı DLL'leri (self-contained .NET)
      ayrı sayılır, gürültü yapmaz.
- [ ] SARIF konumları; `aegis run` (Windows) için STATIC fazı ve ipuçları.
- [ ] Bilinen bayraklı/bayraksız test ikilileri (AegisTargetWin'in iki derlemesi + küçük native örnekler).
- [ ] Güvenli dosya sınırları (boyut, bölüm sayısı, bozuk PE).

**Kabul kriterleri:**
- Kurallar test ikililerinde doğru (yanlış pozitif yok); WT07, WT08 bulunuyor.
- Linux ve Windows'ta aynı sonuç.

---

### W-Faz 8 — Windows Kabulü → **v1.1.0**

**Görevler:**
- [ ] Tam tespit matrisi (`expected_findings_win.yaml`): `windows-latest`'te 3 tohum × standard mod.
- [ ] Stres modunun Windows karşılıkları (simge durumuna küçültme döngüsü, hızlı tıklama, yeniden başlatma).
- [ ] Replay, minimizasyon ve `aegis diff`'in Windows koşularıyla çalışması (`--fix` derlemesiyle).
- [ ] Belgeler: Windows hızlı başlangıç, `isolation: none` uyarısı, bilinen sınırlar.
- [ ] Sürüm `v1.1.0` (Windows, izolasyonsuz).

**Kabul kriterleri:**
- Tespit matrisi WT01–WT08 ≥ %80, 3 tohumun 2'sinde; negatif kontrol temiz.
- Android tespit matrisi ve cihaz turu değişmedi.

---

## M2 — İZOLASYON VE AĞ → v2.0

### W-Faz 9 — Ajan Paketleme ve Windows Sandbox

**Görevler:**
- [ ] `drivers/windows/agent_main.py`: Sandbox/VM içinde `aegis agent serve --driver windows`.
- [ ] Ajan paketi `aegis-agent-win.zip`: gömülü Python dağıtımı + bağımlılıklar; CI'da üretilir; sürüm el sıkışması.
- [ ] `drivers/windows/sandbox.py`: `wsb start` (ağ, paylaşılan klasörler: ajan, hedef, çıktı), `wsb exec` ile ajanı
      kullanıcı oturumunda başlatma, `wsb ip`, hazır bekleme, `wsb stop`; `wsb` yoksa `.wsb` + `LogonCommand` yolu.
- [ ] Token ve kanıtlar paylaşılan klasör üzerinden; host Sandbox'a yalnızca ajan portundan bağlanır.
- [ ] RESET_SNAPSHOT yok; RESET_REINSTALL = Sandbox'ı kapatıp yeniden açmak (yavaş, stres fazında sınırlı).
- [ ] Belgeler: Sandbox gereksinimleri (Pro/Enterprise/Education, sanallaştırma), özelliğin açılması.

**Kabul kriterleri:**
- Sandbox açılış + ajan hazır < 60 sn.
- Sandbox modunda kısa bir koşu raporu üretiyor; host'ta hedef uygulamanın hiçbir süreci çalışmadı.

---

### W-Faz 10 — Hyper-V Modu

**Görevler:**
- [ ] VM başlatma/durdurma, checkpoint'e dönme (`Restore-VMSnapshot`), RESET_SNAPSHOT yeteneği.
- [ ] Ajanın VM'e kurulumu ve VM imajı hazırlama belgesi; ağ yapılandırması.
- [ ] Guard: VM durumu koşudan önceki checkpoint'e döner.

**Kabul kriterleri:**
- Checkpoint'e dönüşle sıfırlama çalışıyor; stres fazında RESET_SNAPSHOT kullanılıyor.

**Not:** En pahalı kurulum bu fazda. Kabul ölçütleri v2.0 kabulüne bağlı değildir (Android'deki A13.4 gibi); süre
yetmezse v2.x'e kalabilir.

---

### W-Faz 11 — Windows Ağı

**Görevler:**
- [ ] mitmproxy `local` modu (WinDivert) ile yalnızca hedef sürecin trafiği; yönetici yoksa devre dışı (W-K4).
- [ ] Sandbox/VM içinde WinINET proxy + mitmproxy CA'sı yalnızca **Sandbox'ın** kullanıcı kök deposuna.
- [ ] Host'un sertifika deposu ve kayıt defteri koşudan önce/sonra aynı (otomatik karşılaştırma betiği).
- [ ] Mevcut ağ oracle'larının (`NET-CLEAR-*`, `NET-5XX-*`…) Windows akışlarıyla çalışması.

**Kabul kriterleri:**
- WT09 bulunuyor.
- Host'un sertifika deposu ve kayıt defteri değişmedi (betik çıktısı PR'da).

---

### W-Faz 12 — Sürüm **v2.0.0**

**Görevler:**
- [ ] İzolasyonlu tespit matrisi; Sandbox modunda sonuç izolasyonsuz moddakiyle aynı (± 1 madde).
- [ ] Belgeler: Windows gereksinimleri, Sandbox ve Hyper-V kurulumu, sorun giderme.
- [ ] CHANGELOG, sürüm `v2.0.0`, ajan paketi ve AegisTargetWin sürüm sayfasında.

**Kabul kriterleri:**
- Sandbox modunda AegisTargetWin tespit matrisi izolasyonsuz moddakiyle aynı (± 1 madde).
- Sandbox açılış + ajan hazır < 60 sn.
- Android ve Windows (izolasyonsuz) matrisleri değişmedi.

---

## Ek A — AegisTargetWin Hata Takvimi

| Hata | Kanal | Eklendiği faz | Doğrulandığı faz |
|---|---|---|---|
| WT01 uzun girdide istisna | Çıkış kodu, Event Log 1026 | W3 | W5 |
| WT02 erişim ihlali | NTSTATUS `0xC0000005`, Event Log 1000, döküm | W3 | W5 |
| WT03 donma | `IsHungAppWindow`, Event Log 1002 | W3 | W5 |
| WT04 GDI/handle sızıntısı | `GetGuiResources`, handle sayısı | W3 | W6 |
| WT05 `%APPDATA%`'da düz parola | Depolama taraması | W3 | W6 |
| WT06 `OutputDebugString`'de parola | `DBWIN_BUFFER` | W3 | W6 |
| WT07 gömülü sahte API anahtarı | PE string'leri | W3 | W7 |
| WT08 ASLR kapalı | PE başlığı | W3 | W7 |
| WT09 düz HTTP ile parola | Ağ | W3 | W11 |
| Negatif: DPAPI ile korunan sır | Bütün kanallar | W3 | W6 |

## Ek B — Riskler

| # | Risk | Etki | Azaltma |
|---|---|---|---|
| WR1 | UIA ağacı büyük uygulamalarda (WPF DataGrid, Electron) yavaş | Keşif hızı düşer | Önbellekli okuma, derinlik/öğe/zaman sınırları; Electron için Chromium erişilebilirlik notu |
| WR2 | GitHub'ın Windows makinelerinde iç içe sanallaştırma yok | Sandbox/Hyper-V testleri CI'da koşmaz | §0.5'teki seçenekler; W9'da karar |
| WR3 | Yönetici yetkisi isteyen parçalar (LocalDumps, WinDivert) | İzolasyonsuz modda bazı sinyaller eksik | W-K4: devre dışı + rapor sınırlaması; Sandbox içinde ajan yönetici |
| WR4 | Başlatıcı süreçler, tek örnek uygulamalar | Yanlış süreç izlenir | Pencere sahibi süreç + süreç ağacı takibi (W4) |
| WR5 | Windows Server (CI) ile Windows 11 (kullanıcı) farkları | CI'da geçen, kullanıcıda kalabilir | Sürücü testlerinin bir kısmı geliştirme bilgisayarında elle (kısa) koşulur; farklar ADR'ye |
| WR6 | `wsb` CLI'ın belgeleri tutarsız (iki farklı `exec` sözdizimi) | Sandbox başlatma kırılgan | Sürüm denetimi (`wsb --version`), `.wsb` yedek yolu |
