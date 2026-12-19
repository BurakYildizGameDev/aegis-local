# PE test örnekleri (ADR 0045)

Statik analiz birim testleri içindir; testlerde çalıştırılmaz, yalnızca bayt olarak okunur. Hepsi bu deponun
"Windows hedefleri" iş akışının (`win-targets.yml`, koşu `49920330402`) ürettiği derlemelerdir.

| Dosya | Kaynak | Beklenen |
|---|---|---|
| `native/x64-insecure.exe`, `native/x86-insecure.exe` | AegisTargetNative `insecure` (`/DYNAMICBASE:NO /NXCOMPAT:NO /FIXED`, CFG yok) | `STATIC-WIN-001`, `003`, `004` (WN02) |
| `native/arm64-insecure.exe` | AegisTargetNative `insecure`, ARM64 (ASLR/DEP kapatılamaz) | yalnız `STATIC-WIN-004` |
| `native/*-secure.exe` | AegisTargetNative `secure` | sertleştirme bulgusu yok (x86'da SafeSEH tablosu var) |
| `dotnet/AegisTargetWin-buggy.dll` | AegisTargetWin Debug (`DebuggableAttribute` iyileştirmeyi kapatır, sahte AWS anahtarı `#US`'ta) | `STATIC-WIN-008` (WT09), `STATIC-SECRET-AWS` (WT08) |
| `dotnet/AegisTargetWin-fixed.dll` | AegisTargetWin Release | `008` yok; yalnız IL içerir → CFG kuralı uygulanmaz |
| `dotnet/AegisTargetWin.exe` | .NET apphost (Microsoft başlatıcısı) | apphost; sertleştirme kuralları uygulanmaz |
| `dotnet/System.Numerics.dll` | .NET çalışma zamanı (CompanyName Microsoft Corporation) | çalışma zamanı, atlanır |

Hiçbiri imzalı değildir (`STATIC-WIN-006` bilgi düzeyinde beklenir).
