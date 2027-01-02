# 0103 — Replay, hatanın bağlı olduğu kayıtlı veriyi de yeniden kurar

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2027-01-02 |
| **Faz** | 40 |
| **İlgili** | ADR 0024 (replay, minimizasyon, diff), ADR 0043 (Windows çökme ve donma) |

## Bağlam

Bir bulgunun zinciri, uygulamanın son başlatılmasından beri yapılan aksiyonlardır. `aegis replay` ise önce uygulama verisini
siler. Hata daha önceki bir başlatmada kaydedilen veriye bağlıysa zincir o adımları içermez ve hata hiç üretilmez.

v1.6.0'ın Windows kabulünde bu görüldü. Seçilen çökme "Deneysel önbellek" ayarı açıkken oluyordu. Araç ayarı açtı, ardından
uygulama dondu ve yeniden başlatıldı. Zincir bundan sonra başladığı için replay 0/3 üretti. Önceki kabullerde en kısa zincir,
ayarı kendi içinde değiştiren başka bir çökmeye aitti; eksik bu yüzden görünmemişti.

Aynı kayıtta iki eksik daha vardı:

- Aracın takıldığı ekrandan çıkmak için bastığı geri tuşu oynatılmıyordu. Replay o ekranda kaldı, sonraki adımlar yanlış yere gitti.
- Uygulama açılırken görülen çökmenin kendi zinciri boştur. Replay yalnızca verisi silinmiş uygulamayı açıyordu.

## Karar

- Bulgunun kendi zinciri önce denenir. Hiçbir denemede üretmezse, uygulama verisinin son silinmesinden bulguya kadar olan
  bütün adımlar aynı sayıda denenir. `aegis minimize` de aynı sırayı izler; `--max-attempts` iki aramanın toplamıdır.
- Kendi zinciri boş olan (açılışta görülen) bulguda doğrudan uzun zincir oynatılır, sonunda uygulama yeniden başlatılır.
- Uzun zincirde aracın uygulamayı yeniden başlattığı yerler korunur: sonraki adımlar açılış ekranından kaydedilmiştir.
  Küçültmede atılan adımın yeniden başlatması sonraki adıma geçer.
- Kurtarmanın hedef uygulama içindeki geri tuşu zincire girer, ama yalnız kayıttaki ekran hâlâ açıksa oynatılır.
- `--reset none` ile uzun zincir denenmez: veri silinmediği için eksik adım yoktur. `--full` değişmedi.

Rapordaki zinciri baştan uzun yazmak seçilmedi: bulguların çoğu kısa zincirle üretiliyor, uzun zincir okunmaz ve yavaştır.

## Ölçüm

v1.6.0 kabulünde kalan işin aynısı (aynı tohum, aynı çökme) bu değişiklikle koşuldu:

| | Önce | Sonra |
|---|---|---|
| Replay, hatalı uygulama | 0/3 | 3/3 (12 adım 0/3, 62 adım 3/3, 0 sapma) |
| Küçültme | üretilmedi | 62 → 22 adım (toplam 12 deneme) |
| Replay, düzeltilmiş uygulama | 0/3 | 0/3 (iki zincir de denendi) |

Uzun zincirin bir denemesi yaklaşık bir dakika sürdü.

## Sınırlar

- Uzun zincir dakikalar sürebilir; zamanlamaya bağlı bir hatada kısa zincirin başarısızlığı da onu başlatır.
- Veri silmenin dokunmadığı durum (sunucudaki veri, harici depolama) yeniden kurulmaz.
