# 0100 — Başka projeler aracı hazır GitHub eylemiyle çalıştırır

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2027-01-01 |
| **Faz** | 37 |
| **İlgili** | ADR 0078 (emülatörün çizim yolu), ADR 0099 |

## Bağlam

Aracı kendi projesinde denemek isteyen birinin Python ortamını, emülatörü ve rapor eklerini kendisinin kurması gerekiyordu.
Bu adımların hepsi bu deponun kendi iş akışlarında zaten var.

## Karar

1. Deponun kökündeki `action.yml` emülatörü açar, uygulamayı gezer, raporu işin ekine koyar ve kısa özeti işin sayfasına yazar.
2. İşin sonucu aracın çıkış kodudur. APK bulunamazsa emülatör açılmadan 3, emülatör açılamazsa 4 döner.
3. Girdiler komutların içine gömülmez, ortam değişkeniyle geçer: değer komut olarak çalıştırılamaz.
4. Bulgu başlığı uygulamadan gelen metin taşıyabilir. Özette tablo, bağlantı, HTML ve kullanıcı bildirimi oluşturamaz.
5. Eylem PR'a yorum yazmaz: bunun için depoda yazma izni gerekirdi. Özet sayfası izin istemez.
6. Yalnız Linux makinede çalışır; öteki makinelerde Android emülatörü güvenilir açılmıyor.

## Deneme

Koşu 53066583451: gerçek uygulamada (Amaze 3.7.0, 180 saniye) eşik üstü bulgu işi 1 koduyla düşürdü, dört rapor dosyası da yazıldı.
Olmayan APK'da iş emülatör açılmadan 3 koduyla düştü.

## Ölçülen ve eklenmeyen

Sürümler arası "açılış yavaşladı" uyarısı düşünüldü. On uygulamanın 120 koşusunda aynı sürümün açılış süresi iki kata kadar
oynadı; %40 eşiği karşılaştırmaların %17'sinde yanlış uyarı verirdi.

## Sonuçlar

- Rapor ekran görüntüsü taşır; açık depoda iş ekini herkes indirebilir. Kılavuz bunu yazar, `rapor-yukle` kapatılabilir.
- `@main` her birleştirmeyle değişir. Sabit sürüm isteyen, sonraki sürümün etiketini ya da bir commit'i yazar; eylem v1.5.1 ve
  öncesinde yoktur.
- Uygulamanın giriş ekranı varsa `ayar` dosyasında giriş akışı verilmelidir; verilmezse arkası gezilmez.
