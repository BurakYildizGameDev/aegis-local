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
