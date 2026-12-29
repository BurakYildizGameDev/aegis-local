# 0078 — Uygulama turunda ölen emülatör diğer çizim yoluyla yeniden denenir

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-29 |
| **Faz** | 26t |

## Bağlam

Gerçek uygulama turlarının 1162 koşusundan 19'unda emülatör koşu sırasında kayboldu. Hep aynı uygulamalarda oluyordu
ve günlükte neden yazmıyordu. Emülatörün çıkış kodu kaydedilince bellek hatası (139, `Segmentation fault`) görüldü.

## Ölçüm

Android 14, uçak modu, emülatör 37.3.10:

| Çizim yolu | Eski yolda çöken 5 uygulama | `swangle` ile çöken 29 uygulama |
|---|---|---|
| `swiftshader_indirect` (şimdiki) | 5 çöktü (139) | 28 bitti; saber bir koşuda yarıda kaldı, sonrakinde bitti |
| `swangle_indirect` | 5 bitti | 29 çöktü, hepsi ilk açılışta |

`lavapipe` ve Vulkan'ı kapatılmış `swangle_indirect`, ikinci gruptan denenen sekiz uygulamada da çöktü (132,
`Illegal instruction`). Vulkan'ı kapatılmış `swiftshader_indirect` ilk grupta yine 139 ile çöktü.

## Karar

Varsayılan `swiftshader_indirect` kalır. Gerçek uygulama turunda emülatör süreci ölürse emülatör
`swangle_indirect` ile sıfırdan açılır ve uygulama bir kez daha koşulur; rapora ikinci koşu girer. O da çökerse
ilk koşunun kaydı kalır. Süreç yaşıyorsa (cihaz yalnızca kilitlendiyse) yeniden denenmez.

## Reddedilen

- Varsayılanı `swangle_indirect` yapmak: kurtardığından çok uygulamayı çökertiyor.

## Sonuçlar

- Doğrulama (52565205691): eski yolda çöken beş uygulamanın beşi de ikinci denemede bitti; ludo ve saber ilk
  denemede bitti, yeniden denenmedi.
- Saber eski yolda bir kez yarıda kalmıştı, `swangle` ile ise çöküyor: yeniden deneme onu kurtaramaz.
- Kullanıcının bilgisayarındaki davranış değişmez; aracın ekransız başlattığı emülatör eski yolla açılır.
