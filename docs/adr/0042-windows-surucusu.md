# 0042 — Windows sürücüsü: UIA okuma, süreç sahipliği, girdi güvenliği

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-16 |
| **Faz** | W4 |
| **İlgili** | ADR 0011, ADR 0040, ADR 0041; Doküman 5 W-Faz 4 |

## Bağlam

W4, motoru değiştirmeden Windows masaüstü uygulamalarını keşfedip fuzz edebilen bir `BaseDriver` ister. Windows'ta
Android'den farklı üç risk var: (1) UIA çağrıları yavaş ya da asılı kalabilir (donan uygulama, dev ağaçlar);
(2) hedefin "süreci" tek değildir (başlatıcı süreçler, tek örnekli uygulamalar, UWP'de pencereyi
`ApplicationFrameHost.exe` taşır); (3) `isolation: none` modunda girdi kullanıcının gerçek masaüstüne gider —
yanlış pencereye giden bir Esc ya da tıklama kullanıcının başka bir uygulamasını bozar.

## Karar

### 1. Modüller (W-K3)

Bütün Win32/COM çağrıları `drivers/windows/` altındadır; `comtypes` başka yerde içe aktarılmaz (`lint-imports`).

| Modül | İş | Saf mı |
|---|---|---|
| `types.py` | Ortak veri tipleri (`RawNode`, `WindowInfo`) | evet |
| `tree.py` | `RawNode` ağacı → `UIElement` listesi, `ControlType` eşlemesi, pencere adı | evet |
| `dialogs.py` | Ön plandaki yabancı/sistem penceresini sınıflandırma | evet |
| `keys.py` | Tuş adları → sanal tuş kodu; metin → Unicode girdi dizisi | evet |
| `win32.py` | ctypes bağlamaları (pencere, süreç, `SendInput`, DPI, GDI) | hayır |
| `uia.py` | comtypes ile UI Automation istemcisi (ayrı MTA iş parçacığı) | hayır |
| `process.py` | Başlatma, hedef süreç kümesi, pencere sahipliği, öldürme | kısmen |
| `input.py` | Aksiyon → `SendInput`/ValuePattern; güvenlik kapısı | hayır |
| `screenshot.py` | Pencere alanı → PNG (stdlib `zlib`; Pillow yok) | hayır |
| `driver.py` | `WindowsDriver` cephesi | hayır |

Saf modüllerin birim testleri Linux'ta da koşar. `LocatorResolver` platformdan bağımsız olduğu için
`drivers/android/input.py`'den `drivers/locator.py`'ye taşınır; Android aynı sınıfı oradan kullanır.

### 2. UIA okuma

- `CUIAutomation8`; varsa `IUIAutomation2.TransactionTimeout` ve `ConnectionTimeout` = `ui.read_timeout_ms`.
- Bütün UIA çağrıları tek bir MTA iş parçacığında koşar; sürücü sonucu `read_timeout_ms + 1000` ms bekler, aşılırsa
  `DriverTimeout` (motor bunu sürücü sorunu olarak kurtarır).
- Ön plandaki hedef penceresinden **tek** önbellekli çağrı (`BuildUpdatedCache`, `TreeScope_Subtree`) okunur.
  Zaman aşımı olursa (`UIA_E_TIMEOUT`) genişlik öncelikli, katman katman okumaya geçilir ve süre bitince durulur.
  `ui.max_depth`, `ui.max_elements` ya da süre sınırı yüzünden kesilen ağaç kısmi kabul edilir ve sürücü
  `{"name": "ui_tree_partial", "reason": "timeout|max_depth|max_elements"}` bildirimi üretir.
- Pencere seçimi: ön plandaki üst düzey pencere hedefe aitse o pencere okunur (kalıcı diyaloglar ayrı üst düzey
  penceredir, bu yüzden açıkken onlar okunur).

### 3. Öğe eşlemesi

`resource_id` = `AutomationId`; `class_name` = `ControlType` adı (`Button`, `Edit`…), UIA `ClassName`
`attributes["class"]`'tadır. `Name` her öğede `content_desc` olur; metin alanlarında `text` = ValuePattern değeri
(parola alanında boş), diğerlerinde `text` = `Name`. `hint` = `HelpText`.

| ControlType | ElementType |
|---|---|
| Edit, Spinner; değeri yazılabilir ComboBox ve Document | INPUT |
| Button, SplitButton, Hyperlink, MenuItem, ListItem, TreeItem, TabItem, DataItem, HeaderItem | BUTTON |
| Button + TogglePattern | SWITCH |
| CheckBox, RadioButton | CHECKBOX |
| Text; salt okunur Document | TEXT |
| Image | IMAGE |
| List, Tree, DataGrid, Table | LIST |
| Pane/Document, `FrameworkId` = `Chrome` ya da sınıf `Chrome_RenderWidgetHostHWND` | WEBVIEW |
| Window, Pane, Group, Tab, ToolBar, StatusBar, Menu, MenuBar, Header, Calendar, AppBar, SemanticZoom | CONTAINER |
| diğerleri (Custom, ProgressBar, Slider…) | UNKNOWN |

Atılanlar: `TitleBar` ve alt ağacı (küçült/büyüt/kapat düğmeleri keşifte tıklanmaz; kapatma `BACK`'in işidir),
`ScrollBar`, `Thumb`, `ToolTip`, `Separator`, `IsOffscreen` olanlar ve geçersiz dikdörtgenliler.
`clickable` = etkin ve (Invoke, Toggle, SelectionItem ya da ExpandCollapse deseni var ya da BUTTON grubunda);
`editable` = ValuePattern var ve salt okunur değil; `scrollable` = ScrollPattern'da kaydırılabilir yön var;
`checkable`/`checked` = TogglePattern (Açık) ya da RadioButton'da `SelectionItem.IsSelected`; `password` =
`IsPassword`; ProgressBar `attributes["progress"] = True` (ağ kaosu yükleme göstergesi olarak kullanır).
Sınırlar fiziksel ekran pikselidir: araç süreci Per-Monitor-V2 DPI farkındadır.

### 4. Ekran kimliği

`foreground_app` = ön plandaki pencerenin süreç görüntü adı (hedefte ör. `AegisTargetWin.exe`); `window_name` =
pencerenin `AutomationId`'si, yoksa `Name`'i (başlık), o da yoksa sınıf adı. WinForms'ta `AutomationId` formun
`Name` özelliğidir ve başlıktan kararlıdır.

### 5. Hedef süreç kümesi ve pencere sahipliği

Hedef küme = başlatılan süreç + onun alt süreçleri (`psutil`) + yürütülebilir dosyası uygulama klasörünün içinde olan
süreçler + (AUMID'de) aynı paket aile adına sahip süreçler. Başlatılan süreç pencere açmadan biterse (başlatıcı ya da
tek örnek devri) küme yukarıdaki kurallarla yeniden kurulur. Bir üst düzey pencere hedefe aittir: sahibi kümedeyse ya
da sınıfı `ApplicationFrameWindow` olup sahibi kümede olan bir `Windows.UI.Core.CoreWindow` çocuğu varsa.

Kurulumdan önce aynı yürütülebilir dosyadan (ya da aynı paketten) açık bir süreç varsa koşu başlamaz: araç
kullanıcının kendi açtığı örneği hedefleyip kapatmamalı. Teardown yalnızca kümedeki süreçleri öldürür.

### 6. Başlatma biçimleri

| `--artifact` | `--app-id` | Biçim | REINSTALL / CLEAR_DATA |
|---|---|---|---|
| Klasör (taşınabilir) | klasöre göre `.exe` yolu; yoksa klasördeki tek `.exe` | `<run_dir>/work/app`'e kopyalanır, oradan başlar | var / var |
| `.exe` (kurulu) | — | yerinde başlar, kopyalanmaz | yok / yalnızca `--allow-clear-data` ile |
| Paket klasörü (InstallLocation) | AUMID (`…!App`) | `IApplicationActivationManager` | yok / yok |
| `.msi`, `.msix`, `.appx`, kurucu | — | **reddedilir** (W-K1; W11) | — |

`launch: shell` W9'a kalır; W4'te açık hatayla reddedilir.

### 7. Girdi ve güvenlik kapısı

- **Hiçbir girdi hedef olmayan bir pencereye gitmez.** Her girdi aksiyonundan önce (ve RAPID_TAP'te her tıklamadan,
  metinde her 256 karakterlik parçadan önce) ön plandaki pencere hedefe ait mi bakılır; değilse hedef öne getirilir;
  yine değilse aksiyon `ActionResult(ok=False, error_code="TARGET_NOT_FOREGROUND")` olur ve girdi gönderilmez.
- `TAP` = `SendInput` sol tıklama (öğe merkezi). Doküman 5 "Invoke tercih" diyordu; Win32 ve WinForms'ta kalıcı
  diyalog açan bir düğmede Invoke, diyalog kapanana kadar UIA çağrısını bloklayabildiği için gerçek tıklama seçildi.
  `LONG_PRESS` = sağ tıklama. `SCROLL` = fare tekerleği; `SWIPE` = sürükleme.
- `INPUT_TEXT`: öğeye tıklanır; ValuePattern varsa `SetValue` (alanın değerini değiştirir) ve geri okunur
  (`text_after`); yoksa Ctrl+A ve `KEYEVENTF_UNICODE` ile yazılır (Türkçe karakterler, vekil çiftler). Testler
  `params.input_method: "keys"` ile klavye yolunu zorlayabilir. `CLEAR_TEXT` aynı yolla boş değer.
- `BACK` (`back_strategy`): ön plan yabancıysa yalnızca hedefi öne getirir. Hedefteyse: pencerede adı
  `cancel_button_names`'te olan bir düğme varsa ona tıklanır; yoksa Esc; pencere değişmediyse ve strateji izin
  veriyorsa pencereye `WM_CLOSE`. Son ana pencere kapanırsa uygulama biter ve motor yeniden başlatır.
- `BACKGROUND` = hedef pencereleri küçültme; `FOREGROUND` = geri yükleyip öne getirme.
- `ROTATE`, `OPEN_DEEP_LINK`, `START_COMPONENT`, `SYSTEM`: `UNSUPPORTED` (W8).

### 8. Sistem pencereleri

Ön plandaki yabancı pencere `dialogs.py` ile sınıflandırılır ve `SYSTEM_DIALOG` olayı yazılır: WER
(`WerFault.exe`), "Yanıt vermiyor" hayalet penceresi (`Ghost` sınıfı), SmartScreen (`smartscreen.exe`), UAC
(`consent.exe`) ve hedefin açtığı dosya aç/kaydet diyaloğu. Dosya diyaloğu Esc ile iptal edilir; SmartScreen'de
"yine de çalıştır" **tıklanmaz**, kurulum düzeltme ipucuyla durur. Diğer yabancı pencerelere dokunulmaz; hedef öne
getirilir. Çökme/donma ayrıntısı W5'tedir.

### 9. Sıfırlama ve CLEAR_DATA (W-K7)

`RESTART` = kümeyi öldür + başlat. `CLEAR_DATA` yalnızca `app_data_paths`'teki yolları siler (`{app}` = `.exe`
adı, uzantısız); genişletilmiş yol sürücü kökü, kullanıcı profili ya da `%APPDATA%`/`%LOCALAPPDATA%`'nın kendisiyse
reddedilir. Silinen yollar bildirim olarak yazılır. `REINSTALL` = kopyayı sil, yeniden kopyala, başlat.

### 10. Yalıtımsız mod onayı ve UIPI

`isolation: none` ile `aegis run --platform windows` ve `aegis agent serve --driver windows` yalnızca
`--allow-unisolated` ile çalışır; preflight "koşu boyunca fare ve klavyeyi kullanmayın" uyarısı verir. Hedef yönetici
olarak çalışıyor ve araç değilse (token okunamıyorsa da öyle sayılır) kurulum açık hatayla durur: UIPI girdiyi engeller.

### 11. Yetenekler (W4)

UI_TREE, SCREENSHOT, TAP, LONG_PRESS, INPUT_TEXT, CLEAR_TEXT, SWIPE, SCROLL, BACK, KEY_EVENT,
BACKGROUND_FOREGROUND, RAPID_TAP, RESET_RESTART, MEMORY_METRICS, CPU_METRICS; koşullu RESET_CLEAR_DATA ve
RESET_REINSTALL (§6). CRASH_EVENTS ve EXIT_REASON W5'te, HANDLE_METRICS W6'da eklenir. W4'te olay olarak yalnızca
`PROCESS_DIED` (çıkış kodu `metadata`'da) ve `SYSTEM_DIALOG` üretilir.

### 12. Testler

Yeni `windows` pytest işareti. UI otomasyonu geliştirme bilgisayarında **koşmaz** (fareyi oynatır); `-m windows`
testleri yalnızca GitHub'ın Windows makinelerinde, `win-driver.yml` iş akışında koşar: `windows-2025`'te her PR'da,
`windows-2022` ve `windows-11-arm`'da `windows-uyumluluk` etiketiyle ya da elle.

## Sonuçlar

- Motor değişmez; Windows'a özgü her şey sürücüdedir.
- Kullanıcının masaüstünde yanlış pencereye girdi gitmez; bunun bedeli ön plan denetiminin her aksiyona eklediği
  birkaç milisaniyedir.
- Gerçek tıklama, düğmeyi gerçekten tıklanabilir olmayan (örtülü, ekran dışı) durumlarda bulamaz; bu W9 turunda
  ölçülür.
