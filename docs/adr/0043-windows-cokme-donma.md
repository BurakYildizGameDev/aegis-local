# 0043 — Windows çökme, donma ve çıkış nedeni

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-16 (taslak), 2026-12-17 (kabul) |
| **Faz** | W5 |
| **İlgili** | ADR 0011, ADR 0013, ADR 0019, ADR 0042; Doküman 5 W-Faz 5 |

## Bağlam

W4 sonunda Windows sürücüsü uygulamaları başlatıp UI Automation ve `SendInput` ile gezebiliyor; ancak çıkış
kodları çözümlenmiyor, Event Log okunmuyor, donan arayüzler `ANR` olarak bildirilemiyor ve WER "çalışmayı
durdurdu" penceresi ön planı kilitleyebiliyor. Bu nedenle açılışta çöken bir uygulama (`WT12`) çökme döngüsü
olarak tanınamayıp `max_recoveries` ile erken bitiyor, donan uygulamada (`WT03`) ise yalnızca UIA zaman aşımı
görülüyordu.

W5, motoru (`engine/`) değiştirmeden Windows sürücüsünü `CRASH_EVENTS` ve `EXIT_REASON` yetenekleriyle
donatır. Çekirdekte yalnızca iki ekleme vardır: .NET yığın izi normalizasyonu (`core/fingerprint.py` +
`oracles/crash.py`, §7) ve Windows guard dosyasının yarım koşu tespitine katılması (`core/rundir.py`, §5).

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
- İmleç alınamazsa (`wevtutil` zaman aşımı, hata kodu) okuyucu `EventLogUnavailable` fırlatır ve sürücü
  `eventlog_init_failed` bildirimiyle Event Log'suz devam eder (sınıflandırma çıkış koduyla). İmleç 0'da
  kalıp günlüğün en eski kayıtlarını okumak, önceki koşuların çökmelerini yeni bulgu gibi gösterirdi. Ek
  güvence: okuyucunun başlangıç anından (2 sn tolerans) eski kayıtlar atılır.

### 3. Çökme olay yaşam döngüsü ve yetenekler (`drivers/windows/driver.py`)
- Araç dışı çıkışta her zaman `EXIT_INFO` olayı yazılır.
- `kind == "managed_crash"` → Event Log `1026`/`1000` için en fazla 10 sn beklenir, ardından **tek**
  `CRASH_MANAGED` olayı üretilir (`raw` yığın/hata özeti, yoksa çıkış kodu).
- `kind in {"native_crash", "abort"}` → Event Log `1000` için en fazla 10 sn beklenir, ardından **tek**
  `CRASH_NATIVE` olayı üretilir (`signal` metadata'sında `<AD>|<modül>`, örn.
  `STATUS_STACK_BUFFER_OVERRUN|aegistargetnative.exe`; 1000 yoksa yalnız `<AD>`; ofset `metadata.offset` ve
  `raw` içinde kanıt olarak kalır, §7).
- `kind in {"unknown", "killed"}` → `PROCESS_DIED` olayı üretilir; `clean` çıkışta ek ölüm olayı yazılmaz.
- Açılışta pencere açılmadan çökme gerçekleşirse ve çıkış kodu çökme/abort ise `launch()` `DriverError`
  fırlatmaz; böylece orkestratör `drain_events()` üzerinden çökme olayını okur ve kurtarma merdiveni
  `crash_loop_detected` → `CLEAR_DATA` basamağını çalıştırabilir.
- `WindowsDriver`, `Capability.CRASH_EVENTS` ve `Capability.EXIT_REASON` yeteneklerini beyan eder.

### 4. Donma tespiti (`win32.py`, `driver.py`)
- `drain_events()` ve UIA `DriverTimeout` yakalama yolunda UIA çağrısı **yapmadan** hedef pencere yoklanır:
  önce `IsHungAppWindow` (bloklamaz), sonra `SendMessageTimeoutW(WM_NULL, SMTO_ABORTIFHUNG, 250)`. Hiçbir
  yoklama 250 ms'den uzun beklemez; aynı adımda 1 sn içinde ikinci yoklama yapılmaz. (İlk taslak 5000 ms
  bekliyordu: uygulama meşgulken her adım 5 sn bloklanıyordu.)
- Yanıtsızlık ilk yanıtsız yoklamada başlar; `IsHungAppWindow` doğruysa ya da yanıtsızlık 5 sn sürerse tek bir
  `ANR` olayı (`duration_s` metadata'da) üretilir; donma bitene kadar tekrarlanmaz, bitince sayaç sıfırlanır.

### 5. Guard'lı WER yönetimi (`drivers/windows/wer.py`, W-K2 / W-K4)
- Yabancı pencereye (WER dahil) girdi gönderilmez. Bunun yerine `HKCU\Software\Microsoft\Windows\Windows
  Error Reporting\DontShowUI=1` koşu boyunca ayarlanır; özgün değer değişiklikten önce `fsync` ile
  `windows_state_guard.json` dosyasına yazılır ve `teardown()`'da geri yüklenir.
- `HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\<exe>` (`DumpFolder = run_dir/dumps`,
  `DumpCount = 2`, `DumpType = 1`) yalnızca araç yönetici yetkisiyle çalışıyorsa guard'lı olarak kurulur ve
  `teardown()`'da silinir; yetki yoksa devre dışı kalır ve `wer_local_dumps_disabled` teknik bildirimi
  yazılır.
- Özgün değerin türü REG_SZ / REG_EXPAND_SZ / REG_DWORD değilse değer değiştirilmez (geri yükleme türü
  bozmasın): `wer_ui_suppress_skipped` ya da `wer_local_dumps_disabled` (`unexpected_type`).
- **Yarıda kalan koşu (Android `device_state_guard.json` akışının eşi):** araç çöker ya da öldürülürse guard
  dosyası `"restored": false` kalır. `RunDir.is_finished()` bu dosyayı da hesaba katar; sonraki `aegis run`
  (ve uzak ajan) preflight'ta `guard` engelleyicisi verir; `aegis doctor --platform windows` geri
  yüklenmemiş koşuları listeler (çıkış kodu 4); `aegis doctor --restore <dir>` değerleri ters sırada geri
  yükler, `--check-clean <dir>` kayıt defterini özgün değerlerle karşılaştırır. GitHub'da koşu ortasında
  öldürülüp geri yükleme uçtan uca denenir.

### 6. UAC manifest ön kontrolü (`win32.py`, `driver.py`)
- Hedef `.exe` salt okunur biçimde (`LoadLibraryExW(LOAD_LIBRARY_AS_DATAFILE)` + `FindResourceW(RT_MANIFEST)`)
  incelenir; `requireAdministrator` bulunursa `preflight()` uyarı (`uac`) üretir.

### 7. Parmak izi (AS-1 kararı)
- **`FINGERPRINT_VERSION` 2 kalır.** Var olan normalize fonksiyonlarının Android çıktısı bayt bayt aynıdır
  (golden testler değişmedi); Windows anahtarları ilk kez v1.1'de yayımlanır, karşılaştırılacak eski Windows
  raporu yoktur. Sürümü artırmak tüm Android v1.0 raporlarıyla `aegis diff`'i boşuna bozardı.
- **.NET:** `normalize_dotnet_stack(text, app_namespaces)` — kök neden en içteki istisnadır (`--->`
  zincirinin sonu); onun frame'leri ilk `--- End of inner exception stack trace ---` satırından öncekilerdir.
  Async `--- End of stack trace from previous location ---` satırları yok sayılır, `(Inner Exception #N)`
  sonrasına bakılmaz. Derleyici üretimi indeksler (`<M>b__N`, `<>c__DisplayClassN`, `<M>d__N`, yerel
  fonksiyon `|N`), satır numarası ve dosya yolu atılır; `System.Runtime.CompilerServices.` /
  `ExceptionServices.` frame'leri atlanır. İlk mesaj dağıtım sınırında (`NativeWindow.Callback`,
  `DispatchMessage`, `Application.*`, WPF `Dispatcher` / `ExceptionWrapper` / `HwndWrapper`) durulur: altı,
  kullanıcının çökmeye hangi iç içe modal pencerelerden geldiğini anlatır; aynı çökme farklı yoldan gelince iki
  bulgu çıkıyordu (koşu 49899117249). Android'de `Looper.loop` altının sayılmamasının eşidir. Anahtar = kök tip
  + sınırın üstündeki uygulama frame'lerinin ilk 5'i (yoksa sınırın üstündeki ilk 5). Uygulama ad alanı
  `app_id`'dir (taşınabilir/kurulu exe'de dosya gövdesi); AUMID'li paketlerde eşleşmez, ilk 5 frame kullanılır.
  `CrashOracle` bunu yalnızca `metadata.stack_format == "dotnet"` olan olaylarda kullanır; Android yolu aynen.
- **Native:** anahtar `<NTSTATUS adı>|<hatalı modül>` (modül küçük harf, ad bilinmiyorsa onaltılık kod).
  Ofset anahtara girmez: her derlemede değişir (ADR 0019'daki APK'ya gömülü kütüphane ilkesi). Bedel: aynı
  modülde aynı kodla biten iki farklı çökme tek bulguda birleşir; ofset kanıtta kalır, sembol çözümü (PDB)
  ileride ayrı ADR'dir.

## Kararlar (eski açık sorular)

- **AS-1 → §7.** Taslaktaki ölçüm: İş 41 ölçümünde (`test_fingerprint_probe.py`, gerçek CI fixture'ları) `normalize_java_stack(event_1026, ["AegisTargetWin"]) == "unknown"` ve `normalize_native_backtrace(event_1000) == "SIG?"` ölçüldü. Şu anda `CrashOracle` yalnızca sürücünün `metadata.root_exception` (`.NET` sınıf adı, frame'siz) ve `metadata.signal` (`0xXXXXXXXX|modül+ofset`, derlemeye duyarlı ham ofsetli) alanlarına düşmektedir. Öneri (`core/` değişikliği + `FINGERPRINT_VERSION` 2 → 3): (a) `.NET` 1026 için `Exception Info: <Tip>` + `at <Ns.Type.Method>(...)` (C# lambda/display-class `<Method>b__N`, `<>c__DisplayClassN` ve `in <yol>:line <N>` atılarak) normalizasyonu; (b) Windows native 1000 için `<NTSTATUS>|<modül_adı>!<ofset_veya_sembol>` normalizasyonu (yalnızca modül adı + ofset kovası veya PDB varsa sembol adı, `AppPath` çıkarılarak).
- **AS-2 → `unknown` kalır.** `STATUS_DLL_INIT_FAILED` çoğunlukla ortam kaynaklıdır (masaüstü yığını, eksik
  bağımlılık), uygulama hatası sayılmaz; `ProcessDeathOracle` yine raporlar.
- **AS-3 → W9.** Ana süreç açıkken çöken alt süreçlerin (Electron/CEF renderer) izlenmesi W9 uygulama
  çerçeveleri fazındadır (yol haritası W-Faz 9).
- **AS-4 → sabit.** `DumpType=1` (mini dump), `DumpCount=2`; yapılandırılamaz (ihtiyaç doğarsa ayrı ADR).
  Döküm süreç belleği içerir (parola, jeton olabilir): `run_dir/dumps` rapora ve kanıt paketine girmez;
  kullanım belgesi paylaşmamayı söyler.
- **AS-5 → W5'te yapıldı (§5).** Kullanıcının makinesinde `DontShowUI=1` kalırsa tüm uygulamaların hata
  penceresi gizlenir; bu W10'a bırakılamazdı.
- **AS-6 → 1002 ek bilgidir.** GitHub `windows-2025` üzerinde İş 33 koşularında (`49847233581`, `49847966073`) WT03 donması `IsHungAppWindow=1` üretmesine rağmen `EndTask` ve `WM_CLOSE` sonrası `Application Hang` (EventID `1002`) kaydı oluşmadı (`event_1002.xml` boş). İş 38 donma tespitinde `IsHungAppWindow` + `SendMessageTimeoutW` kullandığı için etkilenmez; 1002 ayrıştırması desteklenir ancak yalnızca gerçek kullanıcı/WER sonlandırması gerçekleştiğinde ek bilgi sağlar.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| WER "çalışmayı durdurdu" penceresine tıklayarak kapatma | Yabancı pencereye girdi göndermek yasak (kural 5); `DontShowUI=1` pencereyi hiç açtırmaz |
| ETW / WMI ile canlı olay dinleme | Ek yetki ve arka plan iş parçacığı karmaşıklığı; `wevtutil` + kayıt imleci tek thread ve zaman sınırlıdır |
| Açılış çökmesinde `launch()`'ın `DriverError` fırlatması | Orkestratör bunu `Problem.DRIVER` sanır, çökme döngüsü sayacı ve `CLEAR_DATA` çalışmaz |

## Sonuçlar

- Motor ve çekirdek sözleşmeler değişmez; çekirdeğe yalnızca §5 ve §7'deki eklemeler girer.
- Tüm kayıt defteri değişiklikleri guard'lıdır; yönetici olmayan kullanıcılar `LocalDumps` olmadan koşuya
  devam eder.
- .NET ve native Windows çökmeleri derlemeler arasında kararlı anahtarla tekilleşir (§7).
