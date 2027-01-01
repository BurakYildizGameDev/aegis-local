# 0099 — Keşif donanım tuşlarını dener, ACRA'nın yakaladığı çökme günlükten okunur

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2027-01-01 |
| **Faz** | 36 |
| **İlgili** | ADR 0098 (dış ölçüm), ADR 0091 (uygulamanın yakaladığı çökme) |

## Bağlam

Dış ölçüm (ADR 0098) iki eksik gösterdi:

- Araç ses ve yön tuşlarına hiç basmıyordu. AnkiDroid #9164 ses tuşuyla, Monkey'in bulduğu bir menü çökmesi yön tuşuyla
  çıkıyor.
- MyExpenses'in bir çökmesi rapora girmedi. Kotlin eşyordamındaki istisna doğrudan uygulamanın çökme kitaplığına (ACRA)
  gidiyor, sistem "FATAL EXCEPTION" yazmıyor. ADR 0091 çökme penceresini yalnız ilk görülüşünde inceliyor; aynı pencere
  daha önce başka bir çökmeyle açılmıştı.

## Karar

1. Her pencerede beş karardan sonra bir kez ses artırma, ardından ses azaltma tuşuna basılır.
2. Ekranı kaplamayan ve liste içeren pencere menü sayılır. Aynı menü ikinci kez görülünce aşağı, ardından sol tuşuna
   basılır; pencere başına en çok dört menü.
3. Tuş basışı ekranlar arasında gezinme yolu sayılmaz.
4. Yalnız Android'de çalışır (`hardware_keys` yeteneği). Windows'ta aynı tuş kullanıcının bilgisayarının sesini değiştirirdi.
5. ACRA'nın "caught" kaydı çökme olayıdır. Sistemin kendi kaydı da varsa o kullanılır, çökme iki kez sayılmaz.

## Ölçüm

ADR 0098'deki 10 uygulama, 30 dakikalık koşular. Tohum 4–6'da eski ve yeni sürüm yan yana koştu (53050454064, 53050457339).
Tohum 1–3'ün yeni kolu (53045774603) 3. karardan önceydi, eski kolu 53032406595.

| | Eski, tohum 1–3 | Yeni, tohum 1–3 | Eski, tohum 4–6 | Yeni, tohum 4–6 |
|---|---|---|---|---|
| #9164 | 0/3 | 3/3 | 0/3 | 2/3 |
| #9914 | 3/3 | 3/3 | 2/3 | 3/3 |
| #10687 | 0/3 | 3/3 | 2/3 | 2/3 |
| #2647 | 1/3 | 0/3 | 0/3 | 0/3 |
| #8973 | 0/3 | 0/3 | 1/3 | 0/3 |
| Benzersiz çökme | 51 | 51 | 45 | 46 |

- **Ses tuşu:** #9164 altı koşunun beşinde bulundu ve rapora girdi, eskiden altı koşuda hiç. Öteki hatalardaki fark
  tuşlara bağlanamaz; #10687 ilk turda menü satırına dokununca çıktı.
- **Yön tuşu:** Menü çökmesi iki turda da bulundu; eski sürüm hiç bulmamıştı.
- **Keşif:** Tohum 4–6'da koşu başına görülen ekran +2,2 (standart hata 6,8): kayıp görülmedi. İlk turda −9,4 (5,7) idi; orada
  sol tuşu 80 kez gezinme yolu diye yeniden basılmıştı, 3. karar bunu kesti.
- **ACRA:** Kayıtlı 20 günlükte yeni ayrıştırıcı yalnız kaçırılan çökmeyi ekledi, çift kayıt çıkmadı. Aynı
  çökme tohum 1'in yeni koşusunda rapora girdi.
- **Ekili hata:** Yalnız ses tuşuyla çıkan çökme (X18, AegisTarget) sürüm matrisinde 3/3; T01–T18 üç koşuda da 18/18, yanlış bulgu
  yok (koşu 53058174891).

## Sonuçlar

- Bu liste artık görülmüş sayılır: #9164'ün bulunması tuşların çalıştığını gösterir, aracın görülmemiş hatalarda Monkey'den
  iyi olduğunu göstermez.
- Ses en yüksek düzeydeyken koşu sesi bir adım kısabilir.
- Yalnız ACRA tanınır. Çökmeyi kendisi yakalayan öteki kitaplıklarda ADR 0091'in ekran kuralı geçerlidir.
