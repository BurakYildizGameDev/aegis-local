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

Windows'ta proxy/ağ yakalama W13 kapsamındadır. Çökme ve donma ayrıntıları W5, ek telemetri W6 kapsamındadır.
UIPI nedeniyle yönetici olarak çalışan uygulama, araç da yönetici değilse başlatılamaz.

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
