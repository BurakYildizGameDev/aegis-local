# AegisTargetNative

AegisLocal'ın Windows çökme (`NTSTATUS`) ve statik PE başlığı denetimlerini doğrulamak için hazırlanmış, bilerek hatalı küçük bir C/Win32 test uygulamasıdır. Yalnızca test hedefidir; mağazaya ya da son kullanıcıya yönelik değildir ve bilerek eklenen hatalar düzeltilmemelidir.

## Arayüz ve Düğmeler

Pencere başlığı `AegisTargetNative`'dir. Pencere içinde dört Win32 denetimi bulunur (düğme metinleri UI Automation `Name` özelliği olarak kullanılır):

| Kimlik | Tür | Metin / Görev |
|---|---|---|
| `101` | `EDIT` | Kullanıcı metin girişi |
| `102` | `BUTTON` | `Yığın taşması` (WN01a'yı tetikler) |
| `103` | `BUTTON` | `Tampon taşması` (WN01b'yi tetikler) |
| `104` | `BUTTON` | `Kapat` (pencereyi ve uygulamayı kapatır) |

Komut satırında `--self-check` verildiğinde uygulama pencere açmadan `0` çıkış koduyla sonlanır. Sinyal doğrulaması için pencere açmadan hata tetikleyen iki komut satırı kipi daha bulunur:

- `--crash stack`: WN01a'yı (`trigger_stack_overflow`) doğrudan çağırır (`0xC00000FD`).
- `--crash buffer`: WN01b'yi 100 karakterlik sabit metinle doğrudan çağırır (`secure` derlemede `0xC0000409`).

## Bilerek Eklenen Hatalar ve Beklenen Çıkış Kodları

| Kimlik | Tetikleme | Mekanizma | Beklenen Çıkış Kodu / Sinyal |
|---|---|---|---|
| **WN01a** | `Yığın taşması` düğmesi | Her çağrıda `volatile` 4 KB yerel dizi ayıran sonsuz özyineleme | `0xC00000FD` (`STATUS_STACK_OVERFLOW`) |
| **WN01b** | `Tampon taşması` düğmesi | `EDIT` kutusundaki metni 16 baytlık yerel `char` dizisine sınırsız `strcpy` ile kopyalar | Kısa metinde hiçbir şey olmaz. 64 karakterden uzun metinde **`secure`** derlemede `/GS` güvenlik çerezi bozulur → `__fastfail` → `0xC0000409` (`STATUS_STACK_BUFFER_OVERRUN`). **`insecure`** derlemede (`/GS-`, çerez yok) davranış tanımsızdır (örneğin dönüş adresi bozulup `0xC0000005` erişim ihlaliyle çökebilir veya belirsiz biçimde sonlanabilir). |
| **WN02** | Statik PE analizi | Güvenlik azaltmaları kapalı (`insecure`) derleme | PE başlığında ASLR, DEP, CFG ve `/GS` eksik (kural kimliği W7'de adlandırılacaktır). `secure` derleme negatif kontroldür; WN02 bulgusu üretmemelidir. |

## Derleme Türleri ve Bayrakları

`build.ps1` iki derleme türü sunar (`x86`, `x64`, `arm64`):

- **`secure` (WN02 negatif kontrolü):**
  - Derleyici: `/nologo /W4 /O2 /GS /guard:cf /DUNICODE /D_UNICODE`
  - Bağlayıcı: `/DYNAMICBASE /NXCOMPAT /GUARD:CF /SUBSYSTEM:WINDOWS user32.lib`
  - `x64` ve `arm64` mimarilerinde ayrıca `/HIGHENTROPYVA` eklenir.
- **`insecure` (WN02):**
  - Derleyici: `/nologo /W4 /O2 /GS- /DUNICODE /D_UNICODE`
  - Bağlayıcı (`x86` ve `x64`): `/DYNAMICBASE:NO /NXCOMPAT:NO /FIXED /SUBSYSTEM:WINDOWS user32.lib` (CFG yok).
  - **`arm64` notu:** ARM64'te ASLR ve DEP kapatılamaz: bağlayıcı `/DYNAMICBASE:NO` ve `/FIXED`'i desteklemez, Windows on ARM da `/NXCOMPAT:NO` ile bağlanmış ARM64 programını çalıştırmaz. `arm64` `insecure` derlemesinde yalnızca `/GS-` uygulanır ve CFG yoktur.

Çıktılar `out/<arch>/<variant>/AegisTargetNative.exe` yoluna yazılır; ara dosyalar (`main.obj`) da aynı dizinde kalır. `build.ps1`, derleme sonrasında `dumpbin /headers` çıktısından `DLL characteristics` satırlarını ekrana yazdırır.

## `build.ps1` Örnekleri

PowerShell 5.1 ile depo kökünden çalıştırma:

```powershell
# x64 güvenli ve güvensiz derlemeler
powershell -File test-targets/windows/AegisTargetNative/build.ps1 -Arch x64 -Variant secure
powershell -File test-targets/windows/AegisTargetNative/build.ps1 -Arch x64 -Variant insecure

# x86 ve arm64 derlemeleri
powershell -File test-targets/windows/AegisTargetNative/build.ps1 -Arch x86 -Variant secure
powershell -File test-targets/windows/AegisTargetNative/build.ps1 -Arch arm64 -Variant insecure

# Hızlı doğrulama (--self-check çıkış kodu 0)
.\test-targets\windows\AegisTargetNative\out\x64\secure\AegisTargetNative.exe --self-check
.\test-targets\windows\AegisTargetNative\out\x64\insecure\AegisTargetNative.exe --self-check

# UI'siz çökme sinyali doğrulaması
.\test-targets\windows\AegisTargetNative\out\x64\secure\AegisTargetNative.exe --crash stack
.\test-targets\windows\AegisTargetNative\out\x64\secure\AegisTargetNative.exe --crash buffer
```
