# 0041 — Windows yapılandırması ve ortam algılama

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-15 |
| **Faz** | W2 |
| **İlgili** | ADR 0011, W4 |

## Bağlam

Windows sürücüsü W4'te gelecek. Öncesinde platform ayarlarının sözleşmesi, Windows ortamını güvenilir
algılama ve desteklenmeyen Windows koşusunun açıkça durması gerekiyor. Kayıt defterindeki `ProductName`
Windows 11 sistemlerinde de `Windows 10` olabildiği için ürün adını belirlemek üzere kullanılamaz.

## Karar

`platform.windows` ayarları varsayılan olarak yalıtımı kapatır, UIA ağacını 30 derinlik ve 2000 öğeyle
sınırlar, okumayı 3000 ms'de durdurur; geri davranışı `escape_then_close`, başlatma yöntemi `exe` olur.
Onay ve iptal düğmesi adları Türkçe ve İngilizce eşanlamlıları içerir. AppData yolları `%APPDATA%\{app}`
ve `%LOCALAPPDATA%\{app}` olur.

| Alan | Varsayılan |
|---|---|
| `isolation` | `none` (`none`, `sandbox`, `hyperv`, `remote`) |
| `ui.max_depth` / `ui.max_elements` / `ui.read_timeout_ms` | `30` / `2000` / `3000` |
| `back_strategy` | `escape_then_close` (`escape_then_close`, `escape`, `close`) |
| `confirm_button_names` | `OK`, `Tamam`, `Yes`, `Evet`, `Save`, `Kaydet`, `Open`, `Aç` |
| `cancel_button_names` | `Cancel`, `İptal`, `No`, `Hayır`, `Close`, `Kapat` |
| `app_data_paths` | `%APPDATA%\{app}`, `%LOCALAPPDATA%\{app}` |
| `launch` | `exe` (`exe`, `aumid`, `shell`) |

Windows ürün adı kayıt defterindeki build numarası ve `InstallationType` üzerinden türetilir. Böylece
`ProductName` değerinin eski/genel metni sürüm algılamasını yanıltmaz. `aegis doctor` sürüm, tür, mimari,
yönetici yetkisi, Sandbox, wsb, Hyper-V, Smart App Control, oturum ve DPI bilgisini gösterir.

`aegis run --platform windows`, yapı dosyasını doğruladıktan sonra W4'e kadar açıkça
`Windows sürücüsü henüz yok (Doküman 5, W4)` hatasıyla durur. Bu aşamada Windows uygulaması çalıştırılmaz.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Ürün adını `ProductName` kayıt defteri değerinden almak | Windows 11'de bu değer `Windows 10` olabildiğinden güvenilir değil. |
| Sürücü olmadan koşuyu sürdürmek | Windows hedefi üzerinde uygulanabilir aksiyon sağlayacak sürücü henüz yok. |

## Sonuçlar

Yapılandırma şeması genişler; mevcut ayar dosyaları varsayılanları alarak çalışmayı sürdürür. Windows
ortam algılama modülü Windows dışı sistemlerde güvenle içe aktarılır ve Windows'a özgü çağrıları yalnızca
Windows'ta yapar. Sürücü davranışı W4'e bırakılmıştır.
