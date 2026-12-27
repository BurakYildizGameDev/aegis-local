# 0068 — Windows'ta Flutter ekranı beklenir, kör ekranda uygulama kapatılmaz

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-27 |
| **Faz** | 24d |
| **İlgili** | ADR 0047, ADR 0048, ADR 0064 |

## Bağlam

2026-12-27 gece turunda on bir gerçek Windows uygulamasından onunda hedef ekranların en az %95'inde UI ağacı okundu. AppFlowy (Flutter)
ise 234 ekran okumasının 214'ünde kördü ve 10 dakikada 195 kez yeniden başlatıldı. Kayıttan üç neden çıktı:

1. Flutter, UIA ağacını ilk okumadan sonra kuruyor. Açılıştan sonraki ilk okuma 1 öğe veriyor, 0,3 saniye sonraki 25.
2. Ekran sınırı dolunca BACK gönderiliyor, BACK uygulamayı kapatıyor. ADR 0064 bunu yalnızca öğesi okunan ekranda önlüyordu;
   kör ekranda aday olmadığı için BACK sürüyordu. Uygulama yeniden açılınca ilk okuma yine kör olduğundan döngü bitmiyordu.
3. `ValuePattern.SetValue` 17 yazma denemesinin 16 tanesinde hata verdi; başarılı yazma sayısı 0.

İlk düzeltmeden sonraki turda (52084467933) kör ekran 0/24'e, yeniden başlatma 16'ya indi, ama iki eksik kaldı: Ctrl+A işlemediği
için metinler üst üste ekleniyordu, giriş ekranındaki düğmeler de UIA'da düz yazı olduğundan hiç denenmiyordu.

İkinci turda (52086411602) üst üste ekleme bitti ve düz yazı düğmeler denendi, ama simgeli düğmeler ("Anonymous", "Settings")
adlı görüntü olarak bildirildiği için yine denenmedi. Üçüncü turda (52088370300) bunlar da denenince giriş aşıldı, görülen ekran 4'ten
47'ye çıktı. Bazı açılışlarda dolu ekrandan yalnız işlevsiz bir yazı bildirildiği için araç ona 233 kez dokundu.

Dördüncü turda (52090284629, yalnız AppFlowy) başarılı metin yazma 7/15'ten 71/73'e çıktı, yeniden başlatma 47'den 33'e indi; ekran sayısı 47'de
kaldı. Uygulama üçüncü turda 8, dördüncüde 5 kez `STATUS_FATAL_USER_CALLBACK_EXCEPTION` ile çöktü. Kayıtta süreç yazmadan önce, bir
önceki dokunuştan ya da ondan sonraki ekran okumasından sonra ölüyor. Nedeni bilinmiyor; Flutter'ın yalnız erişilebilirlik açıkken
görülen bir hatası olabilir.

## Karar

1. Etkileşimli öğesi olmayan Flutter penceresi 0,25 saniye arayla yeniden okunur; pencere başına en çok 2 saniye beklenir.
2. Ekran sınırı dolmuş kör ekranda BACK daha önce uygulamadan çıkardıysa karar ızgara stratejisine bırakılır (bütün platformlar).
3. UIA sağlayıcısı değer yazmayı hatayla reddederse metin klavyeyle yazılır. Öğe hedef sürece ait değilse eskisi gibi yazılmaz.
4. Tuşlar gerçek klavyedeki gibi tarama koduyla gönderilir (bütün Windows uygulamaları). Klavyeye düşülen yolda "tümünü seç"ten
   sonra 0,15 saniye beklenir.
5. Flutter penceresinde en çok 40 karakterlik adı olan yazı, grup ve görüntüler dokunulabilir sayılır.
6. Flutter alanlarına yalnız klavyeyle yazılır ve alan geri okunmaz (hemen okunan değer yarımdı). Bu yüzden Flutter'da
   metin uzunluğu kuralı (INP-LEN-001) çalışmaz. Klavye yolunda boş metin alanı temizler.
7. Ekranda yalnız tahmini dokunma yerleri varsa ve hepsi denendiyse ekran ızgarayla sürülür.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Her kör pencerede beklemek | Gerçekten kör uygulamaları (oyun) her açılışta yavaşlatır |
| Kör ekranda BACK'i hiç göndermemek | BACK'in ekrandan çıkardığı uygulamalarda gezinme kaybolur |

## Sonuçlar

- Ağacını hiç vermeyen Flutter uygulaması pencere başına 2 saniye kaybeder, sonra eskisi gibi kör modda sürer.
- Flutter'da düğme olmayan kısa yazılara da dokunulur; bu dokunuşlar boşa gider.
- AppFlowy'de kalan 33 yeniden başlatmanın çoğu, ağacı eksik gelen ekranda dokunuşların etkisi görülmediği için gönderilen BACK'tendir.
- AppFlowy'deki çökme bulgusu gerçek bir çökmedir, nedeni sonradan bulundu: Flutter'ın yalnız ekran okunurken görülen iki hatası (ADR 0069).
