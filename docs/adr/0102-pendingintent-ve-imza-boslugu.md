# 0102 — Değiştirilebilir PendingIntent ve DEX imzasındaki boşluk

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2027-01-01 |
| **Faz** | 39 |
| **İlgili** | ADR 0038 (gerçek uygulama turu), ADR 0101 (MASWE numaraları) |

## Bağlam

`PendingIntent`, başka bir uygulamaya "bu işi benim adıma yap" izni verir. İçindeki Intent'in hedefi yazılmamışsa ve
`FLAG_IMMUTABLE` yoksa, alan uygulama eksik alanları doldurup işlemi başka bir hedefe yöneltebilir (MASWE-0032).

Kural gerçek DEX'lerde denenirken ikinci bir sorun çıktı. androguard imzadaki argümanların arasına boşluk koyar
(`(Ljava/lang/String; I)`), iki eski kural ise boşluksuz arıyordu. 19 açık kaynak APK'da `getSharedPreferences` ve benzeri
çağrıların tamamı boşlukluydu. `STATIC-AND-CODE-009` ile `STATIC-AND-CODE-002`'nin "her zaman `true`" denetimi bu yüzden gerçek
uygulamalarda hiç çalışmamıştı; testler boşluksuz örnek kullandığı için geçiyordu.

## Karar

- `STATIC-AND-CODE-013` (MEDIUM, LIKELY, CWE-927, MASWE-0032) iki koşul birlikte sağlanınca bildirilir:
  1. Bayraklar sabittir ve `FLAG_IMMUTABLE` içermez. `FLAG_NO_CREATE` yeni nesne üretmediği için sayılmaz.
  2. Intent aynı metotta hedefsiz kurulmuştur: sınıf, bileşen ya da paket verilmemiştir.
- Hedefi belli Intent bildirilmez. Android bazı işler için (bildirimden yanıt yazma gibi) değiştirilebilir olmasını ister.
- Karar verilemeyen durumda susulur: Intent parametreyle geldiyse, uygulamanın kendi metoduna verildiyse ya da metot
  Android sürümüne göre iki bayraktan birini seçiyorsa.
- Birden çok argüman arayan desenler boşluklu imzayı da kabul eder. Bulgunun konum metni ve parmak izi değişmez.
- `org.apache.http.` varsayılan `static.ignore_packages` listesine girdi. Her adı kabul eden `NoopHostnameVerifier` sınıfı bu
  kütüphanede hep bulunur; bulgu, uygulamanın onu kullanmasıdır ve artık `STATIC-AND-CODE-002` ile bildirilir.

## Ölçüm

19 açık kaynak APK'nın beşinde bulgu çıktı: Amaze'in dört sürümünde beşer servis (`new Intent(eylem)` ile iptal düğmesi) ve
SDL'in USB izni kodu.

## Sınırlar

- Bayrağı ya da Intent'i başka metotta hazırlayan uygulamalar kaçar.
- Dallanma metin sırasıyla okunur, akış çözümlenmez; güven bu yüzden LIKELY.
- PendingIntent'in gerçekten başka uygulamaya ulaştığı denetlenmez.
