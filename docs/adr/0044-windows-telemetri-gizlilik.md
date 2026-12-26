# 0044 — Windows telemetri, sızıntı ve gizlilik kanalları

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-17 |
| **Faz** | W6 |
| **İlgili** | ADR 0010 (canary), ADR 0017 (`watch_strings`), ADR 0022 (log penceresi), ADR 0038/0039 (bellek oracle'ları), ADR 0042, ADR 0043; Doküman 5 W-Faz 6 |

## Bağlam

W5 sonunda Windows sürücüsü çökme, donma ve çıkış nedenini bildiriyor; ama gizlilik ve kaynak sızıntısı
tarafı boş: `APP_STORAGE_READ` yok (koşularda `oracles_disabled=['StoragePlaintextOracle']`), `watch_strings`
hiçbir şey yapmıyor, telemetri yalnızca Private Bytes / RSS / thread veriyor. AegisTargetWin'deki WT04 (GDI fırçası
sızıntısı), WT05 (`%APPDATA%\AegisTargetWin\login_draft.json` içinde düz parola), WT06
(`HKCU\Software\AegisTargetWin\LastPassword`) ve WT07 (`OutputDebugString("AegisLogin login <e-posta> <parola>")`)
bulunamıyor. Negatif kontroller: DPAPI ile şifrelenmiş `secure.bin` ve Kimlik Bilgisi Yöneticisi
(`CredWrite`, `AegisTargetWin/demo`) bulgu üretmemeli.

## Karar

### 1. Telemetri (`HANDLE_METRICS`)
- `collect_telemetry` hedef süreç ailesinin toplamını verir: `memory_kb` = Private Bytes (değişmedi), `metrics`:
  `rss_kb`, `threads`, `processes` (var olanlar) + `handles` (çekirdek tutamaçları, `psutil.num_handles`),
  `gdi_objects` ve `user_objects` (`GetGuiResources(hProcess, GR_GDIOBJECTS=0 / GR_USEROBJECTS=1)`,
  `PROCESS_QUERY_LIMITED_INFORMATION` ile açılır, her zaman kapatılır). Okunamayan süreç atlanır.
- Sürücü `Capability.HANDLE_METRICS` bildirir (çekirdekte zaten tanımlı).

### 2. `PERF-HANDLE-001` — `HandleTrendOracle` (`oracles/handle_trend.py`, yeni)
- Yetenek şartı yoktur: serileri yalnızca `HANDLE_METRICS` bildiren sürücü (Windows) üretir. Android anlık
  görüntülerinde bu seriler bulunmadığından oracle sessiz kalır; şart konsaydı her Android raporuna yanıltıcı
  bir "kapalı oracle" notu düşerdi.
- Seri başına (`gdi_objects`, `user_objects`, `handles`) ve süreç başına (`pid` değişince sıfırlanır) çalışır.
  Karar `PERF-MEM-002`'deki gibi kalıcılığa bakar, tek sıçramaya değil: son `PERSIST_SAMPLES=3` örneğin en
  düşüğü, sürecin o seriye ait en düşük değerinden en az eşik kadar yüksekse sızıntıdır. Eşikler:
  GDI ≥ 100, USER ≥ 100, çekirdek tutamacı ≥ 1000 (çekirdek tutamaçları doğal olarak çok dalgalanır).
  Sürecin ilk `WARMUP_S=10` saniyesi taban sayılmaz (pencere açılırken nesneler doğal olarak artar).
- Seri başına koşu başına bir bulgu; parmak izi `PERF-HANDLE-001|<seri>`. Açıklamada taban, son değer, artış ve
  son örneklerin kısa dizisi. Önem MEDIUM, güven POSSIBLE (TDD-1 kural tablosu).
- `PERF-MEM-001` değişmez; Windows'ta Private Bytes ile çalışır (birim testiyle sabitlenir).

### 3. Depolama taraması (`APP_STORAGE_READ`, `drivers/windows/storage.py`, yeni)
- Kapsam (her yolda `{app}` = `LaunchPlan.app_name`): `platform.windows.privacy_scan_paths` (varsayılan
  `%APPDATA%\{app}`, `%LOCALAPPDATA%\{app}`, `%USERPROFILE%\AppData\LocalLow\{app}`, `%PROGRAMDATA%\{app}`),
  taşınabilir uygulamanın kopya klasörü ve `%TEMP%` (ikisinde de yalnızca koşu başından sonra değişen dosyalar;
  kopya mtime'ı korur, böylece uygulamanın kendi ikilileri taranmaz — onlar W7 statik analizinin işi) ve
  `platform.windows.privacy_registry_keys` (varsayılan `Software\{app}`, `HKCU` altında, alt anahtarlarla).
- Dosyalar: değer UTF-8 ve UTF-16LE baytlarıyla aranır; dosya ≤ 20 MB, tarama başına toplam ≤ 200 MB, en çok
  5000 dosya; sembolik bağlantı/junction izlenmez (W4 kopya kuralı). Aşılanlar `skipped`'e yazılır.
- Kayıt defteri: `REG_SZ`, `REG_EXPAND_SZ`, `REG_MULTI_SZ` değerleri metin, `REG_BINARY` UTF-8/UTF-16LE bayt
  olarak aranır. Yalnızca okunur (`KEY_READ`); hiçbir değer yazılmaz.
- `StorageHit.store`: dosyalar `files`, kayıt defteri **`registry` (yeni `StoreKind`)**; `path` dosyada
  `%APPDATA%\AegisTargetWin\login_draft.json` gibi ortam değişkeniyle kısaltılmış yol, kayıt defterinde
  `HKCU\Software\AegisTargetWin`, `location` değer adı (`LastPassword`). Alıntı maskelidir (Android ile aynı).
- `StoragePlaintextOracle`'a yalnızca `registry` için görünen ad eklenir; kural mantığı değişmez.
- DPAPI ile şifrelenmiş dosyada değer düz görünmez → bulgu yok (negatif kontrol). Kimlik Bilgisi Yöneticisi
  taranmaz (işletim sisteminin şifreli kasası; doğru kullanım).
- Çökme dökümleri **taranmaz**: döküm sürecin belleğini içerir, girilen her değer orada bulunur; bulgu anlamsız
  olurdu. Gizlilik riski ADR 0043 AS-4'te (dökümleri paylaşmayın) kayıtlıdır.

### 4. Log kanalları (`watch_strings` → `LOG_MATCH`)
- **`OutputDebugString`** (`drivers/windows/dbwin.py`, yeni): oturumdaki `DBWIN_BUFFER` paylaşımlı belleği ile
  `DBWIN_BUFFER_READY` / `DBWIN_DATA_READY` olayları üzerinden arka plan iş parçacığında okunur (pasif, girdi
  göndermez; kullanıcı bilgisayarında güvenlidir). Kayıt biçimi: 4 bayt PID + ANSI metin. Başka bir izleyici
  (DebugView, hata ayıklayıcı) kanalı tutuyorsa (`ERROR_ALREADY_EXISTS`) kanal kapanır ve `dbwin_unavailable`
  bildirimi yazılır (W-K4). Teardown'da iş parçacığı durdurulur, tutamaçlar kapatılır.
- **Event Log**: Application kanalında okuyucunun imlecinden sonraki tüm kayıtların metni (`EventData`) izlenen
  değerlerle karşılaştırılır (W5'teki UTF-16 okuyucuyla, ayrı imleç).
- Eşleşme `DeviceEvent(LOG_MATCH, metadata={value, tag, own, channel})`: `channel` = `debug_output` ya da
  `eventlog`; `own` = kaydın PID'i hedef süreç ailesindeyse (Event Log'da sağlayıcı/uygulama adı eşleşmesi).
  Hedefin `OutputDebugString` satırları `drain_log_lines`'a da gider (kanıt log penceresi, ADR 0022).
- `CanaryLeakOracle` parmak izine kanalı ekler: `PRIV-LOG-00x|<channel>|<tür>`; `channel` yoksa `log` (Android
  anahtarları bayt bayt aynı kalır).

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| ETW ile `OutputDebugString` ve dosya/kayıt defteri izleme | Yönetici yetkisi ve oturum yönetimi ister (W-K4); DBWIN oturum içinde yetkisiz çalışır |
| Tüm `%APPDATA%` / `HKCU\Software` taraması | Başka uygulamaların verisini okur, yavaş ve yanlış pozitif üretir; kapsam yapılandırılabilir tutuldu |
| Kimlik Bilgisi Yöneticisi'ni okuyup değeri aramak | Kasanın amacı bu; okumak yanlış bulgu üretir ve kullanıcının kimlik bilgilerine dokunur |
| `PERF-HANDLE-001` için eğim (regresyon) | GDI sayısı basamaklı artar (ekran açılışı başına 50); kalıcı artış ölçütü yanlış pozitife karşı daha dayanıklı (ADR 0039 deneyimi) |

## Sonuçlar

- WT04–WT07 tek tek hedefli GitHub testleriyle, WT05/WT07 ayrıca kabul koşusunda bulunur; `StoragePlaintextOracle`
  Windows'ta artık kapalı değildir.
- Olay şeması değişir (`StoreKind` += `registry`); ayar şeması iki yeni alan alır (`privacy_scan_paths`,
  `privacy_registry_keys`).
- `OutputDebugString` ANSI'dir: Türkçe/Unicode olmayan karakterler `?` olabilir; ASCII canary'ler etkilenmez.

## Ek (2026-12-26): kapanan sürecin satırı

2 saatlik koşuda (51891176090) hedefin parolayı yazdığı satır `PRIV-LOG-003` (başka süreç, bilgi) oldu. Araç girişten
hemen sonra uygulamayı yeniden başlatmıştı; satır okunduğunda yazan süreç artık yoktu.

- `own`, koşu boyunca hedefin olmuş süreçleri de kapsar. Satırlar kanıt log penceresine de girer.
- Eski PID'i bu arada başka bir program aldıysa (görüntü adı farklıysa) satır yabancı sayılır. O program da satır okunmadan
  kapandıysa ayırt edilemez.
