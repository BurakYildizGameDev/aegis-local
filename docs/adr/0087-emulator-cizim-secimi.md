# 0087 — Emülatörün çizim yolu ayarlanabilir, ölümü adıyla söylenir

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-30 |
| **Faz** | 28g |
| **İlgili** | ADR 0078 (CI'da diğer çizim yoluyla yeniden deneme) |

## Bağlam

Bazı uygulamalar emülatör sürecini çökertir (ADR 0078). CI turu bunu görüp öbür çizim yoluyla yeniden dener. Kendi
bilgisayarında koşan kullanıcı ise yalnız cihaz hatası görüyordu; nedeni ve ne yapacağını bilemiyordu.

## Karar

1. `platform.android.emulator_gpu` aracın başlattığı emülatörün çizim yolunu seçer. Verilmezse davranış değişmez.
2. Aracın başlattığı emülatör koşu bitmeden kapanmışsa çıkış kodu, günlük yolu ve denenecek ayar yazılır.

## Reddedilen

- Kendiliğinden yeniden koşmak: koşu süresini kullanıcıya sormadan ikiye katlar ve iki kayıt bırakır.
- Varsayılanı değiştirmek: `swangle_indirect` kurtardığından çok uygulamayı çökertiyor (ADR 0078).

## Sonuçlar

- Yapılandırma şemasına isteğe bağlı bir alan eklenir; eski dosyalar geçerlidir.
- Kullanıcının kendi açtığı emülatörün süreci izlenmez, uyarı orada çıkmaz.
