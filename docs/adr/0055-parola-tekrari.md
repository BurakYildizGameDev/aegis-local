# 0055 — "Parola tekrarı" alanı eşinin değerini alır

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-24 |
| **Faz** | 21m |
| **İlgili** | TDD-1 §8.1–8.3 (alan tipi, vaka yapısı), ADR 0010 (canary) |

## Bağlam

Fuzzer her alana ayrı bir değer yazar. Kayıt ve kasa oluşturma formlarında ikinci parola alanı birincinin aynısını
ister; iki ayrı canary hiçbir zaman uymaz. KeePassDX turunda (51515919562) araç formu doldurup "OK"e bastı, uygulama
"The passwords do not match." dedi. Fuzz fazı boyunca kasa oluşturulamadı, arkasındaki ekranlar görülmedi.

## Karar

1. **Tanıma.** Tipi parola ya da e-posta olan alan, ipucu, kimlik, açıklama ya da yanındaki etiket "confirm",
   "repeat", "again", "tekrar", "doğrula" gibi bir sözcük taşıyorsa tekrar alanıdır. Eşi, aynı tipteki en yakın önceki
   asıl alandır ("eski, yeni, tekrar" formunda yeni parola). Önünde asıl alan yoksa sıradan alandır.
2. **Değer.** Tekrar alanına eşinin değeri yazılır; eşi o vakada sınanıyorsa sınanan payload, değilse geçerli değer.
   Canary ve `payload_id` aynıdır, aksiyon `repeats` parametresi taşır ve payload sayısına ikinci kez girmez.
3. **Uymayan tekrar** form başına bir kez, son vaka olarak denenir. Uygulama her uymayan değere aynı yanıtı verir;
   önceden formdaki bütün vakalar bu yanıta gidiyordu.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Yan yana iki parola alanını hep eş saymak | "Eski parola, yeni parola" formunu bozar |
| Bütün parola alanlarına koşu boyunca tek değer | Bir sızıntının hangi alandan geldiği anlaşılmaz |

## Sonuçlar

- Tekrar alanı olan formların vaka planı değişir: aynı tohum bu formlarda önceki sürümden farklı sıra üretir. Kayıtlı
  koşuların replay'i etkilenmez.
- Adı, ipucu ve etiketi olmayan tekrar alanı tanınmaz.
