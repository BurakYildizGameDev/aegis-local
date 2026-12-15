# 0011 — Windows ajan mimarisi, izolasyon modları ve UIA katmanı

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-15 |
| **Faz** | W-Faz 0 |
| **İlgili** | TDD-1 §12.3, §19; Doküman 3 Faz 15–17; Doküman 5; ADR 0002 |

## Bağlam

- UI Automation, hedef uygulamayla **aynı masaüstü oturumunda** çalışmak zorundadır. Hedef Windows Sandbox'ta ya da bir
  Hyper-V VM'inde çalışırken host'taki araç onun penceresini göremez.
- Sürücü arayüzü baştan serileştirilebilir tasarlandı (ADR 0002): 19 metot, girdi ve çıktılar Pydantic modelleri.
- TDD-1 UIA için pywinauto'yu öngörüyordu. pywinauto'nun son sürümü 0.6.9 (6 Ocak 2025); UIA'ya doğrudan erişen
  comtypes etkin (1.5.0, 9 Kasım 2026).
- 15 Aralık 2026'da GitHub'ın üç Windows makinesinde (`windows-2022`, `windows-2025`, `windows-11-arm`) comtypes ile
  denendi: üçü de etkileşimli oturumda (`runneradmin`, console) koşuyor; Notepad'in bütün ağacı önbellekli tek çağrıyla
  15–56 ms'de okundu; ValuePattern ile yazma, ekran görüntüsü (1024×768, gerçek içerik) ve `IsHungAppWindow` çalıştı,
  `windows-2025`'te `SendInput` ile tıklama ve klavye de. Hiçbirinde iç içe sanallaştırma yok (SLAT kapalı).
- Windows Sandbox ve Hyper-V Home sürümünde yok; kullanıcıların önemli bir kısmı Home kullanıyor.
- Windows 11 24H2'den beri Windows Sandbox'ın `wsb` komut satırı aracı var (`start`, `exec`, `ip`, `share`, `stop`).
- Geliştirme makinesinde (Windows 11 Pro) yeni Notepad, `notepad.exe` başlatıcısından farklı bir süreçte açılıyor.

## Karar

1. **Ajan + RPC.** Windows sürücüsü (`WindowsDriver`) hedefle aynı oturumda çalışır. İzolasyonlu modlarda Sandbox/VM
   içindeki `aegis agent serve` onu JSON-RPC 2.0 ile TCP üzerinden sunar; host'taki motor `RpcDriverClient` kullanır.
   Büyük dosyalar paylaşılan klasörden aktarılır, RPC yalnızca göreli yol döner. Her koşu yeni token; ajan yalnızca
   loopback'te ya da sanal ağ arayüzünde dinler.
2. **İzolasyon modları:** `none` (aynı süreç, RPC yok; açık onay ister), `sandbox` (varsayılan hedef mod), `hyperv`
   (checkpoint'li) ve `remote` (ajan kullanıcının kendi sanal makinesinde ya da ayrı bir bilgisayarda; motor ona ağdan
   bağlanır, sıfırlama için kullanıcının verdiği komut çalışır). `remote` Home kullanıcılarının ve Linux/macOS'taki
   motorun yoludur. `none` GitHub'ın her işte sıfırdan gelen makinelerinde CI için kullanılır.
3. **Sandbox `wsb` ile yönetilir.** Ajan `wsb exec` ile kullanıcı oturumunda başlatılır (UIA için gerekli), adres
   `wsb ip` ile alınır. `wsb` yoksa `.wsb` dosyası + `LogonCommand` yoluna düşülür.
4. **UIA katmanı comtypes ile doğrudan.** Ağaç önbellek isteğiyle (`CacheRequest` + `FindAllBuildCache`) tek seferde
   okunur. Girdi `SendInput` (ctypes) ile. pywinauto kullanılmaz. COM ve Win32 çağrıları yalnızca `drivers/windows/`
   altındadır (`lint-imports` sözleşmesi).
5. **Hedef süreç takibi** yalnızca başlatılan PID'e dayanmaz: pencere sahibi süreç ve süreç ağacı birlikte izlenir.
6. **Yönetici yetkisi isteyen parçalar** (WER LocalDumps, mitmproxy `local` modu) yetki yoksa devre dışı kalır ve rapora
   sınırlama yazılır; koşu durmaz.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| pywinauto (UIA backend) | 2025'ten beri yeni sürüm yok; öğe başına COM çağrısı büyük ağaçlarda yavaş; ihtiyacımızın küçük bir kısmı |
| `uiautomation` paketi | comtypes üzerine kurulu ek bir katman; son sürümü Ağustos 2025; önbellekli okumayı yine kendimiz yazmamız gerekir |
| WinAppDriver / Appium Windows | Microsoft'un geliştirmesi durdu; ayrı bir sunucu ve geliştirici modu ister |
| Host'tan RDP/VM konsolu üzerinden otomasyon | UIA oturum sınırını aşamaz; görüntü tabanlı olur |
| gRPC | ADR 0002'deki gerekçe: Pydantic → JSON yeterli, ek derleme adımı ve bağımlılık getirir |
| Home kullanıcılarına yalnızca `none` sunmak | Hedef uygulama ana sistemde izolasyonsuz çalışırdı; `remote` aynı ajan koduyla izolasyon sağlar |
| Sandbox'ı yalnızca `.wsb` ile yönetmek | Çalışan Sandbox'a komut gönderilemez, adresi öğrenmek için ek yol gerekir; `wsb` olmayan eski sürümler için yedek olarak kalır |

## Sonuçlar

- Motor Windows için değişmez; sürücü ya doğrudan ya da RPC arkasından takılır. RPC katmanı Android sürücüsüyle de
  çalışır (W1 kabulü), yani iOS'ta da kullanılabilir.
- `windows` ekstrası: `comtypes`, `pywin32` (Event Log), `pefile`, `dnfile`; `psutil` zaten bağımlılık.
- Sandbox ve Hyper-V testleri GitHub'ın standart makinelerinde koşamaz; nerede koşacakları W9'da kararlaştırılır
  (Doküman 5 §0.5).
- Hangi Windows sürümünün, mimarinin ve uygulama türünün hangi seviyede desteklendiği Doküman 5 §1'deki destek
  matrisindedir; fazlar bittikçe ölçülen sonuçla güncellenir.
- `SCHEMA_VERSION` / `FINGERPRINT_VERSION`: bu karar değiştirmez. Windows yığın izi normalizasyonu W5'te ayrı ADR'yle.
