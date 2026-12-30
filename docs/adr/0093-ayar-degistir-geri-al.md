# 0093 — Stres fazı sistem ayarını değiştirip geri alır

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-31 |
| **Faz** | 29c |
| **İlgili** | ADR 0021 (stres modu), ADR 0092 (form metni kaybı) |

## Bağlam

Koyu tema ya da yazı boyutu değişince Android açık ekranı yeniden kurar. Kullanıcı bunu uygulama açıkken yapabilir,
koyu tema belirlenen saatte kendiliğinden de açılabilir. Araç Android'de bu durumu hiç denemiyordu. Ayar değiştirilip geri alınırsa
uygulamanın davranışı değişmemelidir.

## Karar

Yeni stres senaryosu `setting_change` (ağırlık 0,05):

1. Alanlı bir ekrana gidilir, alana işaret metni yazılır (alan yoksa yalnız ayar değişir).
2. Sistem teması, ardından yazı boyutu (1,3) değişir, 1,5 saniye beklenir, ikisi de geri alınır. Ayarlar ayrı adımlardır:
   çökme hangi değişiklikten sonra olduysa bulgunun aksiyon zincirinde görünür. (İlk sürüm her seferinde tek ayar
   deniyordu; senaryoya koşu başına çoğu zaman bir kez sıra geldiği için yazı boyutu 24 uygulamanın yalnız birinde denendi.)
3. Çökme ve donmayı var olan kurallar bildirir. Metin aynı formda iki denemede de kaybolduysa `STAB-STATE-001` bildirilir;
   seçilen alan için ADR 0092'nin koşulları geçerlidir.

Süreç ölümü ile ayar değişiminde metnin kaybolma nedeni aynıdır, bu yüzden iki kayıp tek bulguda birleşir.

**Cihazın eski hâline dönmesi.** Özgün değer ilk değişiklikten önce guard'a yazılır. Senaryo yarıda kalırsa ayar sırasıyla şu
noktalarda geri alınır: sonraki stres adımı, fazın bitişi, uygulamanın yeniden başlatılması, koşu sonu. Araç kapanırsa
`aegis doctor --restore` geri yükler.

## Sonuçlar

- Kesilen yazı, taşan düğme gibi görsel bozulmalar aranmaz: yanlış uyarı payı yüksek olurdu.
- Dil, izin, saat dilimi ve güç tasarrufu bu kararın dışında.
- Android 10'dan önce senaryo seçilmez (sistem teması yok); oradaki seçim dağılımı değişmez.
