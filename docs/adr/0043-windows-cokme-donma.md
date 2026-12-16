# 0043 — Windows çökme, donma ve çıkış nedeni

| Alan | Değer |
|---|---|
| **Durum** | Taslak |
| **Tarih** | 2026-12-16 |
| **Faz** | W5 |
| **İlgili** | ADR 0011, ADR 0013, ADR 0019, ADR 0042; Doküman 5 W-Faz 5 |

## Bağlam

W4 sonunda Windows sürücüsü uygulamaları başlatıp UI Automation ve `SendInput` ile gezebiliyor; ancak çıkış
kodları çözümlenmiyor, Event Log okunmuyor, donan arayüzler `ANR` olarak bildirilemiyor ve WER "çalışmayı
durdurdu" penceresi ön planı kilitleyebiliyor. Bu nedenle açılışta çöken bir uygulama (`WT12`) çökme döngüsü
olarak tanınamayıp `max_recoveries` ile erken bitiyor, donan uygulamada (`WT03`) ise yalnızca UIA zaman aşımı
görülüyordu.

W5, motoru (`engine/`, `core/`, `oracles/`) değiştirmeden Windows sürücüsünü `CRASH_EVENTS` ve `EXIT_REASON`
yetenekleriyle donatır.

## Karar

### 1. Çıkış kodu ve NTSTATUS tablosu (`drivers/windows/ntstatus.py`)
- Saf Python modülü olarak çıkış kodları `& 0xFFFFFFFF` ile 32 bit işaretsiz tamsayıya çevrilir ve
  `ExitInfo(code_hex, name, kind)` döner (`kind` ∈ `clean`, `managed_crash`, `native_crash`, `abort`,
  `killed`, `unknown`).
- Zorunlu kodlar (`0`, `1`, `3`, `0xC0000005`, `0xC0000409`, `0xC00000FD`, `0xC0000374`, `0xC000001D`,
  `0xC0000094`, `0x80000003`, `0xE0434352`, `0xC000013A`, `0x40010004`, `0xC0000142`) tabloda tanımlanır.

### 2. Event Log ayrıştırıcı ve artımlı okuyucu (`drivers/windows/eventlog.py`)
- `parse_events(xml)` yalnızca `Application` kanalındaki EventID `1000` (Application Error), `1026` (.NET
  Runtime yığın izi) ve `1002` (Application Hang) kayıtlarını ayrıştırır; `wevtutil` çıktısının çoklu kök
  düğüm ve BOM biçimini destekler.
- `EventLogReader`, `setup()` aşamasında son `EventRecordID` imlecini alır; `poll()` yalnızca sonrasını
  `wevtutil` (`shell=False`, 5 sn zaman aşımı) ile okuyup hedef exe adı / PID kümesiyle süzer.

### 3. Çökme olay yaşam döngüsü ve yetenekler (`drivers/windows/driver.py`)
- Araç dışı çıkışta her zaman `EXIT_INFO` olayı yazılır.
- `kind == "managed_crash"` → Event Log `1026`/`1000` için en fazla 10 sn beklenir, ardından **tek**
  `CRASH_MANAGED` olayı üretilir (`raw` yığın/hata özeti, yoksa çıkış kodu).
- `kind in {"native_crash", "abort"}` → Event Log `1000` için en fazla 10 sn beklenir, ardından **tek**
  `CRASH_NATIVE` olayı üretilir (`signal` metadata'sında `0xXXXXXXXX|modül+ofset`, yoksa `0xXXXXXXXX`).
- `kind in {"unknown", "killed"}` → `PROCESS_DIED` olayı üretilir; `clean` çıkışta ek ölüm olayı yazılmaz.
- Açılışta pencere açılmadan çökme gerçekleşirse ve çıkış kodu çökme/abort ise `launch()` `DriverError`
  fırlatmaz; böylece orkestratör `drain_events()` üzerinden çökme olayını okur ve kurtarma merdiveni
  `crash_loop_detected` → `CLEAR_DATA` basamağını çalıştırabilir.
- `WindowsDriver`, `Capability.CRASH_EVENTS` ve `Capability.EXIT_REASON` yeteneklerini beyan eder.

### 4. Donma tespiti (`win32.py`, `driver.py`)
- `drain_events()` ve UIA `DriverTimeout` yakalama yolunda UIA çağrısı **yapmadan** hedef pencere için
  `IsHungAppWindow` ve `SendMessageTimeoutW(WM_NULL, SMTO_ABORTIFHUNG, 5000)` çalıştırılır.
- Donma süresi > 5 sn olduğunda tek bir `ANR` olayı (`duration_s` metadata'da) üretilir; donma bitene kadar
  tekrarlanmaz.

### 5. Guard'lı WER yönetimi (`drivers/windows/wer.py`, W-K2 / W-K4)
- Yabancı pencereye (WER dahil) girdi gönderilmez. Bunun yerine `HKCU\Software\Microsoft\Windows\Windows
  Error Reporting\DontShowUI=1` koşu boyunca ayarlanır; özgün değer değişiklikten önce `fsync` ile
  `windows_state_guard.json` dosyasına yazılır ve `teardown()`'da geri yüklenir.
- `HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\<exe>` (`DumpFolder = run_dir/dumps`,
  `DumpCount = 2`, `DumpType = 1`) yalnızca araç yönetici yetkisiyle çalışıyorsa guard'lı olarak kurulur ve
  `teardown()`'da silinir; yetki yoksa devre dışı kalır ve `wer_local_dumps_disabled` teknik bildirimi
  yazılır.

### 6. UAC manifest ön kontrolü (`win32.py`, `driver.py`)
- Hedef `.exe` salt okunur biçimde (`LoadLibraryExW(LOAD_LIBRARY_AS_DATAFILE)` + `FindResourceW(RT_MANIFEST)`)
  incelenir; `requireAdministrator` bulunursa `preflight()` uyarı (`uac`) üretir.

## Açık sorular

- **AS-1 (Parmak izi ve `FINGERPRINT_VERSION`):** `core/fingerprint.py` içindeki mevcut `normalize_java_stack` ve
  `normalize_native_backtrace` fonksiyonlarının gerçek .NET (`1026`) ve Windows (`1000`) çıktılarında ne
  ürettiği İş 41'de ölçülecektir. `.NET` yığın izi (`Exception Info:` + `<Method>b__N` / `<>c__DisplayClassN`) ve
  Windows native (`modül+ofset` + NTSTATUS) için özel normalizasyon ve `FINGERPRINT_VERSION` 2 → 3 artışı
  kararı `core/` değişikliği gerektirdiği için inceleme sonrası verilecektir.
- **AS-2 (`0xC0000142` sınıfı):** `STATUS_DLL_INIT_FAILED` şimdilik `unknown` (`PROCESS_DIED`) olarak
  sınıflandırılmıştır; `native_crash` sayılıp sayılmaması karara açıktır.
- **AS-3 (Canlı alt süreç çökmeleri):** Ana süreç açıkken çöken alt süreçlerin (W9 Electron/CEF renderer)
  `poll()` ile periyodik izlenmesi W9 kapsamında değerlendirilecektir.
- **AS-4 (`LocalDumps` döküm türü):** Varsayılan `DumpType=1` (mini dump) ve `DumpCount=2` değerlerinin
  yapılandırılabilir olup olmayacağı karara açıktır.
- **AS-5 (`aegis doctor --restore`):** Yarım kalan koşulardan sonra `windows_state_guard.json` dosyasını
  otomatik geri yükleyen `doctor --restore` desteği W10'a mı bırakılmalıdır?
- **AS-6 (CI EventID 1002 davranışı):** GitHub `windows-2025` üzerinde İş 33 koşularında (`49847233581`, `49847966073`) WT03 donması `IsHungAppWindow=1` üretmesine rağmen `EndTask` ve `WM_CLOSE` sonrası `Application Hang` (EventID `1002`) kaydı oluşmadı (`event_1002.xml` boş). İş 38 donma tespitinde `IsHungAppWindow` + `SendMessageTimeoutW` kullandığı için etkilenmez; 1002 ayrıştırması desteklenir ancak yalnızca gerçek kullanıcı/WER sonlandırması gerçekleştiğinde ek bilgi sağlar.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| WER "çalışmayı durdurdu" penceresine tıklayarak kapatma | Yabancı pencereye girdi göndermek yasak (kural 5); `DontShowUI=1` pencereyi hiç açtırmaz |
| ETW / WMI ile canlı olay dinleme | Ek yetki ve arka plan iş parçacığı karmaşıklığı; `wevtutil` + kayıt imleci tek thread ve zaman sınırlıdır |
| Açılış çökmesinde `launch()`'ın `DriverError` fırlatması | Orkestratör bunu `Problem.DRIVER` sanır, çökme döngüsü sayacı ve `CLEAR_DATA` çalışmaz |

## Sonuçlar

- Motor, oracle ve çekirdek sözleşmelerde değişiklik gerekmez.
- Tüm kayıt defteri değişiklikleri guard'lıdır; yönetici olmayan kullanıcılar `LocalDumps` olmadan koşuya
  devam eder.
- Gerçek .NET / Windows native parmak izi normalizasyonu `AS-1` kararı sonrası eklenecektir.
