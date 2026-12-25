# 0060 — Arka planda kapatılınca bozulan kayıt dosyası

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-25 |
| **Faz** | 22b |
| **İlgili** | ADR 0010 (depolama taraması), ADR 0021 (stres senaryoları), ADR 0038 (emülatörde `su 0`) |

## Bağlam

Sistem bellek açmak için arka plandaki uygulamayı her an kapatabilir. Kaydını önce boşaltıp sonra yazan oyun o sırada
kapatılırsa oyuncunun ilerlemesi kaybolur. Çökme olmadığı için bugünkü kurallar bunu görmez. Oyunun ekranından da
anlaşılmaz: araç bölümü ya da puanı bilmez.

## Karar

1. Yeni eylem eklenmez. Var olan `process_death` senaryosunda uygulamanın dosyalarına üç kez bakılır: arka plana
   alınmadan önce, süreç öldürülünce ve yeniden açılınca.
2. `STAB-SAVE-001` (MEDIUM): önce sağlam olan dosya süreç ölünce boş, bozuk ya da kayıpsa ve yeniden açılan uygulama onu
   onarmadıysa bildirilir. Yarısından küçük yazılan dosya onarılmış sayılmaz: uygulama baştan başlamıştır. Boş ve bozuk
   dosya "muhtemel", kaybolan dosya "olası": uygulama onu bilerek silmiş olabilir.
3. Bozulma yalnız doğrulanabilen biçimlerde aranır: JSON, XML, gzip, zip. Başka biçimde yalnız boşalma ve kaybolma görülür.
   Küçülen ama sağlam dosya bulgu değildir.
4. Geçici, yedek, kilit, günlük ve önbellek dosyaları izlenmez. Hasarlı dosyanın yanında yedeği varsa bildirilmez; Android'in
   ayar dosyaları böyle onarılır. Veritabanlarına bakılmaz, SQLite'ın kendi günlüğü vardır.
5. Dosyalar debuggable uygulamada `run-as`, root'lu emülatörde `su 0` ile okunur. İkisi de yoksa denetim yapılmaz. İçerik
   bilgisayarın diskine yazılmaz; rapora dosya adı ve boyut girer. `platform.android.stress.check_saves: false` kapatır.
6. Bir seferde en çok 200 dosya ve 8 MB okunur, son değişenler önce. Kaç dosyanın izlendiği koşu kaydına yazılır.

## Sonuçlar

- Kapatma, arka plana alındıktan en az 1 sn sonra yapılır: kaydını bundan kısa sürede yazan uygulamanın hatası görülmez.
- Paylaşılan depolamadaki (`/sdcard`) kayıtlar izlenmez.
- Uygulama kaydı bozuk bulup oyuncuya sorarsa bu da bulgudur: kayıt yine kaybolmuştur.
- Kural, kaydını bilerek yitiren oyunla (`oyun`, `kayit` sürümü) ve sağlam eşiyle cihazda denenir.
