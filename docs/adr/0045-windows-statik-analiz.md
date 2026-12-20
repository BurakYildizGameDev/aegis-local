# ADR 0045 — Windows statik analizi: PE, .NET, MSIX, Electron, MSI

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-19
- **Faz:** W7 (Doküman 5, W-Faz 7; TDD-1 §13.3, §13.5)

## Bağlam

`aegis static` bugün yalnızca APK'yı analiz eder. Windows uygulamaları beş biçimde gelir: tek `.exe`/`.dll`,
taşınabilir klasör (çoğu zaman yüzlerce çalışma zamanı DLL'iyle), MSIX/APPX paketi, Electron uygulaması (`app.asar`)
ve MSI kurucusu. Analiz cihaz gerektirmez ve Linux'ta da aynı sonucu vermelidir (CI ve kullanıcılar için).
Test hedeflerinde bilerek eklenen statik hatalar: WN02 (AegisTargetNative `insecure`: `/DYNAMICBASE:NO`,
`/NXCOMPAT:NO`, `/FIXED`, CFG yok; ARM64'te yalnızca CFG yok), WT08 (AegisTargetWin'de sahte AWS anahtarı), WT09
(AegisTargetWin Debug derlemesinde `DebuggableAttribute` iyileştirmeyi kapatır).

## Karar

### 1. Bağımlılıklar ve yerleşim
- `windows` ek paketine saf Python kütüphaneler eklenir: `pefile` (MIT), `dnfile` (MIT), `olefile` (BSD-2),
  `asn1crypto` (MIT). `comtypes` yine yalnızca Windows'ta kurulur; statik analiz her işletim sisteminde kurulabilir.
- Kod `src/aegis/static/windows/` paketindedir: `model.py` (ortak türler ve sınırlar), `strings.py`, `pe.py`,
  `dotnet.py`, `msix.py`, `electron.py`, `msi.py`, `analyzer.py` (`WindowsStaticAnalyzer`). Paket `drivers` ve
  `engine`'e bağımlı olmaz (import-linter).

### 2. Girdi türleri ve yönlendirme
- `aegis static --artifact X` platformu uzantıdan seçer: `.apk` → Android; `.exe`, `.dll`, `.msi`, `.msix`,
  `.appx`, `.msixbundle`, `.appxbundle` ya da içinde PE bulunan klasör → Windows. `--platform` ile zorlanabilir.
- Paketler bellekte açılır, diske yazılmaz. İç içe en çok iki düzey (bundle → msix, msi → cab, .NET tek dosya paketi
  → derleme).
- `aegis run --platform windows` `static.enabled` ise aynı analizi koşu başında yapar (taşınabilir klasör, `.exe`'nin
  klasörü ya da paketli uygulamada `InstallLocation`); bulgular ve ipuçları koşuya girer.

### 3. Uygulamanın kendi ikilileri ve çalışma zamanı
Klasördeki her PE sınıflanır; **çalışma zamanı** sayılanlara kural uygulanmaz (yalnızca sayılır, raporda "atlandı"):
- Sürüm kaynağında `CompanyName` "Microsoft Corporation" olanlar (.NET çalışma zamanı, `System.*.dll`,
  `Microsoft.*.dll`, VC++ çalışma zamanı, `createdump.exe`).
- Ad listesi: `System.*.dll`, `Microsoft.*.dll` (sürüm bilgisi olmayan .NET kaynak DLL'leri için), `api-ms-win-*`, `ucrtbase.dll`, `vcruntime*.dll`, `msvcp*.dll`, `concrt*.dll`, `coreclr.dll`,
  `clrjit.dll`, `hostfxr.dll`, `hostpolicy.dll`, `libEGL.dll`, `libGLESv2.dll`, `ffmpeg.dll`, `d3dcompiler_*.dll`,
  `vk_swiftshader.dll`, `vulkan-1.dll` (Electron/Chromium bileşenleri).
- **.NET apphost:** aynı adlı `.dll` kardeşinde CLR başlığı bulunan ve `hostfxr` dizgesini içeren yerel `.exe`
  Microsoft'un başlatıcısıdır; ikili sertleştirme kuralları (001–005, 009) ona uygulanmaz, 006/010 uygulanır.

### 4. Kurallar (şiddet `config/severity_rules.yaml`'da; ADR 0006)

| Kural | Kontrol | Şiddet | Kapsam |
|---|---|---|---|
| `STATIC-WIN-001` ASLR yok | `DYNAMIC_BASE` yok ya da `.exe`'de yeniden konumlandırma tablosu silinmiş (`/FIXED`, `RELOCS_STRIPPED`) | medium | yerel ve karışık |
| `STATIC-WIN-002` Yüksek entropili ASLR yok | 64 bit, `DYNAMIC_BASE` var ama `HIGH_ENTROPY_VA` yok | low | yerel |
| `STATIC-WIN-003` DEP/NX yok | `NX_COMPAT` yok | medium | yerel ve karışık |
| `STATIC-WIN-004` CFG yok | `GUARD_CF` yok ya da Load Config `GuardFlags & CF_INSTRUMENTED == 0` | low | yerel (yalnız IL içeren .NET derlemelerinde uygulanmaz) |
| `STATIC-WIN-005` SafeSEH yok | 32 bit x86, `NO_SEH` yok ve Load Config `SEHandlerTable`/`SEHandlerCount` boş | low | yerel x86 |
| `STATIC-WIN-006` İmzasız ikili | Güvenlik dizini (Authenticode) boş | info | ikili başına |
| `STATIC-WIN-008` .NET debug yapılandırması | Derleme düzeyinde `DebuggableAttribute`, `DisableOptimizations` bayrağıyla | low | .NET |
| `STATIC-WIN-009` Tehlikeli içe aktarmalar | `strcpy`, `strcat`, `sprintf`, `vsprintf`, `gets`, `wcscpy`, `wcscat`, `lstrcpyA/W`, `lstrcatA/W`, `StrCpyA/W` | info | yerel; ikili başına tek bulgu, işlevler listelenir |
| `STATIC-WIN-010` `requireAdministrator` | Gömülü manifestte `requestedExecutionLevel level="requireAdministrator"` | info | `.exe` |
| `STATIC-WIN-011` `runFullTrust` | MSIX `rescap:Capability Name="runFullTrust"` | info | MSIX |
| `STATIC-WIN-012` Geniş kısıtlı yetki | MSIX `broadFileSystemAccess`, `allowElevation`, `packageManagement`, `unvirtualizedResources`, `inputInjectionBrokered` | low | MSIX; yetki başına |
| `STATIC-WIN-013` Electron Node erişimi | `webPreferences` içinde `nodeIntegration: true` ya da `contextIsolation: false` | medium (POSSIBLE) | Electron |
| `STATIC-WIN-014` Electron web güvenliği kapalı | `webSecurity: false` ya da `allowRunningInsecureContent: true` | medium (POSSIBLE) | Electron |
| `STATIC-WIN-015` Yükseltilmiş özel eylem | MSI `CustomAction` türünde `NoImpersonate` (0x800) + `InScript` (0x400) ve kaynağı ikili/exe/betik | low | MSI; eylem başına |
| `STATIC-WIN-016` Süresi geçmiş imza | Authenticode imzalayan sertifikanın `notAfter`'ı geçmiş ve zaman damgası (countersignature) yok | low | imzalı ikili |

- TDD-1'deki `STATIC-WIN-007` (gömülü sırlar) kullanılmaz: sırlar ortak tarayıcının `STATIC-SECRET-*` kurallarıyla
  bildirilir (WT08 → `STATIC-SECRET-AWS`). İmza **doğrulanmaz** (zincir ve özet kontrolü yok); 006 ve 016 yalnızca
  varlık ve tarih bilgisidir.
- Konum: `StaticLocation(file=<artifact içindeki göreli yol, iç içe için "paket.msix!/AppxManifest.xml">,
  element=<kısım, ör. "DllCharacteristics", "import strcpy", "webPreferences">)`; parmak izi dosya + öğedir.

### 5. Dizgeler ve sırlar
- PE'den ASCII ve UTF-16LE dizgeler (en az 6 karakter), .NET `#US` yığını, MSIX manifesti, Electron JavaScript'i ve
  MSI tabloları ortak `SecretScanner`'a verilir. Dizge çıkarma ikili başına 64 MB okuma ve 200 000 dizgeyle sınırlıdır.
- URL'ler `urls_in_code`/`candidate_hosts` ipuçlarına gider. .NET kullanıcı dizgeleri fuzz sözlüğüne
  (`input_constants`) **bu fazda girmez**: Android'deki gibi karşılaştırmada kullanıldığı bilinmeden bütün `#US`
  dizgeleri sözlüğü arayüz metinleriyle doldurur; IL karşılaştırma analizi W8'de değerlendirilir.

### 6. İpuçları
- `DynamicHints` yeni alan alır: `file_types: tuple[str, ...]` (MSIX `FileTypeAssociation` uzantıları; W8 için).
  MSIX protokolleri `deep_link_patterns`'a `"<şema>://*"` biçiminde girer. Olay şeması değişir (bu ADR kapsamında).

### 7. Güvenli sınırlar
- Tek PE en çok 512 MB; `pefile` `fast_load` ile açılır, yalnız gereken dizinler ayrıştırılır; bozuk PE bulgu
  üretmez, `skipped`'e nedenle yazılır, analiz sürer.
- Klasörde en çok 2000 kendi ikilisi; ZIP tabanlı paketler `check_archive` ile (üye sayısı, açılmış boyut, yol geçişi).
- MSI: `olefile` ile tablolar (`Property`, `File`, `Component`, `CustomAction`, `Binary`, `Media`); gömülü CAB
  yalnızca MSZIP ile açılır (LZX/Quantum → "atlandı" notu; WiX'in varsayılanı LZX olduğundan gerçek kurucular
  için LZX açıcı W9 gerçek uygulama turunda değerlendirilir), toplam açılmış boyut 2 GB, üye 20 000.
- .NET tek dosya paketi: başlık imzası bulunursa giriş tablosu okunur, girdiler bellekte; sıkıştırılmış girdi
  `zlib` ile 256 MB sınırında açılır.
- Hiçbir dosya çalıştırılmaz ya da diske açılmaz.

### 8. Eşdeğerlik
Sonuç işletim sisteminden bağımsızdır: Windows API'si kullanılmaz, dosya yolları `/` ile normalize edilir, sıralama
deterministiktir. Aynı girdi Linux ve Windows CI'da aynı `findings.json`'u üretir (birim testi + CI karşılaştırması).

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| `LIEF` | Ağır yerel bağımlılık; ihtiyaç `pefile` + `dnfile` ile karşılanıyor |
| MSI için Windows Installer COM / `msiexec /a` | Linux'ta yok; kurucuyu çalıştırmak W-K1 ile yasak |
| CAB için `cabarchive` | LGPL; MSZIP `zlib` ile birkaç düzine satırda açılıyor |
| İmzayı `WinVerifyTrust` ile doğrulamak | Windows'a bağlı; Linux'ta aynı sonuç ilkesini bozar |

## Sonuçlar

- WN02 → `STATIC-WIN-001`, `003`, `004` (ARM64'te yalnız `004`); `secure` derleme negatif kontrol. WT08 →
  `STATIC-SECRET-AWS`; WT09 → `STATIC-WIN-008`.
- `aegis static` APK dışındaki girdileri kabul eder; `aegis run --platform windows` STATIC fazını çalıştırır.
- Olay şeması değişir (`DynamicHints.file_types`).
