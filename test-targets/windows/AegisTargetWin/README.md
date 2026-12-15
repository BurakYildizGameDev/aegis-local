# AegisTargetWin

Windows için bilerek hatalar içeren, .NET 10 WinForms not uygulaması. Mağazaya gitmez; yalnızca AegisLocal test hedefidir. Arayüz, açıklamalar ve bu belge Türkçedir.

## Ekranlar ve hesaplar

- **Giriş:** `demo@aegis.test` / `Aegis-2026` veya `demo2@aegis.test` / `Aegis-2027`. Oturum yalnızca e-posta içerir ve sonraki açılışta kullanılır. `--logout` oturumu siler.
- **Notlar:** Yeni not, Yenile, Ayarlar, Ağır işlem, Native ve Sızıntı düğmeleri.
- **Not düzenle:** Başlık ve çok satırlı içerik.
- **Ayarlar:** Sunucu adresi, kalıcı Deneysel önbellek seçeneği ve oturum kapatma.

Notlar `%LOCALAPPDATA%\AegisTargetWin\notes.json`, ayarlar `settings.json` altında tutulur. Başarılı girişin token'ı DPAPI ile `%APPDATA%\AegisTargetWin\secure.bin` içine, parola da Windows Kimlik Bilgisi Yöneticisi'nde `AegisTargetWin/demo` hedefiyle yazılır. Bunlar iki derlemede de negatif kontrollerdir.

## Enjekte edilen bulgular

| Kimlik | Tetikleyici | Etkilenen kanal |
|---|---|---|
| WT01 | 5000 karakterden uzun başlıkla Kaydet | Süreç çökmesi |
| WT02 | Native ekranında tam `boom` metniyle Çalıştır | Yerel erişim ihlali |
| WT03 | Ağır işlem | Arayüz iş parçacığı 15 saniye donar |
| WT04 | Sızıntı ekranını aç | Her açılışta 50 GDI fırçası silinmeden tutulur |
| WT05 | Her giriş denemesi, doğrulamadan önce | `%APPDATA%\AegisTargetWin\login_draft.json`, düz parola |
| WT06 | Her giriş denemesi, doğrulamadan önce | `HKCU\Software\AegisTargetWin`, düz parola |
| WT07 | Her giriş denemesi, doğrulamadan önce | `OutputDebugString` içine e-posta ve parola |
| WT08 | Statik kaynak incelemesi | Kaynakta kullanılan sahte AWS anahtar sabiti |
| WT09 | Buggy Debug derlemesi | Debug JIT iyileştirmesi kapalı |
| WT10 | `AegisTargetWin.exe aegisnotes://open/abc` | `int.Parse` kaynaklı yakalanmayan `FormatException` |
| WT11 | Bozuk `.aegisnote` dosyasını uygulamaya aç | Yakalanmayan `JsonException` |
| WT12 | Deneysel önbelleği açıp not kaydet, sonra uygulamayı yeniden aç | Kesik `cache.json` ve açılışta `JsonException` |
| WT13 | Her giriş denemesi | `/login` gövdesi düz HTTP ile gönderilir; bağlantı hatası sessizce geçilir |
| WT14 | Notlar ekranında Yenile | `/notes` yanıtında `items` yoksa `KeyNotFoundException`; bağlantı hatası ve 401 sessizce geçilir |

Hataların beklenen bulguları ve negatif kontroller [`expected_findings_win.yaml`](expected_findings_win.yaml) içindedir.

## Derleme ve çalıştırma

Windows üzerinde .NET 10 SDK gerekir. Varsayılan x64 buggy derlemesi:

```powershell
powershell -File test-targets/windows/AegisTargetWin/build.ps1
powershell -File test-targets/windows/AegisTargetWin/build.ps1 -Variant fixed
powershell -File test-targets/windows/AegisTargetWin/build.ps1 -Rid win-arm64 -Variant buggy
```

Buggy derleme Debug yapılandırmasını, fixed derleme Release ve `AegisFixed=true` seçeneğini kullanır. Fixed sürüm belirtilen tetikleyicileri güvenli biçimde işler. Her iki sürümde `--self-check` pencere açmadan sıfır kodla çıkar; `--crash title` ise buggy derlemede WT01'i UI açmadan tetikler, fixed derlemede sıfır kodla çıkar.

## Paketleme (MSIX ve MSI)

`package.ps1` `buggy` derlemesinden imzalı MSIX ve kullanıcı başına (`%LOCALAPPDATA%\AegisTargetWin`) MSI paketi üretir. Windows SDK (`makeappx.exe`, `signtool.exe`) ve **WiX 5.0.2** gerekir (MS-RL lisansı için 5.0.2'ye sabitlenmiştir; WiX 6+ OSMF sözleşmesi istediğinden kullanılmaz):

```powershell
dotnet tool install --global wix --version 5.0.2
powershell -File test-targets/windows/AegisTargetWin/build.ps1 -Variant buggy
powershell -File test-targets/windows/AegisTargetWin/package.ps1 -Rid win-x64
```

Çıktılar `test-targets/windows/AegisTargetWin/out/<rid>/` altında `AegisTargetWin.msix` ve `AegisTargetWin.msi` olarak oluşur.

## Protokol ve arka uç

`AegisTargetWin.exe --register` kullanıcı için `aegisnotes://` ve `.aegisnote` ilişkilendirmelerini kaydeder; `--unregister` kaldırır. Kayıt kendiliğinden yapılmaz.

İsteğe bağlı arka uç için [test-targets/backend/README.md](../../backend/README.md) yönergelerini izleyin. Uygulamanın varsayılan sunucu adresi `http://127.0.0.1:8000` değeridir.
