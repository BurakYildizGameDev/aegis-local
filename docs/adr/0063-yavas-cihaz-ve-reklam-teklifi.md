# 0063 — Yavaş cihazda donma, az eylemli koşu ve internetsiz uygulamada reklam teklifi

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-26 |
| **Faz** | 23a |
| **İlgili** | ADR 0006 (oracle arayüzü), ADR 0057, ADR 0058 |

## Bağlam

Araç, yayımlanmamış bir Android uygulamasında denendi (uçak modu, iki çekirdekli makine, üç koşu).
Raporlar elle okununca üç eksik görüldü:

- İki koşuda uygulamaya "kesin" güvenle donma yazıldı. Birinde "Process system isn't responding" diyaloğu çıktı,
  ötekinde sistem servisleri kayboldu: donan Android'in kendisiydi.
- 10 dakikada 11, 13 ve 65 eylem yapılabildi. Rapor bunu söylemiyordu; temiz sonuç güven veriyordu.
- İnternet izni olmayan uygulama ödüllü reklam sunuyordu. Araç metni okudu, bulgu vermedi.

## Karar

1. Uygulamanın bütün donmaları cihazın kendi donmasına en çok 300 sn uzaksa `STAB-ANR-001` kalır, güveni `possible` olur ve
   açıklamaya nedeni eklenir. Tek bir donma bile bu aralığın dışındaysa güven değişmez. Karar rapor kurulurken verilir,
   çünkü cihazın donması çoğu kez sonra görülür.
2. En az 2 dakikalık koşuda dakikada 10'dan az eylem yapıldıysa rapora sınırlama yazılır.
3. `UX-ADS-001` (LOW, LIKELY): uygulamanın internet izni yokken ekranda kısa bir reklam teklifi ("Rewarded Video",
   "Watch an ad", "Reklam izle") görülürse koşu başına bir kez bildirilir. "Reklamsız" gibi metinler sayılmaz.
4. (23b) Aynı kural, internet izni olmayan uygulamanın kendi metninde reklam gösterdiğini söylemesini de bildirir ("Google
   AdMob may process your advertising ID"). Olumsuz cümleler ve lisans listesindeki tek başına adlar sayılmaz. Gizlilik
   metni uzun olduğundan motor yalnızca reklam cümlesini `screen_observed.ad_claim` alanına yazar.

## Sonuçlar

- 300 sn ve dakikada 10 eylem bu koşulardan seçildi; başka cihazlarda yeniden bakılmalı.
- Eldeki 2281 koşu kaydında denendi. Reklam kuralı internet izni olmayan 121 uygulamanın 312 koşusunda yanlış uyarı
  vermedi. Az eylem notu 1183 Android koşusunun 4'ünde, 24 iOS koşusunun 3'ünde, 464 Windows koşusunun hiçbirinde çıktı.
  Güveni düşen donma yalnızca bu denemenin iki koşusundaydı.
- Sistemi donduran gerçekten uygulamanın kendisiyse bulgu yine raporda durur, yalnızca güveni düşer.
- Reklam metni İngilizce ve Türkçe aranır; `AdMob` adı her dilde yakalanır.
- (23b) Kural ilk hâlinde gerçek koşuda hiç çalışmıyordu: internet iznini `phase_changed` olayından okur, motor bu türü
  oracle'lara vermiyordu. Yukarıdaki ölçüm kayıtlar kurala doğrudan verilerek yapıldığı için bunu göstermedi. Motor artık
  olayı iletir; `test_oracle_dispatch.py` her oracle'ın beklediği olay türünün iletildiğini denetler.
