# 0091 — Uygulamanın kendi yakaladığı çökme çökme sayılır

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-30 |
| **Faz** | 28n |
| **İlgili** | ADR 0070 (çökme ekranı ikinci bulgu değildir) |

## Bağlam

Bazı uygulamalar yakalanmayan istisnayı kendileri yakalar, süreci kapatır ve kendi çökme ekranını açar. Sistem o zaman
çökme kaydı yazmaz. Gerçek uygulama turunda bir okuyucu uygulaması bozuk içe aktarma dosyasıyla çöktü; raporda çökme
yoktu, yerine aynı ekran için iki düşük şiddetli `UX-ERRDLG-001` vardı.

## Karar

1. Koşuda ilk kez görülen pencere hata metni taşıyorsa ve
   - pencerenin adı "crash" içeriyorsa ya da
   - ekran çökmeden söz edip nitelikli bir istisna adı gösteriyorsa

   bulgu `STAB-CRASH-004`'tür: yüksek şiddet, "büyük olasılıkla" güveni, ekran başına bir tane.
2. Aynı istisnayla çökme koşuda sistemden zaten bildirildiyse bulgu üretilmez (ADR 0070'in genişlemesi: araya başka
   ekran girmiş olabilir).

## Sonuçlar

- Çökme sözü taşımayan ham istisna metni eskisi gibi `UX-ERRDLG-001` kalır.
- Çökme sözleri sınırlı sayıda dilde aranır; ötekilerde pencere adına bakılır.
- Sistemin çökme kaydı ekrandan sonra gelirse aynı çökme iki kuralla görünür. Kuralı beklettirmek ekran görüntüsünü
  kaçırırdı.

## Ölçüm

Kural 760 gerçek uygulama kaydında yeniden çalıştırıldı: iki bulgu, ikisi de gerçek çökme. Birinde sistemin kaydı ekrandan
dört saniye sonra gelmişti.
