# 0088 — Yeniden başlatmanın hemen ardındaki çökme eski sürecindir

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-30 |
| **Faz** | 28j |
| **İlgili** | ADR 0033 (ağ kaosu) |

## Bağlam

Ağ kaosunda çökme, ondan önce bozulan yanıta bağlanır. Son başlatmadan önceki yanıtlar sayılmaz, çünkü onları eski süreç
almıştır.

Bir sürüm koşusunda (52619798439, tohum 2) T12 "bulunamadı" görünüyordu. Uygulama aslında üç kez çökmüş, üçü de
`STAB-CRASH-003` (açılışta çökme) diye bildirilmişti:

| Olay | Zaman (sn) |
|---|---|
| `/notes` yanıtı bozuldu | 852,13 |
| Araç uygulamayı yeniden başlattı | 852,17 |
| Eski süreç çöktü | 852,18 |
| Yeni süreç ilk yanıtını aldı | 853,48 |

1. Çökme başlatmadan sonra göründüğü için yanıt elendi ve çökme nedensiz kaldı.
2. Nedensiz çökme "ağ olmadan da oluyor" diye işaretlendi. Bu yüzden sonraki iki çökme de, bozuk yanıtları belli olduğu
   halde ağa bağlanmadı.

## Karar

1. Yeniden başlatma isteğinden sonraki yarım saniye içindeki çökme eski sürecin sayılır; eski yanıtlar elenmez.
2. Pencerede bozuk yanıt varken nedeni bulunamayan çökme "ağ olmadan da oluyor" diye işaretlenmez.

## Ölçüm

634 kayıttaki 47 açılış çökmesinin dokuzu bir yeniden başlatmadan sonra geldi. En erkeni 1,08 saniyede; tek istisna
yukarıdaki 0,01 saniyelik olay. Yarım saniyelik sınır ikisinin arasındadır.

## Sonuçlar

- Bozuk yanıtı uygulama diske yazar ve sonraki açılışta çökerse ilk çökmenin nedeni yine belirsiz kalır, ama aynı
  çökmenin sonradan ağa bağlanması engellenmez.
