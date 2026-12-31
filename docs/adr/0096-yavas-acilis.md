# 0096 — Yavaş soğuk açılış bildirilir

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-31 |
| **Faz** | 32 |
| **İlgili** | ADR 0039 (koşu sonunda karar veren kurallar) |

## Bağlam

Araç uygulamayı `am start -W` ile başlatıyor ve açılış süresini zaten okuyordu, ama kullanmıyordu. Google soğuk açılışta
5 saniye ve üstünü aşırı yavaş sayar. Tek ölçüm yanıltıcıdır: kurulumdan sonraki ilk açılış ve meşgul bir makine süreyi uzatır.

## Karar

- `PERF-START-001` (LOW, POSSIBLE) koşu sonunda, soğuk açılışların ortancası 5 saniye ya da üstündeyse bir kez bildirilir. Yalnız iki ölçüm
  varsa ikisi de 5 saniyeye ulaşmalıdır.
- Yalnız Android'in `LaunchState: COLD` dediği açılışlar sayılır; bu satırı yazmayan sürümlerde kural çalışmaz.
- Koşuda kendiliğinden olan açılışlar ölçülür, ölçüm için ek açılış yapılmaz. Tek soğuk açılışla karar verilmez.

## Sınırlar

- Emülatör telefondan yavaştır; bulgu bu yüzden "olası" sayılır ve açıklaması bunu yazar.
- Süre ilk karenin çizilmesine kadardır; içeriğin sonradan yüklenmesi ölçülmez.

## Ölçüm

24 gerçek uygulama (koşu 52881303237): on dakikalık koşuların 19'unda yalnız iki soğuk açılış oldu; en az üç ölçüm isteyen
ilk kural oralarda hiç karar veremiyordu, bu yüzden iki ölçüm de kabul edildi. Ortancalar 0,6 ile 2,0 saniye arasında, en
yavaş tek açılış 2,3 saniye: yanlış bulgu yok. Yavaş açılan gerçek bir uygulamaya rastlanmadı.

Bilerek yavaşlatılan oyun (`oyun`, `yavas` sürümü; koşu 53021560323): iki soğuk açılış 7,8 ve 8,0 saniye, bildirildi. Aynı oyunun sağlam
sürümü 0,8 ve 0,9 saniye, bildirilmedi.
İki tohumla daha yinelendi: 7,6 ve 7,8 saniyeye karşı 0,5 ve 0,7 (koşu 53027949187); 7,6 ve 7,9 saniyeye karşı 0,7 ve 1,0
(koşu 53027958890). Üç koşuda da yalnız yavaş sürüm bildirildi.
