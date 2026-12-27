# 0069 — Flutter'ın erişilebilirlik çökmesi tetiklenmez, kalanı "olası" sayılır

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-27 |
| **Faz** | 25b |
| **İlgili** | ADR 0068 |

## Bağlam

AppFlowy her 10 dakikalık turda birkaç kez `STATUS_FATAL_USER_CALLBACK_EXCEPTION` (0xC000041D) ile çöküyordu ve nedeni bilinmiyordu.
52111441084 koşusunda iki tur hata ayıklayıcıyla yapıldı, ayrıca aynı rastgele dokunuşlar ekran okuması açık ve kapalı ikişer kez
12'şer dakika denendi:

| Kol | Dokunuş | Çökme |
|---|---|---|
| UIA okuması açık | 3142 | 4 |
| UIA okuması kapalı | 3223 | 0 |

Bu dört çökme 0xC0000005 ile bitti, dökümleri alınmadı. Turlardaki yedi çökmenin dökümü Flutter 3.41.9'un sembolleriyle çözüldü. Yedisi de `flutter_windows.dll` içinde boş işaretçi okumasıdır:

- **5 kez** `FlutterPlatformNodeDelegate::ChildAtIndex`: UIA, güncellemeyle silinmiş bir alt öğeyi ister. Flutter'da
  [#195399](https://github.com/flutter/flutter/issues/195399); düzeltmesi ana dalda, 3.47.9'da yok.
- **2 kez** `FlutterPlatformNodeDelegateWindows::HitTestSync`: noktadaki öğe sorulur. Flutter'da
  [#192180](https://github.com/flutter/flutter/issues/192180); düzeltmesi (#198220) henüz birleşmedi.

İkinci grubu araç kendisi tetikliyordu. ADR 0068 Flutter alanında nokta sorgusunu kaldırmıştı, ama karar öğenin `flutter` işaretine
bakıyordu. İki çökmede de `set_value` çağrıldı, yani işaret yoktu; neden konmadığı kayıttan anlaşılmıyor.

Windows olay günlüğü bu çökmelerde modül adı vermedi, bu yüzden araç nedeni kendi kaydından göremez.

## Karar

1. Metin yazılacak noktadaki pencerenin sınıfı `FLUTTERVIEW` ise öğenin işaretine bakılmadan yalnız klavye kullanılır.
2. Hedefte Flutter penceresi okunduysa ve süreç 0xC0000005 ya da 0xC000041D ile çöktüyse bulgu "olası" sayılır ve açıklamasına
   bilinen Flutter hatası yazılır. Olay günlüğü başka bir modül gösteriyorsa bulgu eskisi gibi "doğrulanmış" kalır.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Çökmeyi hiç bildirmemek | Ekran okuyucu kullanan kişi bunu yaşar; uygulamanın kendi hatası da olabilir |
| Flutter'da ağacı hiç okumamak | Kalan çökmeyi de önler, ama görülen ekran 47'den kör moddaki 3'e döner |

## Sonuçlar

- `ChildAtIndex` çökmesi sürer: ağaç okunduğu sürece araçtan önlenemez, Flutter'ın düzeltmesiyle biter.
- Flutter uygulamasının kendi yerel kodundaki bir erişim hatası, modülü bilinmiyorsa o da "olası" görünür.
