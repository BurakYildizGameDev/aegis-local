# AegisLocal — Faz Faz Geliştirme Planı (Windows Sürümü)

| Alan | Değer |
|---|---|
| **Doküman** | 5 — Windows yol haritası |
| **Sürüm** | 1.1 (destek matrisi eklendi) |
| **Tarih** | 15 Aralık 2026 |
| **Dayandığı tasarım** | Doküman 1: Tam proje TDD (atıflar "TDD-1 §12.3" biçimindedir); Doküman 3, Faz 15–17 |
| **Hedef** | Windows v2.0: Windows masaüstü uygulamaları için statik analiz + keşif + fuzz + stres + çökme/donma/sızıntı + gizlilik + Windows'a özgü saldırı yüzeyi + ağ; izolasyonlu çalışma |
| **Teslim biçimi** | Her faz = bir PR (`phase/wN-...` dalı → `main`) |
| **Önceki sürüm** | Android v1.0.0 (Doküman 4, A0–A16) |

> **Araştırma ve ölçüm notları (15 Aralık 2026).** TDD-1 §12.3 ve Doküman 3'teki Windows varsayımları güncel sürümlerle
> ve GitHub'daki dört denemeyle karşılaştırıldı (ölçümler Ek D'de). Değişenler (gerekçeler ADR 0011'de):
> 1. **UIA katmanı pywinauto değil, doğrudan UI Automation (comtypes).** pywinauto'nun son sürümü 0.6.9 (Ocak 2025);
>    comtypes etkin (1.5.0, Kasım 2026). Önbellekli tek çağrıyla bütün ağaç okunuyor (Notepad: 15–56 ms).
> 2. **GitHub'ın üç Windows makinesinde masaüstü testleri çalışıyor:** `windows-2022` (Server 2022), `windows-2025`
>    (Server 2025) ve `windows-11-arm` (Windows 11 Enterprise 25H2, ARM64). Üçünde de etkileşimli oturum, UIA ağacı,
>    ValuePattern, klavye/fare girdisi, ekran görüntüsü ve `IsHungAppWindow` denendi.
> 3. **GitHub'ın standart makinelerinde iç içe sanallaştırma yok** (üçünde de SLAT kapalı). Windows Sandbox ve Hyper-V
>    testleri orada koşamaz (§0.7, K-1).
> 4. **GitHub'da x64 Windows 10 ya da Windows 11 istemci makinesi yok.** İstemci Windows'u yalnızca ARM64'te var (K-2).
> 5. **Windows Sandbox'ın komut satırı aracı (`wsb`)** Windows 11 24H2'den beri var; `.wsb` + `LogonCommand` yedek yol.
>    Sandbox Home sürümünde yok, ARM64'te (22H2+) var.
> 6. **Kullanıcıların bir kısmında Sandbox/Hyper-V olmayacak** (Home). Bunlar için yeni bir mod: **uzak ajan**
>    (`isolation: remote`). Ajan kullanıcının kendi sanal makinesinde (VirtualBox, VMware, Hyper-V) ya da ayrı bir
>    bilgisayarda çalışır; motor ona ağdan bağlanır.
> 7. **Uygulama başlatıcıları.** Windows 11'in yeni Notepad'i gibi uygulamalarda başlatılan süreç pencereyi açan süreç
>    olmayabilir; paketli (MSIX) uygulamalar dosya yoluyla değil uygulama kimliğiyle (AUMID) başlar. Sürücü hedefi
>    pencere sahibi süreç ve süreç ağacıyla izler.
> 8. **Yönetici yetkisi isteyen parçalar:** WER LocalDumps (`HKLM`), mitmproxy `local` modu (WinDivert). Ayrıca UIPI:
>    yönetici olarak çalışan bir hedefe, yönetici olmayan araç girdi gönderemez.
> 9. **Smart App Control** imzasız ve tanınmayan uygulamaları engelliyor; uygulama başına istisna tanımlanamıyor (K-3).
> 10. **ARM64'te ağ yakalama:** `mitmproxy-rs`'nin yalnızca `win_amd64` paketi var. ARM64'te ağ yakalama ancak x64 Python
>     ile (emülasyonda) ya da hiç çalışmayabilir; W13'te ölçülecek.
> 11. **Windows sürüm tespiti** kayıt defterindeki ürün adından yapılamaz: `windows-11-arm`'da ürün adı "Windows 10
>     Enterprise" yazıyor. Build numarası kullanılır (22000+ = Windows 11).

---

## 0. Bu Planı Nasıl Kullanmalı

### 0.1 Genel bakış

**15 faz (W0 – W14), 3 kilometre taşı.** Motor, oracle'lar, kanıt deposu ve rapor Android'deki gibi kullanılır;
Windows'a özgü kod `drivers/windows/`, `static/windows_*.py` ve `drivers/rpc/` altındadır. Motor değişikliği yalnızca
W2'de yapılır; sonraki fazlarda motor değişikliği gerekirse bu bir W2 kaçağıdır ve ADR ile kaydedilir.

| Kilometre taşı | Fazlar | Sonuç | Tahmini süre* |
|---|---|---|---|
| **M0 — Hazırlık** | W0–W2 | Sürücü ayrı süreçte/makinede çalışabiliyor; motor platformdan bağımsız | 2–3 hafta |
| **M1 — Windows çekirdeği → v1.1** | W3–W10 | Test uygulamaları, sürücü, çökme/donma/sızıntı, statik analiz, Windows saldırı yüzeyi, uygulama türleri, gerçek uygulama turu; izolasyonsuz ve uzak ajan modları | 7–9 hafta |
| **M2 — İzolasyon, kurulum ve ağ → v2.0** | W11–W14 | Sandbox ve Hyper-V, kurucuların izole kurulumu, Windows ağı, sürüm | 4–6 hafta |

\* Tek geliştirici + Claude; kaba tahmin, taahhüt değil.

### 0.2 Doküman 3 ile eşleme

| Windows fazı (bu doküman) | Tam proje fazı (Doküman 3) |
|---|---|
| W0 | — (plan, destek matrisi, ADR 0011) |
| W1, W2 | Faz 15 |
| W3–W10 | Faz 16 → v1.1 (W8, W9, W9b ve uzak ajan Doküman 3'te yoktu) |
| W11–W14 | Faz 17 → v2.0 |

### 0.3 Bağımlılık grafiği

```text
W0 ─► W1 (RPC, uzak ajan) ─► W2 (platform bağımsızlığı) ─► W4 (sürücü) ─► W5 (çökme/donma) ─► W6 (telemetri/gizlilik) ─► W8 (saldırı yüzeyi, stres) ─► W9 (uygulama türleri, gerçek uygulamalar) ─► W9b (kapsam, JAB) ─► W10 (v1.1)
                                   W3 (test uygulamaları) ─┘                        W7 (statik analiz) ─┘
W10 ─► W11 (ajan paketi, Sandbox, kurucular) ─► W12 (Hyper-V, VM sıfırlama) ─► W13 (Windows ağı) ─► W14 (v2.0)
```

W3 W1'den bağımsızdır; Android'deki gibi **hedef araçtan önce hazır olsun** diye W4'ten önce biter. W7 yalnızca W2'ye
bağlıdır, W4–W6 ile paralel yürüyebilir.

### 0.4 Her faz için "Tamamlandı" tanımı

Doküman 3 §0.3 ve Android'de uygulanan kurallar aynen geçerli:

- Faz bir PR'dır; açıklaması Türkçe; kabul ölçütleri ve tohumlar **koşudan önce** yazılır, başarısız turlar da kayda geçer.
- `ruff`, `mypy`, `lint-imports`, birim testleri Linux ve Windows'ta yeşil.
- Yeni davranışın Fake sürücüde testi var (K10). Yeni `rule_id` `severity_rules.yaml`'da ve rapor şablonunda.
- Windows'ta değiştirilen her ayar guard'lıdır ve teardown sonrası özgün hâline döner (K5, W-K2).
- Destek matrisi (§1) ve işlev matrisi (§2) fazın sonucuna göre güncellenir: "planlandı" → "test edildi" ya da
  "en iyi çabayla", ölçülen sınırlarla.
- `docs/yapilanlar.md`, CHANGELOG ve gerekiyorsa ADR güncel.

### 0.5 Test stratejisi

| Test | Nerede | Ne zaman |
|---|---|---|
| Birim + entegrasyon (Fake, RPC) | Yerel + GitHub (Linux, Windows) | Her push |
| PE/.NET/MSIX statik analizi | Yerel + GitHub (Linux, Windows) | Her push |
| Windows sürücüsü, test uygulamaları, tespit matrisi (`isolation: none`) | GitHub `windows-2025` | PR'da |
| Aynısı, uyumluluk | GitHub `windows-2022` ve `windows-11-arm` | PR'da etiketle ya da elle; sürüm öncesi zorunlu |
| Gerçek uygulama turu | GitHub `windows-2025` (+ `windows-11-arm`'da paketli uygulamalar) | W9 ve sürüm öncesi |
| x64 Windows 11 / Windows 10 istemci | Otomatik test yok (K-2 kararı: yalnız CI) | — |
| Windows Sandbox, Hyper-V, izolasyonlu kabul | GitHub'ın tek kullanımlık Windows makineleri (K-1 kararı); Windows Sandbox ertelendi | W11, W12, W14 |

GitHub makineleri her işte sıfırdan gelir ve iş bitince silinir; izolasyonsuz mod orada güvenlidir ve geliştirme
bilgisayarına hiçbir şey olmaz.

### 0.6 Windows'a özgü altın kurallar

Doküman 3 §0.4'teki K1–K10'a ek olarak:

| # | Kural | Neden |
|---|---|---|
| W-K1 | Hedef uygulama ana sistemde yalnızca `isolation: none` + açık onayla çalışır; kurucular (MSI, MSIX, setup.exe) ana sistemde **hiç** çalıştırılmaz | TDD-1 §19 |
| W-K2 | Kayıt defteri, ortam, güç ve sistem ayarı değişiklikleri guard'lıdır; teardown öncesi/sonrası karşılaştırılır | K5'in Windows karşılığı |
| W-K3 | UIA, Win32 ve COM çağrıları yalnızca `drivers/windows/` altındaki adaptörlerde | K9; `comtypes`/`pywin32` başka yerde import edilmez (`lint-imports`) |
| W-K4 | Yönetici yetkisi isteyen her parça yetki yokken koşuyu durdurmaz; devre dışı kalır ve rapora sınırlama yazar | Kullanıcıların çoğu aracı yönetici olarak çalıştırmaz |
| W-K5 | RPC ajanı yalnızca loopback'te, Sandbox/VM'nin sanal ağında ya da kullanıcının açıkça verdiği adreste dinler; her koşuda yeni token | TDD-1 §19 |
| W-K6 | Sürüm, dil ve mimari varsayımı yok: Windows sürümü build numarasından, düğme adları yapılandırılabilir listelerden, mimari süreçten okunur | Windows çeşitliliği (§1) |
| W-K7 | `CLEAR_DATA` yalnızca yapılandırmada açıkça verilen yolları siler; kurulu bir uygulamada (kopyalanmamış) silme ayrıca onay ister | Kullanıcının gerçek verisini silmemek |

### 0.7 Karar bekleyen konular

| # | Konu | Ne zamana | Seçenekler |
|---|---|---|---|
| K-1 | Sandbox ve Hyper-V testleri nerede koşacak | W11 | Geliştirme bilgisayarında kısa ve seyrek koşular (Sandbox özelliği bir kez açılır); GitHub'ın ücretli büyük makineleri (Windows'ta iç içe sanallaştırma desteği doğrulanmalı); bilgisayarda kendi barındırılan koşucu (açık depoda güvenlik riski) |
| K-2 | x64 Windows 11 ve Windows 10 istemcide test | W10 | **Karar (2026-12-22):** bütün testler CI'da; geliştirme bilgisayarında koşu yapılmaz. x64 istemci Windows, CI'da makinesi olmadığı için ayrıca doğrulanmaz: istemci davranışı `windows-11-arm`, x64 davranışı `windows-2025` ve `windows-2022` ile sınanır; kalan fark bilinen sınır olarak yazılır |
| K-3 | Test uygulamalarının imzalanması | W3 | İmzasız bırakıp Smart App Control'ün kapalı olması gerektiğini belgelemek; ücretli kod imzalama (sertifika ya da bulut imzalama hizmeti) |
| K-4 | Gerçek uygulama turunun son listesi | W9 | Ek B'deki adaylar; lisans, boyut ve kararlılığa göre seçilir |

---

## 1. Destek Matrisi

### 1.1 Destek seviyeleri

| Seviye | Anlamı |
|---|---|
| **Test edildi** | Otomatik testlerle düzenli doğrulanıyor; yeri tabloda yazar |
| **En iyi çabayla** | Çalışması beklenir, düzenli test edilmez; hata raporları kabul edilir, `doctor` bilgi verir |
| **Desteklenmiyor** | Denenmedi; `doctor` uyarır, koşu engellenmez |
| **Çalışmaz** | Teknik olarak mümkün değil; araç açık bir mesajla durur |

Aşağıdaki tablolar **hedef** durumu gösterir; sütundaki faz bitene kadar her satır "planlandı"dır. Fazlar bittikçe
gerçek sonuçla güncellenir (§0.4).

### 1.2 Windows sürümleri

| Windows | Microsoft desteği | AegisLocal | Nerede test edilir |
|---|---|---|---|
| Windows 11 25H2, 26H2 (Home, Pro, Enterprise, Education) | Var (25H2 Home/Pro: Ekim 2027'ye kadar) | Test edildi | `windows-11-arm` (25H2 Enterprise, ARM64); x64: K-2 |
| Windows 11 26H1 | Var (yalnızca yeni cihazlarla gelir) | En iyi çabayla | — |
| Windows 11 24H2 | Home/Pro'da bitti (Ekim 2026); Enterprise/Education Ekim 2027'ye kadar | En iyi çabayla | Aynı çekirdek: `windows-2025` (build 26100) |
| Windows 11 23H2 ve öncesi | Bitti | Desteklenmiyor | — |
| Windows 10 22H2 | Yalnızca ESU ile (tüketici ESU Ekim 2027'ye uzatıldı) | En iyi çabayla | K-2; Windows 10 dönemi çekirdek: `windows-2022` (build 20348) |
| Windows 10 21H2 ve öncesi | Bitti | Desteklenmiyor | — |
| Windows 10/11 Enterprise LTSC 2021, 2024 | Var | En iyi çabayla | — (Store ve bazı paketli uygulamalar yok) |
| Windows Server 2025 | Var | Test edildi (izolasyonsuz, uzak ajan) | `windows-2025`, her PR |
| Windows Server 2022 | Var | Test edildi (izolasyonsuz, uzak ajan) | `windows-2022` |
| Windows Server 2019 ve öncesi | Kısmen | Desteklenmiyor | — |
| Windows 11 SE, S modu | — | Çalışmaz | Yalnızca Store uygulamaları çalışır; Python ve imzasız hedefler çalışmaz |
| Windows 7, 8.1 | Bitti | Çalışmaz | — |

### 1.3 Sürüm türleri ve izolasyon modları

| Sürüm türü | `none` (onaylı) | `remote` (uzak ajan) | `sandbox` | `hyperv` |
|---|---|---|---|---|
| Home | ✓ | ✓ (VirtualBox/VMware sanal makinesi ya da ayrı bilgisayar) | ✗ (Home'da yok) | ✗ (Home'da yok) |
| Pro, Pro Education | ✓ | ✓ | ✓ | ✓ |
| Enterprise, Education | ✓ | ✓ | ✓ | ✓ |
| Enterprise LTSC | ✓ | ✓ | En iyi çabayla | ✓ |
| Server | ✓ (CI) | ✓ | ✗ | ✓ (rol; fiziksel ya da iç içe sanallaştırmalı makinede) |

- `sandbox` ve `hyperv` ayrıca BIOS'ta sanallaştırma, en az 4 GB RAM ve 2 çekirdek ister; `doctor` denetler.
- `wsb` komutu Windows 11 24H2+ ile gelir; Windows 10'da ve eski Sandbox sürümlerinde `.wsb` yolu kullanılır.

### 1.4 İşlemci mimarisi

**Aracın çalıştığı makine:**

| Mimari | Durum | Not |
|---|---|---|
| x64 | Test edildi | `windows-2022`, `windows-2025` |
| ARM64 | Test edildi (ağ yakalama hariç) | `windows-11-arm`. Ağ yakalama: `mitmproxy-rs`'nin ARM64 paketi yok; W13'te x64 Python (emülasyon) denenecek |
| x86 (32 bit Windows) | Çalışmaz | Windows 11'de yok; Windows 10 32 bit desteklenmiyor |

**Test edilen uygulama:**

| İkili | Durum | Not |
|---|---|---|
| x64 | Test edildi | |
| x86 (32 bit, WOW64) | Test edildi | `STATIC-WIN-005` (SafeSEH) yalnızca bunlarda |
| ARM64 | Test edildi | `windows-11-arm` |
| x64 uygulama ARM64 Windows'ta (emülasyon) | En iyi çabayla | |
| ARM64EC / ARM64X | Statik analizde tanınır; dinamik en iyi çabayla | |
| .NET AnyCPU | Test edildi | |

### 1.5 Uygulama türleri

Aracın ekranı "görebilmesi" uygulamanın erişilebilirlik (UI Automation) desteğine bağlıdır.

| Uygulama türü | Ekran okuma | Not | Doğrulama |
|---|---|---|---|
| Win32 (C/C++ standart kontroller), MFC | İyi (W10: ölçüldü) | Özel çizilmiş kontroller görünmez. Adlı öğe %70–83, ekran başına medyan 30–34 öğe. Kapsam W9'da %45–60, W9b'de altı koşuda %60–75, W10'un ilk sekiz koşusunda %45–75. Tahmin edilen düğme ve pencere payı düzeltmelerinden sonra art arda iki turda on iki koşunun hepsi %60–75; iki koşu tam sınırda | AegisTargetNative (W3); Notepad++ (W9, W9b) |
| WinForms (.NET Framework 4.8, .NET 8+) | Kısmen (W9b: ağaç okunuyor, kapsam ölçütü her koşuda tutmuyor) | Adlı öğe %49–65, medyan 20–29 öğe. Kapsam W9'da %7–71, W9b'de altı koşuda %14–64; %14'lük koşuda keşif ayarlar penceresinde kaldı (ADR 0048, kalan sınırlar) | AegisTargetWin (W3); W4 keşfi 6/6 pencere; ShareX (W9, W9b) |
| WPF | İyi (W9: ölçüldü) | Adlı öğe %72, medyan 17 öğe, kapsam beş turda da %70. Büyük DataGrid'lerde ağaç yavaş (sınırlar) | ScreenToGif (W9) |
| WinUI 3, UWP, .NET MAUI (Windows) | İyi (W9: ölçüldü) | Paketli; AUMID ile başlatılır. Adlı öğe %100, medyan 21 öğe, kapsam beş turda da %100 | `windows-11-arm` Hesap Makinesi (AUMID, koşu `49695363485`; W9 turu) |
| Electron, CEF, WebView2 | Kısmen → iyi | Chromium 138+ UIA'yı kendisi sunar; web içeriği ağacı bazen yalnızca erişilebilirlik istemcisi algılanınca açılır, gerekirse `--force-renderer-accessibility` ile başlatılır. W9: adlı öğe %84, medyan 38 öğe, 305 hedef ekrandan 3'ü kör; bayrak gerekmedi | Joplin (W9) |
| Qt 5.11+, Qt 6 | Kısmen → iyi | Qt 5.11'den beri UIA; özel widget'lar zayıf. W9: adlı öğe %79, medyan 57 öğe, 177 hedef ekrandan 1'i kör | KeePassXC (W9) |
| Qt 5.10 ve öncesi | Sınırlı | Eski MSAA köprüsü | — |
| JavaFX | Kısmen | W9: adlı öğe %39–51, medyan 106–130 öğe. Rehberli tur katmanı gibi girdiyi engelleyen bindirmeler ağaçta engelleyici görünmez | JabRef (W9) |
| Java Swing/AWT | Kısmen (W9b) | UIA boş görür; Java Access Bridge ile okunur. Uygulamanın 64 bit Java'sında `jdk.accessibility` modülü gerekir, yoksa (Java 8 dahil) kör mod. Adlı öğe %87–90, medyan 19–44 öğe; W9'da bütün ekranlar kördü, W9b'de koşu başına 1–2 | muCommander (W9, W9b); AegisSwing (W9b) |
| SWT (Eclipse tabanlı) | Kısmen | Yerel Win32 kontrolleri | — |
| Delphi VCL | Kısmen | Standart kontroller görünür, özel bileşenler görünmeyebilir | — |
| Avalonia | Kısmen | W9: adlı öğe %57–60, medyan 67–69 öğe, hedef ekranların %2'si kör | UVtools (W9) |
| Flutter (Windows) | Sınırlı | Semantik ağaç; UIA desteği motor sürümüne bağlı. W9: AppFlowy 0.15.3'te hedef pencerede ekran başına medyan 1,5 etkileşimli öğe göründü, 2 hedef ekrandan 1'i kördü; keşif kör modla sürdü (10 dakikada yaklaşık 530 aksiyon) | AppFlowy (W9) |
| Oyunlar, DirectX/OpenGL/Vulkan, Unity, Unreal | Yok | **Kör mod** (W9): ekran okunmadan koordinat tabanlı stres; çökme, donma ve sızıntı yine yakalanır | — |
| Komut satırı uygulamaları | Yok (arayüz yok) | Yalnızca argüman ve dosya fuzz'ı (W8) | — |
| Yönetici olarak çalışan uygulamalar | İyi, koşulla | UIPI: araç da yönetici olmalı; UAC onayı otomatikleştirilmez | W4 |

### 1.6 Kurulum biçimleri

| Biçim | `none` | `sandbox` / `hyperv` / `remote` | Statik analiz |
|---|---|---|---|
| Taşınabilir `.exe` / klasör | ✓ (çalışma dizinine kopyalanır) | ✓ | ✓ (W7) |
| Zaten kurulu uygulama (yol) | ✓ (onaylı; `CLEAR_DATA` ayrıca onay, W-K7) | ✓ | ✓ |
| Paketli uygulama (AUMID, Store dahil) | ✓ (kurulu olmalı) | ✓ | Sınırlı (kurulu paket dizini korumalı) |
| MSIX / APPX | ✗ (ana sisteme kurulmaz) | ✓ (Sandbox/VM içinde; imza sertifikası yalnızca içeriye güvenilir eklenir) | ✓ (manifest, W7) |
| MSI | ✗ | ✓ (`msiexec /qn`) | Temel (W7) |
| EXE kurucular (Inno Setup, NSIS, WiX Burn, InstallShield) | ✗ | En iyi çabayla (bilinen sessiz parametreler) | Kurucu türü tanınır |
| ClickOnce | ✗ | Desteklenmiyor | — |
| winget ile kurulum | ✗ | En iyi çabayla (Sandbox'ta winget varsayılan olarak yok) | — |

### 1.7 Ortam koşulları

| Koşul | Durum | Davranış |
|---|---|---|
| Ekran ölçekleme %100–%200, monitör başına farklı DPI | Test edildi (CI'da %100; diğerleri stres varyantı, W8) | Araç DPI farkında süreçtir; koordinatlar fiziksel piksel |
| Çoklu monitör | En iyi çabayla | Pencere bulunduğu monitörde denenir; ekran dışına taşan pencere o monitörün çalışma alanına sığdırılır |
| Düşük çözünürlük (1024×768, CI) | Test edildi | |
| Dil: en-US, tr-TR | Test edildi | Düğme adları (İptal/Cancel/Kapat…) yapılandırılabilir; Türkçe `İ/ı` büyük-küçük harf dönüşümü dile duyarsız |
| Diğer diller, sağdan sola diller | En iyi çabayla | |
| Koyu/açık tema, yüksek karşıtlık, büyük metin | Stres varyantı (W8) | |
| Kilitli ekran, ekran koruyucu | Çalışmaz | `doctor` uyarır; koşu sırasında kilitlenirse koşu teknik olayla durur ve rapor yazılır |
| Küçültülmüş RDP oturumu | Çalışmaz | Ekran çizilmez; `doctor` uyarır |
| Kullanıcı aynı anda fare/klavye kullanıyor (`none`) | Desteklenmiyor | Araç gerçek fareyi kullanır; uyarı verilir. Sandbox/VM/uzak modda sorun yok |
| Bildirimler, odak çalan pencereler | Test edildi (W4) | Sistem diyaloğu gibi tanınır, atlanır |
| Uyku, Windows Update yeniden başlatması | En iyi çabayla | Koşu boyunca uyku guard'lı engellenir; bekleyen yeniden başlatma `doctor`'da |

### 1.8 Güvenlik yazılımları ve politikalar

| Konu | Etki | Davranış |
|---|---|---|
| Smart App Control | İmzasız/tanınmayan hedef engellenir | `doctor` durumu söyler; istisna mümkün değil (K-3); Sandbox içinde ayrıca ölçülür (W11) |
| SmartScreen, internetten indirilmiş dosya işareti (MOTW) | Açılışta uyarı penceresi | Sistem diyaloğu olarak tanınır, preflight'ta bildirilir; işareti kaldırmak kullanıcının kararıdır |
| Microsoft Defender gerçek zamanlı tarama | Yavaşlama; ağ yakalama sürücüsü (WinDivert) ya da proxy sertifikası işaretlenebilir | Belgelenir; istisna eklemek kullanıcının kararıdır |
| Denetimli klasör erişimi | Hedefin Belgeler'e yazması engellenir, hedef hatası gibi görünebilir | `doctor` uyarır; rapor sınırlaması |
| AppLocker / WDAC (kurumsal) | Hedef ya da Python engellenebilir | `doctor` uyarır |
| UAC, UIPI | Yönetici hedefe girdi gönderilemez; onay penceresi otomatikleştirilmez | Preflight'ta `requireAdministrator` uyarısı; araç yönetici değilse koşu açıklamayla durur |
| Üçüncü taraf antivirüs | Değişken | En iyi çabayla |

### 1.9 Aracın çalıştığı makine

| Host | Android hedefi | Windows hedefi |
|---|---|---|
| Windows 10/11 x64 | ✓ (v1.0) | `none`, `remote`, `sandbox`, `hyperv` |
| Windows 11 ARM64 | En iyi çabayla (emülatör ARM imajı) | `none`, `remote`, `sandbox`; ağ yakalama sınırlı |
| Linux | ✓ (v1.0) | Yalnızca `remote` (ajan bir Windows makinesinde) ve statik analiz |
| macOS | Denenmedi | Yalnızca `remote` ve statik analiz (denenmedi) |

---

## 2. İşlev Matrisi (Android v1.0 → Windows)

| Android'deki işlev | Windows karşılığı | Faz | Not |
|---|---|---|---|
| APK statik analizi (manifest, DEX, NSC, imza, native) | PE başlık bayrakları (ASLR, DEP, CFG, SafeSEH), Authenticode imzası, .NET (debug yapılandırması, tek dosya paketleri), MSIX manifest (yetkiler, `runFullTrust`), Electron `app.asar`, MSI (temel), tehlikeli içe aktarmalar | W7 | `STATIC-WIN-*` |
| Sır tarayıcı | ASCII + UTF-16LE string'ler, .NET kullanıcı string'leri, `app.asar` içindeki JavaScript, yapılandırma dosyaları | W7 | Aynı desenler, değer maskeli |
| Kapsam taslağı (`--suggest-scope`) | İkililerdeki hostlar | W7 | |
| Kurulum, sıfırlama seviyeleri | Kopyalama, AUMID, Sandbox/VM içinde kurulum; RESTART, CLEAR_DATA (AppData), REINSTALL (yeniden kopyala/kur), SNAPSHOT (Hyper-V, uzak VM komutu) | W4, W11, W12 | |
| Keşif, ekran soyutlama, kurtarma | UIA ağacı; BACK = Esc / İptal / pencere kapatma (ayarlanabilir); beklenmeyen pencereler | W4 | |
| Setup flow'ları (giriş) | Aynı YAML akışları, Windows locator'larıyla (`AutomationId`, `Name`) | W4 | |
| Fuzz (form girdileri, payload'lar, canary) | Aynı; ValuePattern ya da klavye | W4 | |
| Fuzz sözlüğü (DEX sabitleri) | PE ve .NET string'leri | W7 | |
| Gizlilik: logcat, uygulama depolaması | Event Log, `OutputDebugString`, `%APPDATA%`, `%LOCALAPPDATA%`, `LocalLow`, `%PROGRAMDATA%`, `%TEMP%`, `HKCU\Software\<uygulama>`, uygulama klasörü, çökme dökümleri | W6 | `PRIV-LOG-001`, `PRIV-STORE-001` |
| Stres: döndürme | Yok | — | ROTATE yeteneği yok |
| Stres: arka plan/ön plan | Küçült/geri yükle, başka pencereye geçiş | W8 | |
| Stres: süreç ölümü + geri dönüş | Süreci öldür + yeniden başlat; kayıtlı durumun geri yüklenmesi | W8 | |
| Stres: bellek baskısı | İş nesnesiyle (Job Object) bellek sınırı | W8 | |
| Stres: hızlı dokunma | `SendInput` ile hızlı tıklama | W4 | |
| — (yeni) | Pencere yeniden boyutlandırma, DPI ve tema değişimi, ikinci örnek açma | W8 | |
| Çökme, ANR, çıkış nedeni | Çıkış kodu/NTSTATUS, WER (Event Log 1000/1026/1002, dökümler), `IsHungAppWindow` | W5 | |
| Bellek sızıntısı | `PERF-MEM-001` (Private Bytes) | W6 | |
| — (yeni) | Handle/GDI/USER nesnesi sızıntısı `PERF-HANDLE-001` | W6 | |
| Bileşen fuzz (Activity, Service, Receiver, Provider) | Komut satırı argümanları; dosya ilişkilendirmeleri (bozuk dosya açtırma); pano ve sürükle-bırak | W8 | COM sunucuları ve adlandırılmış kanallar kapsam dışı |
| Deep link fuzz | URI protokol işleyicileri (`HKCR\<şema>`) | W8 | |
| Ağ yakalama | mitmproxy `local` modu (süreç bazlı); Sandbox/VM içinde WinINET + WinHTTP proxy + CA yalnızca içeride | W13 | |
| Ağ oracle'ları, kaos, çevrimdışı oynatma | Aynı | W13 | Kendi sertifika deposunu kullanan uygulamalar (Java, Firefox tabanlı) ve sertifika sabitleme: sınırlama |
| Yetkilendirme (IDOR) | Aynı (ağ katmanı; ikinci kullanıcı girişi akışı) | W13 | |
| Kanıt deposu, HTML/JSON/SARIF/JUnit, bastırma, çıkış kodları | Aynı | W4+ | Değişiklik yok |
| Replay, minimizasyon, `aegis diff` | Aynı | W10 | |
| Süre ve bellek ölçümü, uzun koşu | Aynı + Windows'ta 2 saatlik koşu | W10 | |
| `aegis doctor` | Windows denetimleri: sürüm/build, sürüm türü, mimari, yönetici, Sandbox/Hyper-V/`wsb`, Smart App Control, kilitli ekran/RDP, DPI, AppLocker/WDAC, denetimli klasör erişimi | W2, W10, W11 | |
| Docker imajı | Yok (grafik arayüzlü Windows konteyneri yok); yerine ajan paketi | W11 | |
| Örnek GitHub Actions iş akışı | `windows-latest` örneği | W10 | |
| Ayar referansı | `platform.windows` bölümü | W2 | |
| — (yeni) | Uzak ajan (`isolation: remote`) | W1, W10 | |
| — (yeni) | Kör mod (UIA olmayan uygulamalar) | W9 | |
| Yerel LLM danışmanı | Kapsam dışı (Doküman 3 Faz 18) | — | |

---

## 3. Fazlar

## M0 — HAZIRLIK

### W-Faz 0 — Plan, Destek Matrisi ve Mimari Kararı

**Görevler:**
- [x] Bu doküman; `docs/sonraki-platformlar.md` güncellemesi.
- [x] GitHub'ın üç Windows makinesinde UIA, girdi, ekran görüntüsü ve sanallaştırma denemesi (Ek D).
- [x] ADR 0011: Windows ajan mimarisi, izolasyon modları, UIA katmanı.

**Kabul kriterleri:**
- Plan ve ADR inceleme sonrası birleşti.

---

### W-Faz 1 — Sürücü RPC Protokolü, Ajan ve Uzak Ajan

**Amaç:** Herhangi bir `BaseDriver`'ı ayrı bir süreçte ya da makinede çalıştırabilmek (TDD-1 §12.3.1).

**Görevler:**
- [x] `drivers/rpc/protocol.py`: JSON-RPC 2.0 mesaj modelleri; her `BaseDriver` metodu için istek/yanıt; hata kodları ↔
      `AegisError` alt sınıfları; sürüm el sıkışması (`protocol_version`, `SCHEMA_VERSION`, araç sürümü, ajanın
      platform bilgisi: Windows build, mimari, sürüm türü).
- [x] `drivers/rpc/server.py`: bir `BaseDriver`'ı TCP üzerinden sunar; token doğrulama (sabit zamanlı karşılaştırma);
      tek istemci; çağrı zaman aşımı; ileti boyutu sınırı.
- [x] `drivers/rpc/client.py`: `RpcDriverClient(BaseDriver)`; yeniden bağlanma; kopan bağlantı → `DeviceUnavailable`.
- [x] Büyük dosyalar: paylaşılan klasör varsa oradan; yoksa (uzak ajan, ayrı bilgisayar) RPC üzerinden parçalı aktarım.
      Yol geçişi denetlenir.
- [x] `aegis agent serve --driver fake|android (windows: W4) --host 127.0.0.1 --port 0 --token-file x [--share-dir y]`;
      seçilen port dosyaya yazılır. `0.0.0.0` gibi geniş adresler açık bayrak ister (W-K5).
- [x] `aegis run --driver-endpoint host:port --token-file x`. Yapılandırma anahtarı (`isolation: remote`) eklenmedi:
      uzak sürücü bayrakla seçilir; anahtar W11'deki ajan paketiyle birlikte ele alınır.
- [x] TLS yok, bu yüzden uzak ajan belgesi: yalnızca güvenilir ağda ya da SSH tüneliyle.
- [x] Sürücü sözleşme testleri ve motor entegrasyon testleri ikinci kez, Fake sürücü RPC arkasındayken koşar.
- [x] (yeni) `configure`: sürücüyü ajan kurar (cihaz seçimi, emülatör, yapı dosyası); ADR 0040 karar 10.
- [x] Kullanıcı belgesi: `docs/kullanim/11-uzak-ajan.md`.

**Kabul kriterleri:**
- Fake sürücü RPC üzerinden bütün motor entegrasyon testlerini geçiyor; aynı tohumla `events.jsonl` doğrudan çağrıyla
  bayt bayt aynı (determinizm).
- Bağlantı koşu ortasında koparılınca motor `DeviceUnavailable` → kurtarma → başarısızsa düzgün teardown + rapor.
- Yanlış token, eski protokol sürümü ve boyut sınırını aşan ileti reddediliyor (negatif testler).
- Android sürücüsü RPC arkasında bir cihaz turunu geçiyor (GitHub, Linux emülatörü).

---

### W-Faz 2 — Platform Bağımsızlığı Denetimi ve Windows Ortam Algılama

**Amaç:** Windows sürücüsü eklenirken motorda değişiklik gerekmesin. Bu bir **temizlik** fazıdır.

**Görevler:**
- [x] `engine/`, `oracles/` (platforma özel adlandırılmış olanlar hariç), `reporting/` ve `evidence/` içinde Android'e özgü
      kavram araması (`adb`, `logcat`, `Activity`, `APK`, paket adı varsayımları). Bulunanlar yeteneklere, sürücü
      metadata'sına ya da platforma özel adlandırılmış modüllere taşınır.
- [x] `scripts/check_platform_neutral.py`: CI'da yasaklı kavram listesiyle denetim (izinli istisnalar dosyada, gerekçeli).
- [x] Rapor ve konsol metinleri platformdan bağımsız ("uygulama kimliği", "yapı dosyası"); Android'e özgü bölümler
      yalnızca ilgili veri varsa görünür.
- [x] `core/config.py`: `platform.windows` bölümü (`isolation`, `ui` sınırları, `back_strategy`, düğme adı listeleri,
      `app_data_paths`, `launch` biçimi); ayar referansı yeniden üretilir.
- [x] `aegis run --platform windows --artifact <exe | klasör | kurucu>` ve `--app-id <AUMID | yol>`.
- [x] Windows ortam algılama modülü (`drivers/windows/environment.py`): build → Windows sürümü, sürüm türü, mimari,
      yönetici, Sandbox/Hyper-V/`wsb`, Smart App Control, oturum türü (konsol/RDP), kilitli ekran, DPI. `doctor` ve
      `run.json` bunu kullanır.
- [x] `config.schema.json` ve gerekiyorsa `report` şeması; şema değişikliği ADR'si.

**Kabul kriterleri:**
- Denetim betiği CI'da sıfır bulguyla geçiyor.
- Android tam cihaz turu ve tespit matrisi değişmedi (GitHub, v1.0 ile aynı ölçüt).
- Fake sürücüyle Windows benzeri bir yetenek kümesi (ROTATE, COMPONENT_LAUNCH yok; HANDLE_METRICS var) motor
  entegrasyon testlerini geçiyor.
- Ortam algılama üç GitHub makinesinde doğru sonucu veriyor (`windows-11-arm`'da "Windows 11", ürün adına rağmen).

---

## M1 — WINDOWS ÇEKİRDEĞİ → v1.1

### W-Faz 3 — Test Uygulamaları

**Amaç:** Bilinen hataları olan Windows test uygulamaları; araçtan önce hazır.

**Görevler:**
- [x] `test-targets/windows/AegisTargetWin`: .NET 10 WinForms, `self-contained` taşınabilir klasör; `win-x64` ve
      `win-arm64`. Giriş ekranı (demo hesap), liste, form, ayarlar.
- [x] `test-targets/windows/AegisTargetNative`: küçük bir C/Win32 uygulaması (MSVC, GitHub'da derlenir); x86, x64,
      ARM64; güvenlik bayrakları açık ve kapalı iki derleme (PE kurallarının testi için).
- [x] Bilinen hatalar ve negatif kontroller (`expected_findings_win.yaml`, Ek A).
- [x] Hatası düzeltilmiş derleme seçeneği (replay/diff için).
- [x] Bir MSIX paketi ve bir MSI kurucusu (W7 statik analizi ve W11 izole kurulum için).
- [x] CI: üç Windows makinesinde derleme, artifact olarak yükleme.

**Kabul kriterleri:**
- Her hata elle (ya da küçük bir betikle) tetiklendiğinde beklenen Windows sinyalini üretiyor: çıkış kodu, Event Log
  kaydı, `IsHungAppWindow`, artan GDI sayacı, dosya/kayıt defteri içeriği, `DBWIN` çıktısı.
- Negatif kontroller hiçbir kanalda düz metin bırakmıyor.

---

### W-Faz 4 — Windows Sürücüsü: Süreç, UI ve Aksiyonlar

**Amaç:** Keşif ve fuzz'ın Windows'ta çalışması (TDD-1 §12.3.3).

**Görevler:**
- [x] `drivers/windows/uia.py`: comtypes ile UI Automation; önbellekli ağaç okuma; `ControlType` → `ElementType`;
      `AutomationId` → `resource_id`, `Name` → `content_desc`/`text`; derinlik, öğe ve **zaman** sınırları (aşılırsa
      kısmi ağaç + teknik olay).
- [x] `drivers/windows/process.py`: başlatma biçimleri (taşınabilir klasörü kopyalama, kurulu yol, AUMID), süreç ağacı
      ve pencere sahibi süreç takibi, tek örnekli uygulamalar, psutil canlılık, çıkış kodu.
- [x] `drivers/windows/input.py`: araç süreci DPI farkında; `SendInput` ile tıklama, sağ tık, sürükleme, tekerlek, tuş;
      INPUT_TEXT önce ValuePattern, yoksa kaçışlı klavye girdisi (Türkçe karakterler dahil); CLEAR_TEXT; RAPID_TAP.
- [x] Aksiyon eşleme: TAP (gerçek tıklama; Invoke kalıcı diyalogda bloklayabildiği için seçilmedi, ADR 0042), SCROLL, KEY, BACK (dile göre düğme adları), BACKGROUND/FOREGROUND.
- [x] Sistem pencereleri: bildirimler, "Yanıt vermiyor", SmartScreen/MOTW uyarısı, dosya aç/kaydet diyalogları
      (iptal edilir; yapılandırılmış yolla doldurma W8'e kaldı).
- [x] Ekran görüntüsü: hedef pencerenin alanı.
- [x] Sıfırlama: RESTART, CLEAR_DATA (W-K7), REINSTALL (klasörü yeniden kopyalama).
- [x] `isolation: none`: açık onay (`--allow-unisolated`) + preflight uyarısı (kullanıcı fareyi kullanmamalı);
      yönetici hedefte UIPI denetimi.
- [x] Windows CI işi: sürücü sözleşme testleri ve test uygulamaları üzerinde cihaz testleri (`pytest -m windows`),
      `windows-2025`'te her PR'da, `windows-2022` ve `windows-11-arm`'da etiketle.

**Sonuç (16 Aralık 2026, ADR 0042):** Koşu `49695363485` üzerinde üç Windows koşucusu da geçti: `windows-2025`
(`8 passed, 1 skipped`), 300 sn keşif kabul koşularında tohum 41 (`max_recoveries`: 112 aksiyon) ve tohum 42
(`budget_exhausted`: 138 aksiyon) `AegisTargetWin`'in 6/6 penceresine (`%100.0`) ulaştı, teardown denetimi kalıntı
bırakmadı ve uzak ajan duman testi (`budget_exhausted`: 104 aksiyon, 16 hedef ekran) geçti. `windows-2022`
(`8 passed, 1 skipped`) ve `windows-11-arm` (`9 passed`, Hesap Makinesi AUMID + UIA öğe dökümü ve tüm sözleşme
testleri dahil) `windows-uyumluluk` etiketiyle PR #39'da doğrulandı.
Yabancı pencereye girdi gitmemesi güvenlik kapısıyla sağlandı (sözleşme dışı ek kural). Ek sertleştirmelerle:
`aegis doctor` Windows'ta eksik `comtypes` (UIA) için kurulum uyarısı verir; preflight RDP oturumlarında uyarı,
kilitli ekranda (`OpenInputDesktop` / `Winlogon`) engelleyici üretir; taşınabilir uygulama kopyalaması 2 GB boyut
sınırı ve sembolik bağlantı/junction reddiyle korunur; `expand_data_paths` UNC/göreli/kök kenar durumlarını,
`resolve_launch` ise kurucuları `W-K1` uyarısıyla (`W11`) sürücü kurulmadan reddeder; uzak ajan belgesine Windows VM
ve güvenlik kılavuzu eklendi.
Sınırlama (W5'e devredildi): WT12 (açılışta çökme) tetiklenince her yeniden başlatma `0xE0434352` ile biter; çıkış
kodu henüz çökme olayına çevrilmediği için motor çökme döngüsünü tanıyıp veriyi sıfırlayamaz ve koşu bazı tohumlarda
`max_recoveries` ile erken biter (tohum 41'de 112 aksiyondan sonra; tohum 42 `budget_exhausted` ile 138 aksiyonda
tamamlandı). Donan arayüzde (WT03) UIA okumaları zaman aşımına uğrar ve sürücü kurtarmasına düşer; donma tespiti
de W5'tedir.

**Kabul kriterleri:**
- Sürücü sözleşme testleri üç Windows makinesinde geçiyor.
- Kısa bir keşif koşusu AegisTargetWin'in ekranlarının ≥ %80'ine ulaşıyor (giriş akışıyla); AUMID ile başlatılan bir
  paketli uygulama (`windows-11-arm`'da Hesap Makinesi) okunup gezilebiliyor.
- Türkçe karakterli girdi alanlara bozulmadan yazılıyor.
- Motor kodunda değişiklik gerekmedi.
- Teardown sonrası çalışma dizini, kopyalanan klasör ve açılan pencereler temizlendi.

---

### W-Faz 5 — Çökme, Donma ve Çıkış Nedeni

**Görevler:**
- [x] Çıkış kodu ve NTSTATUS çözümleme (`0xC0000005`, `0xC0000409`, `0xC00000FD`, .NET istisnası…) → EXIT_REASON.
- [x] Event Log, Application kanalı: 1000 (Application Error), 1026 (.NET Runtime, yığın izi), 1002 (Application Hang);
      koşu başındaki kayıt numarasından sonrası okunur (canlı alt süreç izleme W9 `AS-3`'te değerlendirilir).
- [x] WER LocalDumps: guard'lı kayıt defteri anahtarı, döküm klasörü (`run_dir/dumps`); yönetici yoksa devre dışı + teknik bildirim (`wer_local_dumps_disabled`).
- [x] Donma: `IsHungAppWindow` + `SendMessageTimeout(WM_NULL)` → `ANR` karşılığı; WER "çalışmayı durdurdu" diyaloğu
      girdi göndermek yerine koşu boyunca guard'lı `DontShowUI=1` ile bastırılır ve teardown'da geri yüklenir.
- [x] Parmak izi: .NET yığın izi (kök istisna + mesaj dağıtım sınırı üstündeki uygulama frame'leri) ve native
      `NTSTATUS|modül` (ofsetsiz) normalizasyonu; `FINGERPRINT_VERSION` 2 kalır (ADR 0043 §7).
- [x] Yarıda kalan koşu: `windows_state_guard.json` → preflight engeli, `aegis doctor --restore/--check-clean`
      (ADR 0043 §5, AS-5 W5'te yapıldı).
- [x] UAC: `requireAdministrator` isteyen uygulama için preflight uyarısı (`LoadLibraryExW(LOAD_LIBRARY_AS_DATAFILE)` + `FindResourceW(RT_MANIFEST)`).

**Sonuç (16 Aralık 2026, ADR 0043 taslak):** `windows-2025` koşusunda (`49858222226`) `tests/windows/test_w5_crash.py` içinde
WT01 (`0xE0434352` + `"title too long"`), WT02 (`0xC0000005`), WT03 (`ANR >= 5 sn`, tekrar yok), düzeltilmiş derleme
(0 çökme/ANR), WN01 (`0xC0000409`) ve `test_same_crash_deduplicates_to_single_finding` (1 `STAB-CRASH-001`, `occurrences=2`)
dahil `14 passed, 1 skipped` geçti. Kabul koşularında (`oracles_disabled=['StoragePlaintextOracle']`) `CrashOracle`,
`AnrOracle` ve `ProcessDeathOracle` etkinleşti; `launch_plan` ön yetenek bildirimiyle tohum 41 (181 aksiyon, `%100.0` 6/6,
3 bulgu) ve tohum 42 (156 aksiyon, `%100.0` 6/6, 2 bulgu) `budget_exhausted` ile tamamlandı (önceki `49854351916` koşusunda
WT12 `STAB-CRASH-003` döngüsü tetiklendi). Uzak ajan duman testi (`1 rapor, 15 hedef ekran`) ve W5 teardown denetimi
(`DontShowUI=__ABSENT__`, `LocalDumps` anahtarı yok, kalan süreç yok) geçti.

**Düzeltmeler (17 Aralık 2026, koşu `49909984365`, üç makine yeşil):** Claude incelemesi sonrası: yarıda kalan
koşunun kayıt defteri ayarları için preflight engeli ve `aegis doctor --restore` (GitHub'da koşu ortasında
öldürülüp geri yüklendi); Event Log `wevtutil /uni:true` ile UTF-16 (düz çıktı ANSI best-fit ile Türkçe harfleri
bozuyordu: `çğıöşü` → `çgiösü`, koşu `49894324206`); başlangıç imleci okunamazsa okuyucu kapanır; donma yoklaması
en çok 250 ms; .NET parmak izi mesaj dağıtım sınırında durur (aynı çökme farklı gezinme yolundan iki bulgu
veriyordu, koşu `49899117249`); hedef zaten öndeyse Alt gönderilmez. `windows-2025` 14 passed + kabul tohum 41/42
%100 (6/6) + uzak ajan (17 hedef ekran) + teardown temiz; `windows-2022` 14 passed; `windows-11-arm` 15 passed
(WN01 dahil). Bilinen: `windows-11-arm` koşucusu ara sıra UIA zaman aşımı veriyor (Alt değişikliğinden bağımsız
olduğu A/B ile ölçüldü: değişiklikli ve değişikliksiz ikişer koşuda birer ARM hatası) ve bir kez `windows-2022`
test adımı takıldı (tekrarlanmadı); test adımlarına 15 dk adım sınırı ve `faulthandler_timeout` eklendi, bir
sonraki takılmada yığın günlükte kalır.

**Kabul kriterleri:**
- WT01, WT02, WT03, WN01 hedefli testlerde bulunuyor; aynı çökmenin tekrarları tek bulguda birleşiyor.
- Teardown sonrası LocalDumps anahtarı yok (ya da özgün değerinde).

---

### W-Faz 6 — Telemetri, Sızıntı ve Gizlilik

**Görevler:**
- [x] Telemetri: Private Bytes, RSS, handle sayısı, GDI ve USER nesneleri (`GetGuiResources`), thread sayısı, CPU.
- [x] `PERF-HANDLE-001` ve `PERF-MEM-001`'in Windows ölçüleriyle çalışması.
- [x] Canary kanalları: AppData (Roaming, Local, LocalLow), ProgramData, TEMP, uygulama klasörü, `HKCU\Software`,
      Event Log, `OutputDebugString` (`DBWIN_BUFFER` yakalayıcı, oturum içi). Çökme dökümleri ADR 0044 §3 kararıyla
      taranmaz (süreç belleğinin tamamını içerir; her canary'yi bulur ve anlamlı bulgu vermez).
- [x] Gizlilik oracle'larının Windows kanallarıyla çalışması; Credential Manager ve DPAPI kullanımı negatif kontrol.

**Sonuç (19 Aralık 2026, ADR 0044 kabul edildi):** `windows-2025` koşusunda (`50501615017`) `tests/windows` + sözleşme
testleri `18 passed, 1 skipped`: WT04 (sızıntı ekranı 3 kez açılınca GDI ≥ +140, tek `PERF-HANDLE-001`), WT05/WT06
(`%APPDATA%\AegisTargetWin\login_draft.json` ve `HKCU\Software\AegisTargetWin` `LastPassword`), WT07
(`OutputDebugString` → `LOG_MATCH`, `channel=debug_output`, `own`) ve düzeltilmiş derleme (DPAPI `secure.bin` +
`CredWrite`: parola bulgusu ve log eşleşmesi yok). Kabul koşularında `oracles_disabled=[]`; tohum 41 ve 42 `%100`
(6/6), ikisinde de `PRIV-STORE-001` ×2, `PRIV-STORE-002`, `PRIV-LOG-001`, `STAB-ANR-001` ve `STAB-CRASH-001`.
Uzak ajan duman testi (15 hedef ekran) ve teardown denetimi geçti. İnceleme düzeltmeleri: taşınabilir kopya ve
`%TEMP%` yalnızca koşu sırasında değişen dosyalarla taranır (kopya mtime'ı korur; aksi halde uygulamanın kendi
`.dll`'sindeki sabit parola düzeltilmiş derlemede sahte bulgu verirdi), `%TEMP%` altındaki koşu dizini taranmaz,
`HandleTrendOracle` yetenek şartı koymaz (Android raporlarına "kapalı oracle" notu düşmesin), DBWIN "zaten var"
denetimi her nesne oluşturmada yapılır, Event Log metin taraması en sık 2 sn'de bir.

**Kabul kriterleri:**
- WT04, WT05, WT06, WT07 bulunuyor; negatif kontroller bulgu üretmiyor.

---

### W-Faz 7 — Statik Analiz: PE, .NET, MSIX, Electron, MSI

**Amaç:** `aegis static --artifact <exe | klasör | msix | msi>` (TDD-1 §13.3); cihaz gerekmez, Linux'ta da çalışır.

**Görevler:**
- [x] `static/windows/pe.py`: `pefile` ile `STATIC-WIN-001`…`006`, `009`, `010`, `016` (007 yerine ortak `STATIC-SECRET-*`; x86, x64, ARM64, ARM64EC); Authenticode imzasının
      varlığı ve süresi.
- [x] .NET: `dnfile` ile debug yapılandırması, kullanıcı string'leri; tek dosya paketlerinin (single-file bundle) içi.
- [x] MSIX/APPX: `AppxManifest.xml` kuralları (geniş yetkiler, `runFullTrust`, protokol ve dosya ilişkilendirmeleri →
      W8 için ipucu).
- [x] Electron: `app.asar` içindeki JavaScript'te sırlar; güvenlik ayarları (`nodeIntegration`, `contextIsolation`)
      en iyi çabayla.
- [x] MSI: temel bilgiler (ürün, özel eylemler, kurulacak dosyalar) ve içerideki ikililerin analizi (yalnız
      MSZIP CAB; LZX W9).
- [x] String çıkarma (ASCII + UTF-16LE) → sır tarayıcı (`STATIC-SECRET-*`); fuzz sözlüğü W8'e bırakıldı
      (ADR 0045).
- [x] Taşınabilir klasörde uygulamanın kendi ikilileri ile çalışma zamanı DLL'leri ayrılır (gürültü yapmaz).
- [x] SARIF konumları; `aegis run` (Windows) için STATIC fazı ve ipuçları (protokoller, dosya türleri, hostlar).
- [x] Güvenli dosya sınırları (boyut, bölüm sayısı, bozuk PE, ZIP/CAB bombası).

**Kabul kriterleri:**
- Kurallar AegisTargetNative'in bayraklı ve bayraksız derlemelerinde doğru (yanlış pozitif yok); WT08, WT09, WN02
  bulunuyor.
- Linux ve Windows'ta aynı sonuç.

**Sonuç (19 Aralık 2026, ADR 0045 kabul edildi):** "Windows hedefleri" koşusunda (`50513662465`) CI'da derlenen 10 hedef
`windows-2025` ve `ubuntu-latest` üzerinde analiz edildi; iki sonuç birebir aynı. WN02: x64/x86 insecure derlemede
`STATIC-WIN-001`, `003`, `004`, arm64 insecure derlemede `004`; üç secure derlemede sertleştirme bulgusu yok. WT08
(`STATIC-SECRET-AWS`, `#US` yığınından) her iki AegisTargetWin derlemesinde, WT09 (`STATIC-WIN-008`) yalnız buggy
derlemede. AegisTargetWin klasöründe 266 çalışma zamanı ikilisi ayrıldı, yalnız `AegisTargetWin.exe` (apphost) ve
`.dll` kendi ikilisi sayıldı. Bilinen sınır: LZX sıkıştırmalı CAB açılmaz (W9); .NET dizgeleri fuzz sözlüğüne W8'de
girer.

---

### W-Faz 8 — Windows Saldırı Yüzeyi ve Stres

**Amaç:** Android'deki bileşen ve deep link fuzz'ının Windows karşılığı; Windows'a özgü stres.

**Görevler:**
- [x] Komut satırı argüman fuzz'ı (statikten çıkarılan bayraklar + payload'lar).
- [x] URI protokol işleyicileri: kayıtlı şemalar bulunur (`HKCR`, MSIX manifest), bozuk adreslerle açılır.
- [x] Dosya ilişkilendirmeleri: uygulamanın açtığı dosya türleri için bozuk/uç örnek dosyalar.
- [ ] Pano yapıştırma ve sürükle-bırak ile uzun/bozuk girdi (en iyi çabayla). Pano yapıştırma yapıldı;
      sürükle-bırak W9'a kaldı.
- [x] Stres: küçült/geri yükle, yeniden boyutlandırma, DPI ve tema değişimi, süreç öldürme + yeniden başlatma, iş
      nesnesiyle bellek sınırı, ikinci örnek, hızlı tıklama.
- [x] Kayıt defterine yapılan her değişiklik guard'lı (protokol işleyicisi testleri için geçici kayıt gerekirse).

**Kabul kriterleri:**
- WT10 (bozuk URI), WT11 (bozuk dosya), WT12 (yeniden başlatmada bozuk durum dosyası) bulunuyor.
- Teardown sonrası `HKCR` ve `HKCU` değişmedi (karşılaştırma betiği).

**Sonuç (20 Aralık 2026, ADR 0046 kabul edildi):** "Windows driver" koşusunda (`50657172953`) AegisTargetWin buggy
derlemesi iki tohumla (41, 42) 300'er saniye koşturuldu; tespit matrisi WT10, WT11, WT12 için 2/2 (%100). WT10
(`aegisnotes://` → `FormatException`) ve WT11 (bozuk `.aegisnote` → `JsonReaderException`) `CMP-CRASH-001`, WT12
(kesik önbellek → `JsonException`) `STAB-CRASH-001` ve ardından açılışta çökme döngüsü (`STAB-CRASH-003`) olarak
bulundu. Bütün stres senaryoları en az bir kez çalıştı (küçültme, yeniden boyutlandırma, DPI, tema, ikinci örnek,
yapıştırma, iş nesnesiyle bellek sınırı, süreç öldürme, hızlı tıklama). Koşudan önce ve sonra alınan kayıt defteri
anlık görüntüleri arasında fark yok. Karşılaştırma iki konuda daraltıldı: `Classes\Local Settings` kabuk önbelleği
hariç tutuldu, eklemeler yalnız hedefin giriş noktası ağaçlarında sayıldı. Silinen ve değişen girdiler her yerde
sayılıyor. Kabulün ortaya çıkardığı düzeltmeler: bozuk dosyalar mutlak yolla verilir (uygulama kendi klasöründe
çalışır); fuzzer formun ilk vakasından sonra onay kutularını varsayılanın tersine çevirip öyle bırakır (önceden
kutulara hiç dokunulmuyordu, seçenek açıkken çalışan kod yolları denenmiyordu). Sürükle-bırak ve .NET dizgelerinin
fuzz sözlüğüne girmesi W9'a kaldı. Sözlük için ham `#US` dizgeleri gürültü olur; A16'daki gibi yalnız
karşılaştırılan sabitler IL analiziyle seçilmeli.

---

### W-Faz 9 — Uygulama Türleri ve Gerçek Uygulama Turu

**Amaç:** Destek matrisindeki (§1.5) iddiaları gerçek uygulamalarla doğrulamak. Android v1.0'daki en büyük açık,
doğrulamanın büyük ölçüde kendi test uygulamamıza karşı yapılmasıydı; Windows'ta bu sürümden önce kapatılır.

**Görevler:**
- [x] Electron/WebView2: erişilebilirlik ağacının açılması (gerekirse başlatma argümanı), alt süreç takibi.
- [x] Qt, JavaFX, Java Swing (Java Access Bridge denetimi ve uyarısı), Flutter, Avalonia: ağacın kalitesi ölçülür.
- [x] **Kör mod:** UIA ağacı boş ya da anlamsızsa koordinat tabanlı stres; çökme, donma ve sızıntı yine yakalanır;
      rapor "ekran okunamadı" sınırlamasını yazar.
- [x] Gerçek uygulama turu: Ek B'deki adaylardan her uygulama türünden en az biri, 8–10 uygulama (K-4). Her biri için:
      ulaşılan ekran oranı, aksiyon hızı, bulgular ve **yanlış pozitif triyajı**.
- [x] Destek matrisinin ölçülen sonuçlarla güncellenmesi.
- [ ] (W8'den) Sürükle-bırak ile bozuk dosya/uzun metin girdisi (en iyi çabayla). Yapılmadı; W12'ye isteğe bağlı
      olarak kaldı (ADR 0047 §7).
- [x] (W7/W8'den) .NET fuzz sözlüğü: IL'de karşılaştırılan dizge sabitleri (`ldstr` + `String.Equals`/`op_Equality`/
      `StartsWith`) `input_constants`'a girer; ham `#US` dizgeleri girmez (ADR 0034).

**Kabul kriterleri:**
- Gerçek uygulamaların her birinde koşu raporla bitiyor (araç çökmüyor, takılmıyor).
- "İyi" olarak işaretlenen türlerde ekranların ≥ %60'ına ulaşılıyor; tutmayan türün seviyesi düşürülür.
- Triyajı yapılmış yanlış pozitif oranı yazılı; bilinen yanlış pozitifler düzeltildi ya da sınırlama olarak belgelendi.

**Sonuç (22 Aralık 2026, ADR 0047 kabul edildi):** Gerçek uygulama turu (`win-gercek.yml`) on açık kaynak
uygulamayla (her türden bir tane, sürüm ve SHA-256 sabit) yedi kez koşturuldu. Her turdan çıkan sorunlar
düzeltildi (ADR 0047 §9–10). İlk tur bir güvenlik hatası yüzünden iptal edildi: uygulamanın açtığı tarayıcı hedef
sayılıyordu. Referans pencere listeleri ikinci turdan sonra yazıldı, kapsam üçüncü turdan itibaren ölçüldü. Son
ölçüm turu `50925317899`'dur.

- **Sağlamlık:** Son turda on uygulamanın onu da 600 saniyelik koşuyu raporla bitirdi. AppFlowy'nin işi 21
  Aralık'ta 20:22–22:42 UTC arasında başlayan dört koşunun üçünde bitmedi ve koşucu ajanı yanıt veremez hâle
  geldi; günlük kalmadı. Bu pencerenin dışında başlayan 18 AppFlowy koşusunun hepsi bitti. İnceleme sırasında
  süreç kimliğinde gerçek bir hata bulunup düzeltildi: araç pid'i devralan ya da bayat ppid'li süreci hedef
  sayabiliyordu. Ancak düzeltmeden sonraki ölçümlü koşularda bu durum hiç oluşmadı; takılmanın nedeni bilinmiyor
  (ADR 0047 §10, bilinen sınırlar).
- **Kapsam ("İyi" türler, referans pencere listesine göre; 3.–7. tur):**

  | Tür | Ölçümler |
  |---|---|
  | Win32 | %45, %55, %60, %55, %55 |
  | WinForms | %21, %71, %7, %57, %50 |
  | WPF | beş turda da %70 |
  | WinUI | beş turda da %100 |

  Win32 ve WinForms ölçütü tutturamadı ve matriste "Kısmen"e düşürüldü (§1.5). İkisinde de ağaç iyi (adlı öğe %74
  ve %92). Kaçan pencereler menülerden açılan diyaloglardı. WinForms'taki büyük oynamanın nedeni adsız bir dil
  kutusunun arayüz dilini değiştirmesiydi. Paylaşılan keşif stratejisi yalnız bu ölçüt için ayarlanmadı.
- **Aksiyon hızı:** dakikada 34–105 aksiyon. Alt uçta WinForms (34) ve Avalonia (39), üst uçta Win32 (105), WinUI
  (98) ve Electron (96) var.
- **Yanlış pozitif triyajı (son tur, 45 bulgu):** 38 doğru, 1 yanlış (%2), 6 belirsiz.

  | Kural | Doğru | Yanlış | Belirsiz |
  |---|---|---|---|
  | `STATIC-WIN-004` | 14 | | |
  | `STATIC-WIN-009` | 7 | | |
  | `STATIC-WIN-006` | 7 | | |
  | `STATIC-WIN-013` | 6 | | |
  | `STATIC-WIN-001` | 1 | | |
  | `PRIV-STORE-002` | 2 (bilgi) | | |
  | `PRIV-LOG-002` | 1 | | |
  | `STAB-DEATH-001` | | 1 (BACK ile kapanışta uygulamanın kendi çıkış kodu; düzeltildi) | |
  | `STAB-ANR-001` | | | 2 (GPU'suz koşucu; birinde ekranda sistem uyarısı) |
  | `PERF-CPU-001` | | | 2 |
  | `PERF-MEM-001` | | | 1 (JVM yığını GC'den önce büyüyor olabilir) |
  | `UX-STUCK-001` | | | 1 |

  Önceki turlarda bulunup düzeltilen yanlış pozitiflerin kuralları: `STAB-DEATH-001`, `STATIC-SECRET-GENERIC`,
  `UX-ERRDLG-001`, `PERF-HANDLE-001`, `UX-STUCK-001`, `STATIC-WIN-006` (imzalı MSIX paketi). Ayrıntı ADR 0047
  §9–10'da. Önceki turlarda gerçek bulgu olarak `STAB-CRASH-002` (native çökme) de görüldü.
- **Kalanlar:** Sürükle-bırak ve Java Access Bridge istemcisi W12'ye isteğe bağlı olarak kaldı. LZX CAB açıcı,
  `launch: shell` ve yalnız MSIX dağıtılan Files W11'e kaldı; W9 turu taşınabilir paketlerle yapıldı ve MSI analizi
  gerekmedi.

---

### W-Faz 9b — Keşif Kapsamı, Belirsiz Kurallar ve Java Access Bridge

**Amaç:** W9 turunun zayıf çıkan sonuçlarını W10 kabulünden önce iyileştirmek.

**Görevler:**
- [x] Keşif: önce gezinme, pencere başına pay, ana pencereye dönüş, satır içi fuzz'ın pencere başına sınırı.
- [x] Statik analiz hızı (çıktı bayt bayt aynı).
- [x] Belirsiz kurallar: `STAB-ANR-001` (süre, düzelme, tetikleyici), `PERF-CPU-001` (UI iş parçacığı),
      `PERF-HANDLE-001` (havuz, iş parçacığı patlaması, yeni alt süreç), `UX-STUCK-001` (gönderilmeyen aksiyon).
- [x] Java Access Bridge istemcisi (W12'nin isteğe bağlı maddesiydi).
- [x] Hedef sınırı: uygulamanın açtığı başka program ve gizlenen pencere hedef sayılmaz.

**Kabul kriterleri:**
- On uygulamanın onu da raporla bitiyor; beklenen süreçler dışında hiçbir programa dokunulmuyor.
- "İyi" yazılan türlerde kapsam ≥ %60; tutmayan tür "Kısmen" kalır.
- Android cihaz koşusu ortak kod değişiklikleriyle geçiyor.

**Sonuç (22 Aralık 2026, ADR 0048 kabul edildi):** Son ölçüm turu `51117573631`'dir.

- **Sağlamlık:** On uygulamanın onu da raporla ve motor hatasız bitti.
- **Kapsam:** Win32 altı koşuda %60–75 (beşi tam %60); WinForms altı koşuda %14–64; WPF %70–80; WinUI %100. Win32 "Kısmen"den "İyi"ye çıkar: altı koşunun hepsi ölçütü tutar, ama beşi tam sınırdadır. WinForms "Kısmen" kalır.
- **Swing:** kör ekran 9/9'dan koşu başına 1–2'ye indi, görülen pencere 8'den 25–43'e çıktı.
- **Statik analiz:** ShareX'te koşucuda 188 sn yerine 47–58 sn.
- **Yanlış pozitif triyajı (son tur, 42 bulgu):** 40 doğru, 2 belirsiz, 0 yanlış.
  - Doğru: 35 statik bulgu (tek tek bakılan tur `51104369934` ile aynı parmak izleri); düz metin saklanan girdi
    (ScreenToGif × 2, muCommander); KeePassXC'nin tema değişiminde çökmesi (çıkış kodu ve olay günlüğü doğruluyor);
    JabRef'in 6,6 sn yanıt vermemesi.
  - Belirsiz: JabRef'te iki `UX-STUCK-001`. Uygulama uzun metin girişinden sonra gerçekten yanıt vermiyordu, ama araç
    4–5 sn sonra yeniden başlattığı için donmanın kalıcı olup olmadığı görülmedi.
  - Önceki bir turda bir yanlış pozitif vardı: JabRef'in tanıtım katmanında `UX-STUCK-001`.
- **Bu fazda bulunan ciddi hata:** araç, Joplin'in açtığı Paint'te 456 aksiyon yapmıştı; tur özeti yalnız tarayıcı
  ve kabuğa baktığı için görülmemişti. Özet artık listede olmayan her süreci hata sayar.
- **Android:** cihaz koşusu `51092976449` bütün işlerde geçti.
- **Kalanlar (W10):** ana pencere kuralının yanılması ve çok sekmeli diyalogların pencere payı; ayrıntı ADR 0048'de.

---

### W-Faz 10 — Windows Kabulü → **v1.1.0**

**Görevler:**
- [x] (W9b'den) Keşif: ana pencere kuralının yanlış pencereyi seçmesi, çok sekmeli diyalogların pencere payı.
- [x] Tam tespit matrisi (`expected_findings_win.yaml`): 3 tohum × standard mod; `windows-2025`, `windows-2022`,
      `windows-11-arm`.
- [x] Uzak ajan modu: Linux'taki motor ↔ Windows ajanı (GitHub'da iki iş arasında değil, aynı Windows makinesinde
      loopback ile; ayrıca belgeli el ile kurulum).
- [x] Replay, minimizasyon ve `aegis diff`'in Windows koşularıyla çalışması (düzeltilmiş derlemeyle).
- [x] Windows'ta 2 saatlik koşu (bellek, kota, günlük döndürme).
- [x] `doctor`: §1.7–1.8'deki bütün denetimler.
- [x] Belgeler: Windows hızlı başlangıç, destek matrisi (kullanıcı sürümü), `isolation: none` uyarısı, uzak ajan
      kurulumu, bilinen sınırlar; örnek GitHub Actions iş akışı (`windows-latest`).
- [x] K-2: x64 istemci Windows'ta ayrıca doğrulama yapılmaz (karar: yalnız CI); sınır belgede yazılı.
- [x] Sürüm `v1.1.0` (2026-12-23).

**Kabul kriterleri:**
- Tespit matrisi WT01–WT12 + WN01–WN02 ≥ %80, 3 tohumun 2'sinde, üç makinede de; negatif kontroller temiz.
  **Sağlandı:** art arda dört turda üç makine de üç tohumla geçti (36 koşu, %80–100). En sık kaçan WT04 (GDI sızıntısı);
  WT01 (uzun başlık) ARM64'te bazı koşularda kaçıyor.
- 2 saatlik koşuda araç belleği < 1 GB ve sabit.
  **Sağlandı:** en yüksek 80 MB, son yarıda saatte 1,6 MB artış (koşu `51157018778`).
- Android tespit matrisi ve cihaz turu değişmedi.

---

## M2 — İZOLASYON, KURULUM VE AĞ → v2.0

### W-Faz 11 — Ajan Paketi, Windows Sandbox ve İzole Kurulum → **v1.2.0**

**K-1 kararı (2026-12-23):** Kurucular ve izole koşular GitHub'ın Windows makinelerinde denenir: her koşudan sonra
silindikleri için kendileri yalıtılmış ortamdır. Windows Sandbox desteği ertelendi. Ölçüm:

| Deneme | Sonuç |
|---|---|
| Windows koşucuları (2025, 2022, 11 ARM) | İç içe sanallaştırma yok |
| Linux koşucusunda Windows 11 kurulumu (`51189077967`, kontrol) | Yaklaşık 14 dakikada kuruldu; yeniden başlayınca etkileşimli masaüstü açıldı |
| Aynı makinede Sandbox özelliği (`51172582494`, `51189077967`) | İki denemede de Windows, özellik etkinleştirilip yeniden başlatılınca açılışta takıldı |

Sandbox denemelerinin ikisi de Intel işlemciye denk geldi, kontrol koşusu AMD'ye; AMD'de Sandbox denenmedi (koşucunun
işlemcisi seçilemiyor). Sanal makine teknik olarak çalışıyor ama kalıcı iş akışına konmadı: kurulan Windows 11 Enterprise
deneme sürümünün sözleşmesi (Nisan 2024) test kullanımına izin verse de yalnız uzaktan kullanılacak makineye kurulumu
(2.b, 2.c(v)), kopyalamayı (2.c(ii)) ve bazı kullanım amaçlarını (14.d) sınırlıyor. x64 Windows 11 istemcisi bu yüzden
otomatik test edilmez (K-2). Aşağıda "Sandbox" yazan kurulum görevleri bu makinelerde yapılır; `sandbox.py` ertelenir.

**Görevler:**
- [x] (W10'dan) Yarıda kesilen form denemesi: metin yazıldıktan sonra başka bir pencere öne geçerse gönder düğmesine
      basılmıyor ve o metin bir daha denenmiyor. WT01, ARM64'te dört kaçırmanın ikisinde bu yüzden kaçtı (koşucunun
      açık Terminal penceresi); diğer ikisinde uzun başlığa süre yetmedi. Kesilen deneme artık bir kez yineleniyor.
      Sonraki üç matriste (27 koşu) WT01 hiç kaçmadı.
- [x] (W10'dan) `PERF-HANDLE-001` keşif payı: sızıntı artışı, süreçte ilk kez açılan bir ekranla aynı ölçüm aralığına
      denk gelirse düşülüyor. WT04, tohum 41'de +150 GDI artışına rağmen eşiğin (100) hemen altında kalıp kaçıyor.
      Aynı büyüklükte üç artıştan en az biri yeni ekran açılmadan geldiyse artık hiçbiri düşülmüyor. Matriste (`51179233746`)
      dokuz koşuda da bulundu; gerçek uygulama turunda (`51179259282`) yeni bir uygulamada uyarı çıkmadı.
- [x] WN01b, ARM64'te tohum 41'de beş turun beşinde kaçtı: iki uzun metin de "Yığın taşması" düğmesine düşüyor,
      "Tampon taşması" en çok 18 karakter alıyordu. Uzun metin artık en az uzun metin almış düğmeye gidiyor.
      Matris `51189702782`: üç makine, üç tohum, dokuz koşunun dokuzu da %100.
- [x] Ajanın test makinesinde açılması: ayrı bir `agent_main.py` yerine paketteki `baslat.cmd`
      (`aegis agent serve --driver windows`).
- [x] Ajan paketi `aegis-agent-win-<mimari>.zip` (x64, ARM64): gömülü Python dağıtımı + bağımlılıklar; CI'da üretilir;
      sürüm el sıkışması. `win-ajan.yml` iki mimaride gerçek koşuyla dener.
- [ ] (Ertelendi, K-1) `drivers/windows/sandbox.py`: `wsb start` (ağ, paylaşılan klasörler: ajan, hedef, çıktı), `wsb exec` ile ajanı
      kullanıcı oturumunda başlatma, `wsb ip`, hazır bekleme, `wsb stop`; `wsb` yoksa `.wsb` + `LogonCommand`.
- [x] Tek kullanımlık makinede kurulum: MSIX, MSI (`msiexec /qn`), `--allow-install` ile (ADR 0049).
      `win-kurulum.yml` (`51204064493`): iki mimaride kuruldu, koşuldu, iz bırakmadan kaldırıldı.
- [ ] (Ertelendi) Bilinen EXE kurucular (sessiz parametreler, en iyi çabayla).
- [ ] (Ertelendi, K-1) RESET_REINSTALL = Sandbox'ı kapatıp yeniden açmak (yavaş; stres fazında sınırlı).
- [ ] (Ertelendi, K-1) Sandbox içinde Smart App Control ve Defender davranışının ölçülmesi.
- [ ] (Ertelendi, K-1) Belgeler: Sandbox gereksinimleri ve özelliğin açılması.
- [x] (W7/W9'dan) MSI içindeki LZX CAB açıcı (`static/windows/lzx.py`); Windows'un `makecab` çıktısıyla sınanır.
      54 MB gerçek DLL 9 saniyede açıldı, hepsi aslıyla aynı (`51208077571`).
      Quantum yapılmadı: güncel paketleme araçları üretmiyor, "eksik analiz" olarak bildirilir.
- [x] (W4/W9'dan) `launch: shell`: kurulu uygulamanın kısayol ya da App Paths üzerinden başlatılması. W9 turundaki
      bütün uygulamalar `exe` ya da `aumid` ile açıldı.
- [x] (W9'dan) Yalnız MSIX olarak dağıtılan Files (WinUI 3) koşucuya kurulup gerçek tura girdi (`51215055223`).

**Kabul kriterleri** (Sandbox maddeleri K-1 ile ertelendi; MSI/MSIX kurulumu GitHub koşucusunda sağlandı):
- Sandbox açılış + ajan hazır < 60 sn.
- Sandbox modunda koşu raporla bitiyor; host'ta hedef uygulamanın ya da kurucunun hiçbir süreci çalışmadı.
- MSI ve MSIX test paketleri Sandbox içinde kurulup test ediliyor.

---

### W-Faz 12 — Hyper-V ve Sanal Makine Sıfırlama

**Görevler:**
- [ ] Hyper-V: VM başlatma/durdurma, checkpoint'e dönme (`Restore-VMSnapshot`), RESET_SNAPSHOT yeteneği.
- [ ] Uzak ajan için genel sıfırlama kancası: kullanıcının verdiği komut (ör. VirtualBox/VMware anlık görüntüye dönme)
      RESET_SNAPSHOT olarak çalıştırılır; Home kullanıcıları da temiz ortamdan başlayabilir.
- [ ] VM imajı hazırlama belgesi (ajan kurulumu, otomatik oturum açma, ağ).
- [ ] (W8/W9'dan, isteğe bağlı) Sürükle-bırak ile bozuk dosya girdisi (ADR 0047 §7): VM içinde Explorer'dan gerçek
      sürükleme ya da `WM_DROPFILES`.
- [x] (W9'dan, isteğe bağlı) Java Access Bridge istemcisi: Swing/AWT arayüzlerinin okunması. W9b'de yapıldı
      (ADR 0048 §8).

**Kabul kriterleri:**
- Checkpoint'e dönüşle sıfırlama çalışıyor; stres fazında RESET_SNAPSHOT kullanılıyor.

**Not:** En pahalı kurulum bu fazda. Kabul ölçütleri v2.0 kabulüne bağlı değildir (Android'deki A13.4 gibi); süre
yetmezse v2.x'e kalabilir.

---

### W-Faz 13 — Windows Ağı

**Görevler:**
- [x] Yalnızca hedef sürecin (ve alt süreçlerinin) trafiği. mitmproxy `local` modu denendi ve elendi: yerel adresleri ve
      alt süreçleri görmüyor, ARM64'te çalışmıyor. Yerine proxy uygulamanın ortamına verilir, yönetici gerekmez (ADR 0050).
- [ ] Sandbox/VM içinde WinINET ve WinHTTP proxy + mitmproxy CA'sı yalnızca **Sandbox/VM'nin** kök deposuna.
- [ ] Kendi sertifika deposunu kullanan uygulamalar (Java, Firefox tabanlı) ve sertifika sabitleme: tespit ve sınırlama.
- [x] Host'un sertifika deposu ve kayıt defteri koşudan önce/sonra aynı (otomatik karşılaştırma betiği).
- [x] Ağ oracle'ları ve ağ kaosunun Windows akışlarıyla çalışması.
- [ ] Çevrimdışı oynatma ve yetkilendirme testinin Windows akışlarıyla çalışması.

**Kabul kriterleri:**
- WT13 (düz HTTP ile parola) ve WT14 (bozuk yanıtta çökme) bulunuyor.
- Host'un sertifika deposu ve kayıt defteri değişmedi (betik çıktısı PR'da).

---

### W-Faz 14 — Sürüm **v2.0.0**

**Görevler:**
- [ ] İzolasyonlu tespit matrisi (K-1'e göre).
- [ ] Gerçek uygulama turunun Sandbox'ta tekrarı (kurucuyla gelen uygulamalar dahil).
- [ ] Belgeler: Windows gereksinimleri, Sandbox ve Hyper-V kurulumu, kurucular, ağ, sorun giderme; destek matrisinin
      son hâli.
- [ ] CHANGELOG, sürüm `v2.0.0`; ajan paketi ve test uygulamaları sürüm sayfasında.

**Kabul kriterleri:**
- Sandbox modunda tespit matrisi izolasyonsuz moddakiyle aynı (± 1 madde).
- Sandbox açılış + ajan hazır < 60 sn.
- Android ve Windows (izolasyonsuz) matrisleri değişmedi.

---

## Ek A — Test Uygulamalarının Hata Takvimi

| Kimlik | Hata | Uygulama | Kanal | Eklendiği | Doğrulandığı |
|---|---|---|---|---|---|
| WT01 | Uzun girdide yakalanmamış istisna | AegisTargetWin | Çıkış kodu, Event Log 1026 | W3 | W5 |
| WT02 | Erişim ihlali (P/Invoke) | AegisTargetWin | NTSTATUS `0xC0000005`, Event Log 1000, döküm | W3 | W5 |
| WT03 | Donma düğmesi | AegisTargetWin | `IsHungAppWindow`, Event Log 1002 | W3 | W5 |
| WT04 | GDI/handle sızıntısı | AegisTargetWin | `GetGuiResources`, handle sayısı | W3 | W6 |
| WT05 | `%APPDATA%`'da düz parola | AegisTargetWin | Depolama taraması | W3 | W6 |
| WT06 | Kayıt defterinde (`HKCU`) düz parola | AegisTargetWin | Kayıt defteri taraması | W3 | W6 |
| WT07 | `OutputDebugString`'de parola | AegisTargetWin | `DBWIN_BUFFER` | W3 | W6 |
| WT08 | Gömülü sahte API anahtarı | AegisTargetWin | PE / .NET string'leri | W3 | W7 |
| WT09 | .NET debug derlemesi | AegisTargetWin | `DebuggableAttribute` | W3 | W7 |
| WT10 | Bozuk URI'de çökme | AegisTargetWin (protokol işleyicisi) | Çıkış kodu | W3 | W8 |
| WT11 | Bozuk dosyada çökme | AegisTargetWin (dosya ilişkilendirmesi) | Çıkış kodu | W3 | W8 |
| WT12 | Yeniden başlatmada bozuk durum dosyası | AegisTargetWin | Çökme | W3 | W8 |
| WT13 | Düz HTTP ile parola | AegisTargetWin | Ağ | W3 | W13 |
| WT14 | Bozuk sunucu yanıtında çökme | AegisTargetWin | Ağ kaosu | W3 | W13 |
| WN01 | Yığın taşması / tampon taşması | AegisTargetNative | `0xC00000FD` / `0xC0000409` | W3 | W5 |
| WN02 | ASLR, DEP, CFG kapalı derleme | AegisTargetNative | PE başlığı | W3 | W7 |
| Negatif | DPAPI ile korunan sır; Credential Manager'daki parola; bayrakları açık derleme | İkisi | Bütün kanallar | W3 | W6, W7 |

## Ek B — Gerçek Uygulama Turu Adayları

Son liste W9'da (K-4) lisans, boyut ve kararlılığa göre seçilir. Hepsi açık kaynaklıdır; yalnızca kendi bilgisayarımızda
test edilir ve bulgular sorumlu bildirim kurallarıyla ele alınır.

| Uygulama türü | Aday | Not |
|---|---|---|
| Win32 | Notepad++ | Scintilla tabanlı özel düzenleyici kontrolü |
| WinForms | ShareX | Çok pencereli |
| WPF | ScreenToGif | |
| WinUI 3 | Files | Paketli (MSIX) |
| Electron | Joplin | |
| Qt | KeePassXC | Parola yöneticisi: gizlilik oracle'ları için iyi negatif kontrol |
| JavaFX / Swing | JabRef (JavaFX), jEdit (Swing) | |
| Flutter | AppFlowy | |
| Avalonia | Doğrulanacak | |
| Sistem uygulaması | Hesap Makinesi (`windows-11-arm`) | Yalnızca okuma/gezinme testi |

## Ek C — Riskler

| # | Risk | Etki | Azaltma |
|---|---|---|---|
| WR1 | UIA ağacı büyük uygulamalarda yavaş | Keşif hızı düşer | Önbellekli okuma, derinlik/öğe/zaman sınırları |
| WR2 | GitHub'ın Windows makinelerinde iç içe sanallaştırma yok | Sandbox/Hyper-V testleri CI'da koşmaz | K-1 |
| WR3 | GitHub'da x64 istemci Windows yok | Windows 10/11 istemciye özgü sorunlar CI'da görünmez | `windows-11-arm` istemci davranışlarını kısmen kapsar; K-2 |
| WR4 | Yönetici isteyen parçalar | İzolasyonsuz modda bazı sinyaller eksik | W-K4; Sandbox içinde ajan yönetici |
| WR5 | Başlatıcı süreçler, tek örnekli ve paketli uygulamalar | Yanlış süreç izlenir | Pencere sahibi + süreç ağacı + AUMID (W4) |
| WR6 | Uygulama türlerinin erişilebilirlik kalitesi | Bazı uygulamalarda araç kör | Destek matrisi, kör mod, gerçek uygulama turu (W9) |
| WR7 | Smart App Control, Defender, kurumsal politikalar | Hedef ya da araç engellenir | `doctor`, belgeler, K-3 |
| WR8 | `wsb` belgeleri tutarsız | Sandbox başlatma kırılgan | Sürüm denetimi, `.wsb` yedek yolu |
| WR9 | Uzak ajan ağda açık port | Yetkisiz erişim | Token, varsayılan loopback, geniş adres için açık bayrak, SSH tüneli belgesi |
| WR10 | Kapsam genişliği | Süre uzar | W12 isteğe bağlı; destek matrisinde "en iyi çabayla" seviyesi |

## Ek D — Ölçümler (15 Aralık 2026)

GitHub makinelerinde comtypes ile Notepad üzerinde (geçici deneme dalları, silindi):

| Makine | Windows | Mimari | Oturum | UIA ağacı (önbellekli) | ValuePattern | Ekran görüntüsü | SLAT |
|---|---|---|---|---|---|---|---|
| `windows-2022` | Server 2022 Datacenter, build 20348 | x64 | Etkileşimli | 27 öğe, 56 ms | ✓ | 1024×768, gerçek içerik | Yok |
| `windows-2025` | Server 2025 Datacenter, build 26100 | x64 | Etkileşimli | 27 öğe, 15–25 ms | ✓ | 1024×768, gerçek içerik | Yok |
| `windows-11-arm` | Windows 11 Enterprise 25H2, build 26200 | ARM64 | Etkileşimli | 30 öğe, 53 ms | ✓ | 1024×768, gerçek içerik | Yok |

- `windows-2025`'te ayrıca `SendInput` ile tıklama ve klavye denendi, çalıştı; pencere ön plandaydı.
- Üç makinede de yönetici hesabı, %100 ölçek (96 DPI), en-US dil; `windows-11-arm`'da Smart App Control kapalı,
  Hesap Makinesi ve yeni Notepad kurulu, Sandbox özelliği var ama kapalı.
- Geliştirme bilgisayarı: Windows 11 Pro 26H2 x64, hipervizör açık, Windows Sandbox kurulu değil, `wsb` yok;
  `notepad.exe` yeni Notepad'i başka bir süreçte açıyor.
