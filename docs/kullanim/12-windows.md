# Windows masaüstü uygulamalarını denemek

Araç uygulamanızı kopyalar, açar, gerçek fare ve klavyeyle kullanır; çökme, donma, sızıntı ve gizlilik sorunlarını
kanıtıyla raporlar.

> **Uyarı: koşu kendi masaüstünüzde çalışır (`isolation: none`).** Fare ve klavye koşu bitene kadar araçtadır. Araç
> yalnız hedef uygulamanın pencerelerine girdi gönderir, ama uygulamanın kendisi dosya silebilir, ileti gönderebilir
> ya da ayar değiştirebilir. Günlük bilgisayarınız yerine sanal makine, ayrı bir bilgisayar ya da CI koşucusu
> kullanın; gerçek hesapla oturum açmayın. Bu yüzden her koşu `--allow-unisolated` onayı ister.

## Hızlı başlangıç

1. Windows bağımlılığını kurun ve makineyi denetleyin:

   ```powershell
   uv sync --extra windows
   uv run aegis doctor --platform windows
   ```

   `doctor` Windows sürümünüzün destek düzeyini ve koşuyu bozacak durumları yazar: kilitli ekran, uzak masaüstü,
   bekleyen yeniden başlatma, Smart App Control, AppLocker/WDAC, denetimli klasör erişimi.

2. Uygulamayı ve açık belgelerinizi kapatın, sonra koşuyu başlatın:

   ```powershell
   uv run aegis run --platform windows --artifact .\uygulama_klasoru --app-id Uygulama.exe `
     --allow-unisolated --duration 300
   ```

3. `reports\<koşu>\report.html` dosyasını açın ([raporu okumak](03-raporu-okumak.md)). Durdurmak için Ctrl+C'ye bir kez
   basın; rapor yine yazılır.

CI için hazır iş akışı: [docs/ornekler/github-actions-windows.yml](../ornekler/github-actions-windows.yml).
Uygulamayı başka bir makinede ya da sanal makinede koşmak için: [uzak ajan](11-uzak-ajan.md#windows-ajanı).

## Neler destekleniyor

| Windows | Durum |
|---|---|
| Windows 11 25H2, 26H2; Windows Server 2022, 2025 | Test edildi |
| Windows 11 24H2, 26H1; Windows 10 22H2; Enterprise LTSC 2021, 2024 | En iyi çabayla |
| Windows 11 23H2 ve öncesi; Windows 10 21H2 ve öncesi (LTSC 2021 hariç); Server 2019 ve öncesi | Desteklenmiyor: `doctor` uyarır, koşu engellenmez |
| Windows 11 SE, S modu, Windows 7 ve 8.1 | Çalışmaz |

x64 ve ARM64 makineler test edilir. Windows 11'in otomatik testi ARM64'tedir; x64 Windows 11 için GitHub'da makine yok.

| Uygulama türü | Ekranı okuma |
|---|---|
| WPF, WinUI 3, UWP, Win32 | İyi |
| WinForms, Electron, WebView2, Qt 5.11+, JavaFX, Java Swing, Avalonia | Kısmen: bazı pencereler ya da özel kontroller atlanabilir |
| Flutter | Sınırlı: bazı açılışlarda ekranın az bir kısmı okunur; yazılan metin geri okunmaz, uzunluk kuralı (`INP-LEN-001`) çalışmaz |
| Oyunlar, DirectX/OpenGL, Unity, Unreal | Yok: [kör mod](#uygulama-türleri-ve-kör-mod) |

| Kurulum biçimi | Durum |
|---|---|
| `.exe` ya da klasör (taşınabilir), kurulu `.exe`, kurulu paket uygulaması (AUMID) | Çalıştırılır |
| `.msi`, `.msix`, `.appx`, `.msixbundle`, `.appxbundle` | [`--allow-install`](#kurucular) ile kurulur, koşudan sonra kaldırılır; yoksa yalnızca [statik analizden](#statik-analiz) geçer |
| Kurucu `.exe` (setup) | Kurulmaz |

## Kurucular

MSI ve MSIX dosyaları ek bir onayla kurulup test edilir:

```powershell
aegis run --platform windows --artifact Kurulum.msi --allow-unisolated --allow-install
```

**Bunu yalnız silebileceğiniz bir makinede yapın** (sanal makine, CI makinesi): kurucu istediği kodu çalıştırabilir.

- Uygulama ya da başka bir sürümü zaten kuruluysa araç hiçbir şeye dokunmadan durur.
- Koşu bitince ya da başlayamazsa uygulama kaldırılır. Araç zorla kapatılırsa uygulama kurulu kalır;
  `aegis doctor --platform windows` bunu gösterir, `aegis doctor --restore reports/<koşu dizini>` kaldırır.
- Birden çok program kuruluyorsa hangisinin açılacağını `--app-id Uygulama.exe` ile seçin.
- Bütün kullanıcılara kurulan MSI için aracı yönetici olarak başlatın.
- İmzasına güvenilmeyen MSIX kurulmaz ve araç sertifika eklemez. Kendi imzaladığınız test paketi için sertifikayı test
  makinesinin "Güvenilen Kişiler" deposuna siz ekleyin.
- MSIX'in ayrı bağımlılık paketleri (VCLibs, Windows App Runtime) varsa onları önceden siz kurun; araç yalnız verdiğiniz
  dosyayı kurar.
- Uzak ajanda izni ajanı başlatan verir: `aegis agent serve … --allow-install`.
- `aegis replay` ve `aegis minimize` kurucu çalıştırmaz.

## Ağ trafiği

```powershell
uv sync --extra windows --extra network        # mitmproxy'yi kurar (bir kez)
aegis run --platform windows --artifact .\Uygulama --allow-unisolated --enable-proxy
```

Proxy yalnız test edilen uygulamaya verilir. Windows'un proxy ayarı ve sertifika deposu değişmez, yönetici hakkı gerekmez.
`--enable-proxy-chaos` sunucu yanıtlarını bozarak da dener. Raporun nasıl okunacağı: [ağ kaydı](06-ag-kaydi.md).

- .NET (5 ve sonrası), Java, Electron ve WebView2 uygulamaları proxy'yi kullanır. .NET Framework ve WinINET/WinHTTP
  kullanan uygulamalarda rapor "akış yok" yazar.
- HTTPS çoğu uygulamada çözülmez, çünkü araç Windows'a sertifika eklemez. Bağlantı bozulmaz, içerik görünmeden geçer.
- Uzak ajanla çalışmaz; aracı test makinesinde çalıştırın.
- ARM64'te x64 Python gerekir (`uv python install cpython-3.12-windows-x86_64-none`).

## Bilinen sınırlar

- Sekmeli uygulamalarda keşif çok sayıda sekme açabilir; bellek artışı bulgusunu (`PERF-MEM-001`) sızıntı saymadan önce
  sekmeleri kapatınca belleğin düşüp düşmediğine bakın.
- Her hata her koşuda bulunmaz. Önemli bir sürümden önce farklı `--seed` değerleriyle birkaç koşu yapın.
- Çok sekmeli ayar pencereleri keşif süresinin büyük bölümünü alabilir; bazı pencereler hiç açılmayabilir. Raporun
  kapsam bölümü hangi pencerelerin görüldüğünü yazar.
- Uygulamanın eski bir koşudan (ya da sizden) kalan kayıt defteri değerleri silinmez. Düzelttiğiniz bir parola sızıntısı
  yine görünüyorsa `HKCU\Software\<uygulama>` altındaki eski değeri silip yeniden deneyin.
- [Ağ yakalama](#ağ-trafiği) proxy ayarını ortamdan okuyan uygulamalarda çalışır; paketli uygulamalarda (MSIX) çalışmaz.
- Uygulama Windows Sandbox'ta ya da sanal makinede otomatik açılmaz; yalıtımı siz sağlarsınız.
- Yönetici olarak çalışan uygulama için aracı da yönetici olarak başlatmanız gerekir. UAC onayı otomatikleştirilmez.
- Ekran kilitlenir ya da uzak masaüstü penceresi küçültülürse koşu sürmez.
- Birden çok monitörlü düzen otomatik testlerde denenmez; sorun çıkarsa tek monitörle koşun.

## Uygulamayı vermek

Taşınabilir uygulamalar için `.exe` içeren klasörü, kurulu uygulamalar için `.exe` yolunu verebilirsiniz.
Paket uygulamalarında InstallLocation klasörüyle AUMID ve `platform.windows.launch: aumid` kullanılır.
MSI/MSIX/AppX kurucuları için [Kurucular](#kurucular) bölümüne bakın.

Masaüstü ya da Başlat menüsü kısayolu (`.lnk`) da verilebilir; kısayoldaki argümanlar ve çalışma klasörü kullanılır.
`platform.windows.launch: shell` ayarıyla yalnız programın adı yeter (Windows'un App Paths kaydındaki programlar):
`--artifact notepad++.exe`. Doğrudan bir `.exe` göstermeyen kısayollarda ve uzak ajanda `.exe` yolunu verin.

Taşınabilir uygulama klasörlerinde CLEAR_DATA ve REINSTALL kullanılabilir. Kurulu `.exe` verisini silmek
için ayrıca `--allow-clear-data` gerekir; yalnızca `app_data_paths` altında izin verilen yollar silinir.
BACK önce iptal düğmesini, sonra Esc'i, gerekirse pencere kapatmayı dener. Yabancı pencere ön plandaysa
yalnızca hedefi öne getirir.

Çökme, donma ve çıkış nedeni W5 ile, telemetri ve gizlilik W6 ile,
statik analiz W7 ile, saldırı yüzeyi ve Windows stresi W8 ile etkindir.
UIPI nedeniyle yönetici olarak çalışan uygulama, araç da yönetici değilse başlatılamaz.

## Bulguyu yeniden üretmek

```powershell
aegis replay reports\<koşu> --until F-0003 --attempts 3 --allow-unisolated     # kaç denemede yine oluyor
aegis minimize reports\<koşu> --finding F-0003 --allow-unisolated              # en kısa adım dizisi
aegis replay reports\<koşu> --until F-0003 --artifact .\yeni-surum --allow-unisolated   # düzeldi mi
aegis diff reports\<eski-koşu> reports\<yeni-koşu>                             # yeni / kapanan / süren
```

`replay` ve `minimize` gerçek masaüstüne girdi gönderir; `run` gibi açık onay ister. Kurulum akışında sır varsa özgün
yapılandırmayı `--config` ile verin. Her deneme uygulamanın verisini sıfırlar: taşınabilir klasörde kopya üzerinde
çalışır, kurulu `.exe` için `--allow-clear-data` gerekir; veriyi silmeden denemek için `--reset none` kullanın.

## Statik analiz

`aegis static` uygulamayı çalıştırmadan inceler; Windows bağımlılığı (`--extra windows`) gerekir ama Windows
gerekmez: aynı girdi Linux'ta da aynı bulguları verir.

```powershell
aegis static --artifact .\uygulama\          # taşınabilir klasör
aegis static --artifact Kurulum.msi --format json,html,sarif
aegis static --artifact Paket.msixbundle --platform windows
```

Platform uzantıdan seçilir (`.exe`, `.dll`, `.msi`, `.msix`, `.appx`, `.msixbundle`, `.appxbundle` ya da bunları
içeren klasör; Electron uygulamasında `resources/app.asar` klasörle birlikte incelenir); `--platform android|windows` ile zorlanabilir. `aegis run --platform windows` de
`static.enabled` açıksa koşudan önce aynı analizi yapar (`.exe` verildiyse klasörüyle birlikte).

| Kural | Ne zaman |
|---|---|
| `STATIC-WIN-001` | ASLR yok (`DYNAMIC_BASE` yok ya da yeniden konumlandırma tablosu silinmiş) |
| `STATIC-WIN-002` | 64 bit ikilide `HIGH_ENTROPY_VA` yok |
| `STATIC-WIN-003` | DEP/NX yok |
| `STATIC-WIN-004` | Control Flow Guard yok (salt IL .NET derlemelerinde aranmaz) |
| `STATIC-WIN-005` | 32 bit x86'da SafeSEH yok |
| `STATIC-WIN-006` | Authenticode imzası yok (bilgi) |
| `STATIC-WIN-008` | .NET derlemesi Debug yapılandırmasında |
| `STATIC-WIN-009` | `strcpy`, `sprintf` gibi sınır denetimsiz içe aktarmalar |
| `STATIC-WIN-010` | Manifest `requireAdministrator` istiyor |
| `STATIC-WIN-011`, `012` | MSIX `runFullTrust`; geniş kısıtlı yetkiler |
| `STATIC-WIN-013`, `014` | Electron `nodeIntegration`/`contextIsolation: false`; `webSecurity: false` |
| `STATIC-WIN-015` | MSI'da yükseltilmiş haklarla çalışan ertelenmiş özel eylem |
| `STATIC-WIN-016` | Authenticode imza sertifikasının süresi geçmiş (imza doğrulanmaz) |

İkililerden, .NET kullanıcı dizgelerinden, manifestlerden, Electron betiklerinden ve MSI tablolarından çıkarılan
dizgeler sır tarayıcıdan geçer (`STATIC-SECRET-*`). URL'ler, MSIX protokolleri ve dosya türleri ipucu olarak
`static/hints.json`'a yazılır.

Uygulamanın kendi ikilileri çalışma zamanından ayrılır: şirket adı "Microsoft Corporation" olanlar, `System.*.dll`,
`Microsoft.*.dll`, VC++ ve .NET çalışma zamanı ile Chromium/Electron dosyaları kurallara girmez. Kardeş `.dll`'si olan
.NET başlatıcısına (apphost) sertleştirme kuralları uygulanmaz. Paketler diske açılmaz; boyut, üye sayısı ve iç içe
derinlik sınırlıdır, yol geçişi içeren paket atlanır. MSI içindeki MSZIP ve LZX CAB'ler açılır; Quantum ve MSI'ın
dışındaki CAB'ler "eksik analiz" olarak bildirilir. İmzalı MSIX paketinde (kurulu paket klasöründe ya da
`.msix` içinde `AppxSignature.p7x` varsa) imza paket düzeyindedir; içindeki ikililere `STATIC-WIN-006` yazılmaz.

## Çökme, donma ve WER

- **Çıkış kodu ve NTSTATUS çözümleme:** Hedef süreç araç dışında sonlandığında çıkış kodu `ntstatus.describe()` ile
  çözümlenir ve her zaman `EXIT_INFO` olayı üretilir (`0xE0434352` .NET CLR istisnası → `CRASH_MANAGED`;
  `0xC0000005`, `0xC0000409`, `0xC00000FD`, `3` gibi native/abort kodları → `CRASH_NATIVE`; diğer araç dışı
  sonlanmalar → `PROCESS_DIED`).
- **Event Log (`Application` kanalı):** Sürücü kurulumda son `EventRecordID` değerini alır; süreç öldüğünde yalnızca
  koşu sonrasında oluşan `1000` (`Application Error`), `1026` (`.NET Runtime` yığın metni) ve `1002` (`Application Hang`)
  kayıtlarını `wevtutil` üzerinden artımlı okur (en fazla 10 sn bekler).
- **Donma (`ANR`) algılama:** Hedefin ön plan penceresi UI Automation çağrısı yapılmadan `IsHungAppWindow` ve en
  çok 250 ms bekleyen `SendMessageTimeoutW(WM_NULL, SMTO_ABORTIFHUNG)` ile yoklanır (UIA zaman aşımı sırasında da
  çalışır). Pencere 5 saniye yanıt vermezse donma süresince tek bir `ANR` olayı üretilir.
- **WER `DontShowUI=1` (guard'lı):** Yabancı pencere sayılan WER "çalışmayı durdurdu" diyaloğuna girdi göndermek yerine
  `HKCU\Software\Microsoft\Windows\Windows Error Reporting\DontShowUI` değeri koşu boyunca `1` yapılır, özgün
  durum `windows_state_guard.json` dosyasına `fsync` ile yazılır ve teardown sırasında geri yüklenir.
- **WER `LocalDumps` (yalnızca yönetici):** Araç yükseltilmiş (admin) yetkiyle çalışıyorsa
  `HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\<exe>` (`DumpFolder = <run_dir>/dumps`,
  `DumpCount = 2`, `DumpType = 1`) kurulur ve teardown'da silinir; standart kullanıcıda kayıt defterine dokunulmaz ve
  `wer_local_dumps_disabled` teknik bildirimi yazılır.
  **Dökümleri paylaşmayın:** döküm dosyası uygulamanın belleğinden parça içerir (parola, oturum jetonu olabilir).
  `<run_dir>/dumps` rapora ve kanıt paketine eklenmez; koşu klasörünü başkasıyla paylaşacaksanız bu klasörü silin.
- **UAC manifest uyarısı:** Hedef `.exe`'nin gömülü manifesti salt okunur biçimde incelenir; `requireAdministrator`
  varsa `preflight` sırasında `uac` uyarısı verilir.

## Telemetri ve gizlilik

- **Tutamaç ve GUI nesneleri (`PERF-HANDLE-001`):** Telemetri süreç ailesinin çekirdek tutamacı, GDI ve USER nesne
  sayılarını toplar. Bir seride son 3 ölçümün en düşüğü, tabandan GDI/USER için en az 100, tutamaç için en az 1000
  yüksekse olası sızıntı bildirilir. Sürecin ilk 10 sn'si taban sayılmaz; tek seferlik sıçramalar bulgu değildir.
  Tutamaçta artış tekrarlanmalıdır: bir kez büyüyüp sabit kalan havuz, iş parçacığı patlaması ve yeni alt
  süreçlerin getirdiği tutamaçlar sayılmaz.
  Bellek trendi (`PERF-MEM-001`) Windows'ta Private Bytes ile ölçülür.
- **Depolama (`PRIV-STORE-001/002`):** Form gönderiminden sonra, belirli aralıklarla ve koşu sonunda girilen
  canary'ler ve setup flow sırları UTF-8 ve UTF-16LE olarak aranır:
  - `platform.windows.privacy_scan_paths` (varsayılan `%APPDATA%\{app}`, `%LOCALAPPDATA%\{app}`,
    `%USERPROFILE%\AppData\LocalLow\{app}`, `%PROGRAMDATA%\{app}`);
  - taşınabilir uygulamanın kopya klasörü ve `%TEMP%` (bu ikisinde yalnızca koşu sırasında yazılan dosyalar);
  - `HKCU` altında `platform.windows.privacy_registry_keys` (varsayılan `Software\{app}`), yalnızca okunarak.

  DPAPI ile şifrelenmiş veri ve Windows Kimlik Bilgisi Yöneticisi bulgu üretmez. Sınırlar: dosya 20 MB, tarama
  200 MB, 5000 dosya; aşılanlar raporda "atlandı" olarak yazılır.
- **Loglar (`PRIV-LOG-001/002/003`):** `OutputDebugString` çıktısı (DBWIN) ve Event Log `Application` kanalı izlenir.
  DebugView ya da bir hata ayıklayıcı açıksa DBWIN yakalaması açılamaz; rapor `dbwin_unavailable` teknik bildirimini
  gösterir. DBWIN metni ANSI'dir: Türkçe karakterler `?` görünebilir (ASCII canary'ler etkilenmez).

## Saldırı yüzeyi ve stres

Keşiften önceki bileşen fazında uygulama, dışarıdan verilebilecek girdilerle yeniden başlatılır. Koşu süresinin
`platform.windows.surface.budget_ratio` kadarı (varsayılan %10) buna ayrılır:

- **Komut satırı:** Statik analizin bulduğu bayraklar (`--x`, `/x`) ve `platform.windows.surface.flags` boş, uzun,
  bozuk ve yol değerleriyle denenir. `argv_deny` listesindeki sözcükleri içeren bayraklar (`register`, `install`,
  `uninstall`, `delete`, `reset`…) hiç denenmez: sistemi ya da kullanıcı verisini değiştirebilirler.
- **Protokol (URI):** `HKCU`/`HKLM\Software\Classes` altında uygulamayı işaret eden şemalar, MSIX manifesti ve
  koddaki `şema://` dizgeleri bozuk adreslerle açılır.
- **Dosya ilişkilendirmesi:** Uygulamanın açtığı uzantılar için boş, kesik, çok büyük, yanlış kodlamalı örnek
  dosyalar koşu klasöründe üretilir ve uygulamaya verilir.

Bu sırada çökme `CMP-CRASH-001` olarak raporlanır ve hangi girdinin çökerttiği açıklamada yazar. Kayıt defteri yalnız
okunur. Uygulamanın kendi giriş noktası ağaçları koşudan önce kaydedilir ve sonunda geri yüklenir; çok büyük bir
ağaç kaydedilmez ve dokunulmaz.

Stres fazı Android senaryolarına ek olarak pencereyi uç boyutlara getirir, DPI değişimi bildirir, açık/koyu temayı
değiştirip geri alır, ikinci örneği başlatır, panodan uzun ya da bozuk metin yapıştırır ve iş nesnesiyle bellek
sınırı uygular. Olasılıklar `stress.*_probability`, ayrıntılar `platform.windows.stress` altındadır
([ayarlar](ayarlar.md)). Tema değişimi kayıt defteri guard'ıyla yapılır; koşu yarıda kalırsa
`aegis doctor --restore` onu da geri yükler.

## Electron ve WebView2

Electron, CEF ve WebView2 uygulamalarında web içeriğinin UI Automation ağacı bazen yalnızca bir erişilebilirlik
istemcisi algılandığında kurulur. `platform.windows.chromium_accessibility` ayarı (`auto` varsayılan, `always`,
`never`) hedef süreci `--force-renderer-accessibility` bayrağı ve yalnızca başlatılan sürece verilen
`WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--force-renderer-accessibility` ortam değişkeniyle çalıştırır:

- **`auto`:** Ağaçta ilk kez bir Chromium web görünümü (`Chrome_RenderWidgetHostHWND` veya
  `Chrome` çatılı Pane/Document) görüldüğünde ekrandaki etkileşimli öğe sayısı 3'ten azsa uygulama bu bayrak ve
  ortam değişkeniyle bir kez yeniden başlatılır (`chromium_accessibility` teknik olayı yazılır); sonraki
  başlatmalarda da aynı ekler korunur.
- **`always`:** Kurulumdan başlayarak her `.exe` başlatmasına eklenir.
- **`never`:** Ek argüman veya ortam değişkeni kullanılmaz.

AUMID ile başlatılan paket uygulamalarına komut satırı bayrağı eklenemediği için bu mekanizma uygulanmaz ve
`chromium_accessibility` olayı `reason: aumid` ile kaydedilir.

## Uygulama türleri ve kör mod

Aracın ekranı görmesi uygulamanın UI Automation desteğine bağlıdır. Rapor uygulama türünü statik analizden tanır
(`ui_frameworks`: Electron, CEF, WebView2, WPF, WinForms, Avalonia, WinUI, Qt, Flutter, JavaFX, Swing). Raporun
"UI ağacı" satırı (`report.json`'da `coverage.ui_tree`) şunları verir: hedef ekran sayısı, ağacı okunamayan (kör)
ekran sayısı, ekran başına etkileşimli öğe medyanı ve metni ya da ipucu olan öğelerin oranı. Türlere göre ölçülen
sonuçlar [Windows yol haritasının](../tdd/5_AegisLocal_Yol_Haritasi_Windows.md) §1.5 destek matrisindedir.

- **Kör mod:** Hedef pencerede çerçeve dışında etkileşimli öğe yoksa (oyun, tuval, Flutter'ın boş semantik ağacı)
  ekran görüntü özetiyle ayırt edilir ve keşif hedef pencerenin içine kurulan koordinat ızgarasıyla sürer.
  Çökme, donma ve sızıntı yine yakalanır; rapor "UI ağacı okunamadı" sınırlamasını yazar.
- **Başka pencereye dokunmama:** Her fare eyleminden önce noktadaki en üst pencereye bakılır; hedef sürece ait
  değilse eylem gönderilmez (`OUTSIDE_TARGET`). Uygulamanın açtığı tarayıcı, posta istemcisi ya da Explorer hedef
  sayılmaz. Uygulama kendi penceresini açtıysa, kapandıktan sonra geride bıraktığı başka bir program (Paint gibi)
  da hedef sayılmaz. Bu yüzden açılış ekranı gösterip işi başka klasördeki bir exe'ye devreden başlatıcıyı
  değil, asıl exe'yi verin.
- **Java Swing/AWT:** Swing arayüzü UIA'ya boş görünür; araç onu Java Access Bridge ile okur
  (`platform.windows.java_access_bridge`, varsayılan `auto`). Uygulamanın kullandığı Java'da `jdk.accessibility`
  modülü ve köprü DLL'leri varsa uygulama bir kez köprü açık olarak yeniden başlatılır. Ayar yalnız bu sürecin
  ortamına girer, kullanıcı ayarınız değişmez. Yoksa (Java 8, 32 bit JVM, küçültülmüş çalışma zamanı) uygulama kör
  modla koşar ve neden `java_access_bridge` teknik kaydına yazılır. Uygulama başka bir Java ile alt süreç başlatıp
  çöküyorsa ayarı `never` yapın.
- **Adsız giriş denetimleri:** Adı olmayan ComboBox, Edit, Spinner ya da Slider'a solundaki ya da hemen üstündeki
  etiket ipucu olarak verilir (`label_inferred`). `explore.avoid` kalıpları bu ipucuna da uyar. Örneğin arayüz dili
  kutusundan kaçınmak için etiketiyle eşleşen bir kalıp yazılabilir.

## Yarıda kalan koşu

Aegis koşu sırasında çöker ya da kapatılırsa (Ctrl+C iki kez, görev yöneticisi, elektrik kesintisi) kayıt
defterine yazdığı ayarlar (`DontShowUI`, yöneticiyseniz `LocalDumps`) geri yüklenmemiş kalabilir. `DontShowUI=1`
kalırsa Windows tüm uygulamaların "çalışmayı durdurdu" penceresini gizler. Aegis bunu hatırlar:

- Sonraki `aegis run --platform windows` başlamadan durur ve hangi koşu klasörünün geri yüklenmesi gerektiğini yazar.
- `aegis doctor --platform windows` geri yüklenmemiş koşuları listeler (çıkış kodu 4).
- Geri yüklemek için:

```powershell
aegis doctor --restore reports\<koşu klasörü>
aegis doctor --check-clean reports\<koşu klasörü>   # kayıt defteri özgün değerlerinde mi?
```

Yönetici koşusunda kurulan `LocalDumps` anahtarını geri yüklemek için `--restore`'u da yönetici olarak çalıştırın.

## Sık sorunlar

- **SmartScreen / MOTW (Mark of the Web):** İnternetten indirilen sıkıştırılmış arşivler ya da çalıştırılabilir
  dosyalar ilk açılışta SmartScreen uyarısına takılabilir. Arşivi açmadan önce PowerShell ile engellemeyi kaldırın:

```powershell
Unblock-File -Path .\uygulama.zip
```

- **UIPI (Yönetici olarak çalışan hedef):** Hedef uygulama yüksek bütünlük düzeyinde (yönetici) açılırsa, standart
  kullanıcı olarak çalışan `aegis` pencereye girdi (`SendInput`) gönderemez ve kurulum/başlatma durur. Hedefi
  normal yetkiyle başlatın ya da aynı yetki düzeyinde koşun.
- **Açık uygulama örneği varken koşunun durması:** Hedef uygulamanın önceki bir örneği zaten açıksa
  preflight bunu engelleyici (blocker) olarak bildirir; koşuyu başlatmadan önce hedef uygulamanın açık pencerelerini
  ve süreçlerini kapatın.
- **`.NET` yayın klasöründe `createdump.exe`:** Tek klasör `.NET` yayınlarında ana `.exe` yanında `createdump.exe`
  bulunabilir. Sürücü bunu otomatik olarak yok sayar; klasörde birden fazla uygulama `.exe` dosyası varsa
  `--app-id <dosya.exe>` verin.
- **DPI ölçekleme:** Sürücü süreç başlangıcında Per-Monitor V2 DPI farkındalığını etkinleştirir. Ekran ölçeği
  %100 dışında (ör. %125 veya %150) ise koordinatlar ve ekran görüntüsü yine fiziksel piksel olarak hizalanır;
  oturum içi ani ölçek değişikliği yapılırsa hedefi yeniden başlatın.
- **Windows 11 ön plan kilidi ve OOBE (`WWAHost.exe`):** Windows 11 üzerinde başka bir pencere veya `WS_EX_TOPMOST`
  durumundaki ilk kurulum (`WWAHost.exe` / `CloudExperienceHost`) ekranı masaüstünü kilitleyebilir. Sürücü
  `activate()` sırasında `AttachThreadInput`, `SetWindowPos` ve `SwitchToThisWindow` yedeklerini dener; `launch()`
  3 sn boyunca yeniden etkinleştirir ve başarısız olursa `activate_failed` teknik bildirimi üretir. Koşu öncesi
  açık OOBE/sistem sihirbazlarını kapatın.
