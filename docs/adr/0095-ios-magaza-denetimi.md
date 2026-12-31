# 0095 — iOS paketinde mağaza koşulları denetlenir

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-31 |
| **Faz** | 31 |
| **İlgili** | ADR 0051 (iOS statik analizi) |

## Bağlam

Apple, belirli sistem işlevlerini kullanan uygulama ve kütüphanelerin nedenini `PrivacyInfo.xcprivacy` içinde yazmasını ister;
eksikse yüklemede ITMS-91053 uyarısı gelir. Eski SDK ile derlenmiş paket de kabul edilmez. İkisi de Mac olmadan, paketin
içinden okunabilir.

## Karar

- `STATIC-IOS-015` (LOW, LIKELY): ikili, nedeni bildirilmesi gereken bir sembolü içe aktarıyor ama bildirimde o tür yok ya da
  neden listesi boş. Paket başına tek bulgu üretilir.
- Her `.framework` ve `.appex` kendi bildirimini taşır; uygulamanınki onlara sayılmaz. Statik kütüphanelerin
  `X.bundle/PrivacyInfo.xcprivacy` dosyaları uygulamaya sayılır, çünkü kodları ana ikilinin içindedir.
- `STATIC-IOS-016` (LOW, CONFIRMED): SDK sürümü `static.required_ios_sdk` (26) altında.
- `STATIC-IOS-017` (LOW, CONFIRMED): en düşük iOS sürümü `static.required_ios_min` (13) altında.
- Eşikler Apple'ın takvimiyle değiştiği için yapılandırmadan gelir. Simülatör derlemesinde üç kural da çalışmaz.

## Sınırlar

- `systemUptime` ve `activeInputModes` yalnız seçici adıdır, içe aktarmada görünmez; aranmaz.
- Yazılan nedenin gerçek kullanıma uyup uymadığı denetlenmez.
- Bildirim okunamıyorsa o paket için bulgu üretilmez, rapora sınırlama yazılır.
