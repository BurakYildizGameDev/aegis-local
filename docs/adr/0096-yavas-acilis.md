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

- `PERF-START-001` (LOW, POSSIBLE) koşu sonunda, en az üç soğuk açılışın ortancası 5 saniye ya da üstündeyse bir kez bildirilir.
- Yalnız Android'in `LaunchState: COLD` dediği açılışlar sayılır; bu satırı yazmayan sürümlerde kural çalışmaz.
- Koşuda kendiliğinden olan açılışlar ölçülür, ölçüm için ek açılış yapılmaz. Üçten az soğuk açılış varsa karar verilmez.

## Sınırlar

- Emülatör telefondan yavaştır; bulgu bu yüzden "olası" sayılır ve açıklaması bunu yazar.
- Süre ilk karenin çizilmesine kadardır; içeriğin sonradan yüklenmesi ölçülmez.
