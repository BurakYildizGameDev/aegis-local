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
