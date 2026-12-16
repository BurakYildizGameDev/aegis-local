# Windows masaüstü uygulamalarını denemek

Windows sürücüsü Windows 10/11 masaüstünde UI Automation ve gerçek fare/klavye girdisi kullanır.
Kurulumdan sonra Windows bağımlılığını ekleyin:

```powershell
uv sync --extra windows
```

`isolation: none` gerçek masaüstünü kullandığından çalıştırmayı açıkça onaylayın. Koşu boyunca fare ve
klavyeyi kullanmayın; ön plan doğrulaması yanlış pencereye girdi gönderilmesini önler.

```powershell
aegis run --platform windows --artifact .\test-targets\windows\AegisTargetWin\out\win-x64\buggy `
  --app-id AegisTargetWin.exe `
  --allow-unisolated --duration 60
```

Taşınabilir uygulamalar için `.exe` içeren klasörü, kurulu uygulamalar için `.exe` yolunu verebilirsiniz.
Paket uygulamalarında InstallLocation klasörüyle AUMID ve `platform.windows.launch: aumid` kullanılır.
MSI/MSIX/AppX kurucuları çalıştırılmaz; `launch: shell` W9'a bırakılmıştır.

Taşınabilir uygulama klasörlerinde CLEAR_DATA ve REINSTALL kullanılabilir. Kurulu `.exe` verisini silmek
için ayrıca `--allow-clear-data` gerekir; yalnızca `app_data_paths` altında izin verilen yollar silinir.
BACK önce iptal düğmesini, sonra Esc'i, gerekirse pencere kapatmayı dener. Yabancı pencere ön plandaysa
yalnızca hedefi öne getirir.

Windows'ta proxy/ağ yakalama W13 kapsamındadır. Çökme, donma ve çıkış nedeni W5 ile etkindir; ek telemetri ve gizlilik W6 kapsamındadır.
UIPI nedeniyle yönetici olarak çalışan uygulama, araç da yönetici değilse başlatılamaz.

## Çökme, donma ve WER

- **Çıkış kodu ve NTSTATUS çözümleme:** Hedef süreç araç dışında sonlandığında çıkış kodu `ntstatus.describe()` ile
  çözümlenir ve her zaman `EXIT_INFO` olayı üretilir (`0xE0434352` .NET CLR istisnası → `CRASH_MANAGED`;
  `0xC0000005`, `0xC0000409`, `0xC00000FD`, `3` gibi native/abort kodları → `CRASH_NATIVE`; diğer araç dışı
  sonlanmalar → `PROCESS_DIED`).
- **Event Log (`Application` kanalı):** Sürücü kurulumda son `EventRecordID` değerini alır; süreç öldüğünde yalnızca
  koşu sonrasında oluşan `1000` (`Application Error`), `1026` (`.NET Runtime` yığın metni) ve `1002` (`Application Hang`)
  kayıtlarını `wevtutil` üzerinden artımlı okur (en fazla 10 sn bekler).
- **Donma (`ANR`) algılama:** Hedefin ön plan penceresi UI Automation çağrısı yapılmadan `IsHungAppWindow` ve 5 sn
  zaman aşımlı `SendMessageTimeoutW(WM_NULL, SMTO_ABORTIFHUNG)` ile yoklanır (UIA zaman aşımı sırasında da çalışır).
  5 saniyeyi aşan donmalarda donma süresince tek bir `ANR` olayı üretilir.
- **WER `DontShowUI=1` (guard'lı):** Yabancı pencere sayılan WER "çalışmayı durdurdu" diyaloğuna girdi göndermek yerine
  `HKCU\Software\Microsoft\Windows\Windows Error Reporting\DontShowUI` değeri koşu boyunca `1` yapılır, özgün
  durum `windows_state_guard.json` dosyasına `fsync` ile yazılır ve teardown sırasında geri yüklenir.
- **WER `LocalDumps` (yalnızca yönetici):** Araç yükseltilmiş (admin) yetkiyle çalışıyorsa
  `HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\<exe>` (`DumpFolder = <run_dir>/dumps`,
  `DumpCount = 2`, `DumpType = 1`) kurulur ve teardown'da silinir; standart kullanıcıda kayıt defterine dokunulmaz ve
  `wer_local_dumps_disabled` teknik bildirimi yazılır.
- **UAC manifest uyarısı:** Hedef `.exe`'nin gömülü manifesti salt okunur biçimde incelenir; `requireAdministrator`
  varsa `preflight` sırasında `uac` uyarısı verilir.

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
