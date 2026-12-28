# 0073 — Bomboş ekranda döndürmek yerine içerik beklenir

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-28 |
| **Faz** | 26h |
| **İlgili** | ADR 0039 (ekran sınırı ve BACK), ADR 0070 (uygulamadan çıkaran aksiyon) |

## Bağlam

GreenStash bazı açılışlarda ilk ekranını geç dolduruyor. O sırada ağaçta yazı da denetim de yok; keşfin elinde yalnız
"döndür" ve BACK kalıyordu. Araç yaklaşık 1,5 saniyede bir döndürüyor, sekiz etkisiz döndürmeden sonra BACK ile çıkıp
uygulamayı yeniden açıyordu. Dört kaydın dördünde ekran keşif boyunca (yaklaşık 7,5 dakika) hiç dolmadı.

202 uygulamalık turda kuralın koşulu 31 uygulamada en az bir kez görüldü; boşa giden aksiyonların çoğu iki
uygulamadaydı.

## Karar

Hedef uygulamanın ekranında yazı ve açıklama yoksa, adaylar da yalnız döndürme ve BACK ise keşif 5 saniye bekler
(`BLANK_WAIT_MS`). Aynı ekranda art arda 3 bekleme sonuç vermezse (`BLANK_WAIT_LIMIT`) eski davranışa dönülür. İşe yarayan
bekleme sayacı sıfırlar.

Yazısı olup düğmesi olmayan ekranda beklenmez: o ekran yüklenmiştir.

## Ölçüm

Eski kod 52371276366, yeni kod 52371289126; uçak modunda, 10 dakikalık koşular (görülen ekran):

| Uygulama | Eski | Yeni | Bekleme: işe yarayan / yaramayan |
|---|---|---|---|
| GreenStash (3 koşu) | 6, 12, 2 | 30, 34, 28 | 3 / 0 |
| SudoQ | 29 | 29 | 2 / 3 |
| Exodus | 26 | 25 | 0 / 3 |
| mOTP | 7 | 8 | 0 / 3 |
| Quillpad | 95 | 80 | 0 / 3 |
| Just Player, Paridroid, SolitaireCG (2 koşu) | 17, 7, 1, 1 | 9, 8, 1, 1 | bekleme olmadı |

## Sonuçlar

- İşe yaramayan beklemenin bedeli ekran başına en çok 15 saniye.
- SolitaireCG'de kural işlemedi, uygulama tek ekranda kalıyor; ayrı bir sorun.
- Kural yalnız varsayılan keşif stratejisinde (`unvisited_first`).
