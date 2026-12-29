# 0084 — Sızıntı kanıtı başka aksiyondan önce toplanır

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-29 |
| **Faz** | 28c |
| **İlgili** | ADR 0039 (doğrulama turu), ADR 0061 (bellek dökümü) |

## Bağlam

T05 (Activity sızıntısı) 5 dakikalık kabul koşularında ara sıra kaçıyordu: son on tam turda 60 koşunun 7'sinde.
Yedi kaydın dökümü:

| Neden | Koşu |
|---|---|
| Tutulan ekran sayısı 2'ye çıktı, sonraki ölçümden önce başka bir hata süreci öldürdü | 4 |
| Sayı 2'ye çıktı ve süreç öldü; sonraki süreçte sayı yalnız 1'de kaldı | 1 |
| Şüpheli ekran yeniden açıldı, kanıt ölçümünden önce süreç öldü | 1 |
| Sızıntılı ekran hiç açılmadı | 1 |

`PERF-MEM-002` en az üç ölçüm ister ve bellek dökümü ikinci ölçümde alınır. Ölçümler arasında araç uygulamaya
dokunmayı sürdürdüğü için kanıt süreçle birlikte kayboluyordu.

## Karar

1. Keşifte tutulan ekran sayısı eşiğe (2) çıkarsa ya da şüpheli ekranın yeniden açılması biterse, ölçümler başka
   aksiyon yapılmadan alınır.
2. Sayı hâlâ yüksekse son ölçümden önce 13 sn beklenir. Böylece birkaç saniyelik zamanlayıcının tuttuğu ekran elenir ve
   bellek dökümünün ikinci bakışı (12 sn) aynı süreçte yapılabilir.
3. Eşiğe kendiliğinden çıkan sayı için koşu başına en çok iki tur yapılır; ilk turda sayı düşmediyse yenisi yapılmaz.

## Sonuçlar

- Sızıntı belirtisi olan koşuda keşiften 13 sn ile en çok bir dakika kadar süre gider; belirti yoksa davranış aynıdır.
- Sızıntılı ekran hiç açılmazsa hata yine kaçar.
