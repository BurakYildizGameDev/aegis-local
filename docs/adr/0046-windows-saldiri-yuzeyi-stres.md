# ADR 0046 — Windows saldırı yüzeyi ve stres

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-20
- **Faz:** W8 (Doküman 5, W-Faz 8; TDD-2 §9, §10)

## Bağlam

Android'de COMPONENTS fazı (ADR 0026) dışa açık bileşenleri ve deep link'leri bozuk girdilerle doğrudan başlatır.
Windows'ta bunun karşılığı üç giriş noktasıdır: **komut satırı argümanları**, **URI protokol işleyicileri**
(`HKCR\<şema>`, MSIX `windows.protocol`) ve **dosya ilişkilendirmeleri** (`HKCR\.<uzantı>`, MSIX
`windows.fileTypeAssociation`). Üçü de sonunda uygulamanın bir argümanla başlatılmasıdır. Test hedefinde bilerek
eklenen hatalar: WT10 (`aegisnotes://open/abc` → `FormatException`), WT11 (bozuk `.aegisnote` → `JsonException`),
WT12 (deneysel önbellekle kaydedilen not, yeniden açılışta kesik `cache.json` → `JsonException`).
Android stres senaryoları (ADR 0021) Windows'ta ya karşılıksızdır (döndürme) ya da farklı bir mekanizma ister
(bellek baskısı, süreç ölümü). Windows'a özgü stres: yeniden boyutlandırma, DPI ve tema değişimi, ikinci örnek, pano.

## Karar

### 1. Giriş noktalarının bulunması
- **Statik** (`static/windows`, makineden bağımsız, Linux'ta aynı): MSIX bildirimindeki protokoller
  (`deep_link_patterns`) ve dosya türleri (`file_types`, W7); uygulamanın kendi ikililerinin dizgelerinden
  `DynamicHints.cli_flags` (`--x`, `-x`, `/x` biçimi) ve `urls_in_code` içindeki standart dışı şemalar.
- **Çalışma anı** (`BaseDriver.entry_points() → EntryPoints`): Windows sürücüsü `HKCU` ve `HKLM`
  `Software\Classes` altında açma komutu hedef ikiliyi gösteren şemaları ve uzantıları **salt okunur** bulur.
  Paketli uygulamada paket bildirimi okunur. RPC üzerinden de çağrılabilir.
- **Yapılandırma**: `platform.windows.surface.schemes`, `file_types`, `flags` ekleri.
- Motor üç kaynağı birleştirir (küçük harf, tekrarsız, sıralı).

### 2. Vakalar ve aksiyonlar
Plan `engine/win_surface.py` içindeki `WinSurfaceFuzzer`'dır; ComponentFuzzer ile aynı arayüzü sunar
(`cases`, `targets`, `skipped`, `next_case`, `on_result`, `on_crash`, `summary`, `stats`), böylece orkestratörün
COMPONENTS fazı platformdan bağımsız kalır. Plan yalnızca (ipuçları, giriş noktaları, yapılandırma, sözlük, ana
tohum)'a bağlıdır (K3).
- **URI**: `OPEN_DEEP_LINK`, `payload` = adres; `params.kind = "uri"`, `component = <şema>`. Mutasyonlar
  Android deep link sözlüğüdür (`payloads/intent_extras.yaml` → `links`); taban adresler koddaki aynı şemalı
  URL'lerden, yoksa `<şema>://` + sözlük yolları.
- **Dosya**: `START_COMPONENT`, `params.kind = "file"`, `component = <uzantı>`, `params.file = <mutlak yol>`.
  Bozuk örnekler `engine/win_files.py` ile koşu klasörüne (`surface_files/`) tohumlu üretilir: boş, tek bayt,
  yalnız BOM, geçersiz UTF-8, kesik JSON/XML, derin iç içe yapı, çok uzun satır, rastgele baytlar, ZIP başlığı ve
  yanlış uzantı. Boyut `max_file_bytes` ile sınırlı.
- **Argüman**: `START_COMPONENT`, `params.kind = "argv"`, `component = "argv"`, `params.args = [...]`. Bayrak
  tek başına, `--bayrak=değer`, `--bayrak değer` ve yalnız konumsal payload'lar. `argv_deny` sözcüklerinden birini
  içeren bayrak hiç denenmez (`--register`, `--uninstall`, `--logout`…): sistem ayarını ya da kullanıcı verisini
  değiştirebilir. Toplam uzunluk `max_arg_chars` ile sınırlı.
- Her vaka uygulamayı **o girdiyle yeniden başlatır**: sürücü çalışan örneği kapatır, kayıtlı açma komutu şablonu
  hedef ikiliyi gösteriyorsa onu (`%1`, `%L`, `%*` yerine girdi) yoksa `[girdi]` argümanını kullanarak başlatır ve
  `settle_ms` boyunca süreci izler. Çökme W5 kanallarından gelir (`context: component`, `kind: uri|file|argv`).
  Kabuk (`ShellExecute`) kullanılmaz: başka bir kayıtlı uygulama açılmasın ve süreç bizim olsun. Paketli
  uygulamada `ActivateApplication` argümanla çağrılır (en iyi çabayla; protokol etkinleştirmesi W9).
- Fazın sonunda uygulama normal biçimde yeniden başlatılır (Android'deki gibi).
- Bozuk dosyalar koşu klasörüne **mutlak** yolla yazılır: uygulama kendi klasöründe çalışır, göreli yol orada çözülür
  (ilk CI koşusunda `DirectoryNotFoundException`).
- Vaka sırasındaki çökme Android'deki gibi `CMP-CRASH-001`'dir (bozuk girdiyle başlatmada çökme); bu yüzden WT10 ve
  WT11'in beklenen kuralı `CMP-CRASH-001`, yeniden açılışta çöken WT12'ninki `STAB-CRASH-001`'dir. Vakadan sonra
  temizlik `BACK`'i gönderilmez (sonraki vaka zaten yeniden başlatır); ekran okunur (kanıt ve kapsam).

### 3. Kayıt defteri
- Faz kayıt defterine yazmaz. Tehlikeli bayraklar deny listesiyle elenir; yine de uygulamanın kendisi bir girdiyle
  `HKCU\Software\Classes`'a yazabilir. Bu yüzden sürücü kurulumda hedefin şema ve uzantı anahtarlarının
  ağacını kaydeder (`WindowsRegistryGuard`, `reg_tree`) ve teardown'da farklıysa geri yükler.
- Tema stresi `HKCU\...\Themes\Personalize\AppsUseLightTheme` değerini guard'lı değiştirir.
- Kabul: CI'da koşudan önce ve sonra `HKCU\Software\Classes`, `HKLM\Software\Classes` (HKCR) ve tema/masaüstü
  anahtarları `scripts/win_registry_snapshot.py` ile karşılaştırılır; uygulamanın kendi veri anahtarı
  (`HKCU\Software\<uygulama>`) hariç fark olmamalıdır. `HKCU\Software\Classes\Local Settings` de hariçtir: kabuğun
  önbelleğidir (MuiCache her yeni exe yolu için uygulama adını, AppModel zaman damgalarını yazar), ilişkilendirme
  değildir; ilk CI koşusunda yalnız bunlar değişti. Eklemeler yalnız hedefin giriş noktası ağaçlarında sayılır
  (`--added-under`): ikinci CI koşusunda Windows, koşu sırasında Store paketlerini (Geri Bildirim Merkezi, Ekran
  Okuyucu) `Classes` altına kaydetti (383 ekleme). Silinen ve değişen girdiler her yerde sayılır: aracın bozabileceği
  şey budur.

### 4. Windows stresi
`ActionType.SYSTEM` komutları yeni yeteneklere bağlıdır; stres motoru yeteneği olmayan senaryoyu seçmez ve yeni
olasılıklar yalnızca yetenek varsa ağırlığa girer (Android seçim dağılımı değişmez):

| Senaryo | Komut | Mekanizma |
|---|---|---|
| `resize` | `resize` | `ShowWindow` (küçült/büyüt/geri) ve `SetWindowPos` ile çok küçük ve ekrandan büyük boyut |
| `dpi_change` | `dpi_change` | Üst pencereye `WM_DPICHANGED` (yeni DPI + önerilen dikdörtgen); gerçek ekran ayarı değişmez |
| `theme_change` | `theme_toggle` ×2 | Guard'lı kayıt değeri + `WM_SETTINGCHANGE("ImmersiveColorSet")`, ikinci adım geri alır |
| `second_instance` | `second_instance` | Aynı ikiliyi argümansız başlat, `wait_ms` izle, yeni süreçleri kapat; ilk örnek yaşıyor mu |
| `paste` | `paste` | Panoyu kaydet → metin koy → odaktaki alana Ctrl+V → panoyu geri yükle |
| `memory_pressure` | `trim_memory` | Süreç bir iş nesnesine alınır, `JOB_OBJECT_LIMIT_PROCESS_MEMORY` = anlık kullanım + pay; süre sonunda kaldırılır |
| `process_death` | `kill_background` | Küçültülmüş hedef öldürülür, `FOREGROUND via=recents` uygulamayı yeniden başlatır (WT12) |
| `background` | — | Mevcut küçült/geri yükle |

Sürükle-bırak bu fazda yoktur: `WM_DROPFILES` süreçler arası geçerli bir `HDROP` gerektirir, OLE sürükleme gerçek
fare ister. Sınırlama olarak yazılır.

### 5. Güvenlik
UI otomasyonu (SendInput, pano, pencere mesajları) yalnızca GitHub Windows koşucularında çalışır; geliştirici
bilgisayarında koşulmaz. Pano kullanıcının verisidir: önce kaydedilir, her durumda geri yüklenir.

## Sonuçlar
- Windows sürücüsü `DEEP_LINK`, `COMPONENT_LAUNCH`, `MEMORY_PRESSURE`, `PROCESS_KILL` ve beş yeni yeteneği
  bildirir; `perform` bunları uygular, `entry_points()` RPC'ye eklenir.
- `RunConfig` sürümü değişmez; yeni alanlar varsayılanlıdır.
- Açık: paketli uygulamada protokol/dosya etkinleştirmesi, sürükle-bırak, gerçek DPI ve yüksek karşıtlık (W9).
