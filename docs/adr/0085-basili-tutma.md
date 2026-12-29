# 0085 — Keşif dokunulabilen öğeyi basılı da tutar

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-29 |
| **Faz** | 28d |
| **İlgili** | ADR 0059 (oyunlarda basılı tutma), ADR 0083 (yeni öğe önce) |

## Bağlam

Basılı tutma yalnız dokunulamayan öğede adaydı. Oysa liste menüsü, çoklu seçim ve düzenleme ekranı çoğu uygulamada
hem dokunulabilen hem basılı tutulabilen öğeden açılır. Bir uygulamada ekrandaki tek yazı "düzenlemek için basılı
tut" diyordu; araç 162 kez dokundu, hiç basılı tutmadı ve tek ekran gördü.

ADR 0059 basılı tutmayı ağaçsız oyun ekranlarında denemiş ve reddetmişti. Bu karar yalnız öğe ağacında "basılı
tutulabilir" işaretli öğeler içindir; oyun ızgarası değişmez.

## Karar

1. Ekrandaki denenmemiş gezinme adayları bitince, hem dokunulabilen hem basılı tutulabilen öğe bir kez basılı tutulur.
2. Aynı pencerede aynı türden öğeler (aynı kimlik ya da aynı listenin satırları) bir kez denenir; pencere başına en çok
   beş tür.
3. Tehlikeli ve yasak öğeler basılı tutulmaz.

## Ölçüm

40 gerçek uygulama, iki tohum, onar dakikalık koşular (toplam 160 koşu):

| | Eski, tohum 1 | Yeni, tohum 1 | Eski, tohum 2 | Yeni, tohum 2 |
|---|---|---|---|---|
| Görülen ekran | 1908 | 1821 | 1938 | 2048 |
| Dokunulan farklı öğe | 3185 | 3056 | 3005 | 3230 |
| Bulgu türü (uygulama başına, toplam) | 24 | 28 | 26 | 22 |

- Ortalamada kazanç da kayıp da yok: ekran farkı uygulama başına −2,2 (standart hata 2,3) ve +2,8 (standart hata 2,8).
- Keşifte basılı tutma 114'ten 195'e, bununla açılan yeni ekran 16'dan 22'ye çıktı (yeni kolda iki uygulama fazla).
- Kararı başlatan uygulama tek ekrandan dört ekrana çıktı; iki tohumda da ikişer ekran basılı tutunca açıldı.
- Ek denemelerin yeni ekran açma oranı (yaklaşık %7) dokunmanınkinden (%17) düşük. Bu yüzden basılı tutma öne alınmadı,
  gezinme adayları bitince denenir.
