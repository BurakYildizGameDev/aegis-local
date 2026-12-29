# 0081 — Takılan keşif, bileşen fazında açılan sayfalardan sürer

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-29 |
| **Faz** | 26y |
| **İlgili** | ADR 0026 (bileşen fazı) |

## Bağlam

Bileşen fazı keşiften önce dışa açık sayfaları (activity) doğrudan başlatır, ama keşif bu bilgiyi kullanmıyordu.
372 gerçek uygulama kaydında:

- 95 kayıtta keşfin en az son 90 saniyesi hiç yeni ekran getirmedi.
- 46 uygulamada en az iki denetimi olan 81 sayfa yalnız bileşen fazında görüldü, keşif onlara girmedi.
- Quote Unquote'ta keşif yönerge sayfasını 66 kez kaydırıp 66 kez döndürdü; 14 denetimli ayar sayfası hiç gezilmedi.

## Karar

1. Bileşen fazında extra'sız açılan ve en az iki denetimi olan sayfalar not edilir.
2. Keşif 45 saniye yeni ekran görmezse, penceresi keşifte henüz görülmemiş bir sayfa açılır. Her sayfa en çok bir kez;
   fazın son 20 saniyesinde açılmaz.
3. Bu açılışta çıkan çökme, bileşen fazındaki gibi o bileşenin doğrudan başlatılmasına bağlanır.

## Sonuçlar

- Kullanıcının normalde menüden geldiği sayfa eksik verilerle açılmış olabilir. Bu yüzden yalnız takılınca kullanılır.
- Bileşen fazı kapalıysa ya da sayfa dışa açık değilse davranış değişmez.
- Görüntüsü sürekli değişen oyunlarda her kare yeni ekran sayılabildiği için bu kural devreye girmeyebilir.
