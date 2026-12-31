# 0092 — Süreç ölünce kaybolan form metni bildirilir

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-30 |
| **Faz** | 29b |
| **İlgili** | ADR 0021 (süreç ölümü senaryosu), ADR 0060 (kayıt dosyası) |

## Bağlam

`process_death` senaryosu forma bir işaret metni yazar, uygulamayı arka planda öldürür ve son görevlerden açar. Metnin
kaybolduğu yalnız sayılıyordu (`field_lost`), bulgu üretilmiyordu.

Sayı doğrudan kullanılamaz. 412 gerçek uygulama kaydındaki 817 dönüşün 403'ü aynı ekrana geldi; 202 "kayıp"ın çoğunda
uygulama başka bir ekranda açılmıştı. O durumda metin kaydedilmiş de olabilir.

## Karar

`STAB-STATE-001` (LOW, LIKELY) yalnız şu koşulların hepsi sağlanınca bildirilir:

1. Metin, uygulama arka plana alınmadan önce alanda görüldü.
2. Uygulama son görevlerden açıldı. Başlatıcıdan açılışta durumun geri gelmesi beklenmez.
3. Aynı form geldi, aynı alan ekranda ve metin yok. 1,5 saniye sonra yeniden bakılır.
4. Aynı form ve alanda iki deneme de böyle bitti. İlk kayıptan sonra ikinci deneme hemen yapılır.
5. Alan parola ya da arama alanı değil; bunların boş dönmesi olağandır. Ekranda yazısı "Ara" olan bir düğme
   varsa ekran arama penceresi sayılır: oradaki alan çoğu zaman adsızdır.
6. Alan açılır liste değil: `Spinner` düzenlenebilir görünür ama kullanıcı ona yazmaz.

Ekranda bu koşullara uyan alan varsa işaret metni ilk alana değil ona yazılır.

Senaryo, bu koşullara uyan alanı olan her ekranı hedef alır; ekranda "Kaydet" gibi bir düğme aranmaz. Önce yalnız
düğmeli ekranlara gidiliyordu: 24 uygulamanın 9'unda hiçbir hedefe gidilmedi (koşu 52849638463).

## Sonuçlar

- Metni yitiren her form için bir ek deneme yapılır (birkaç saniye).
- Başka ekranda açılan uygulamada kayıp bulunmaz: kaçan hata, yanlış uyarıya tercih edildi.
- Ekran döndürülünce kaybolan metin bu kararın dışında.
