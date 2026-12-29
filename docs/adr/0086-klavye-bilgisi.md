# 0086 — Form alanının türü klavyeden öğrenilir

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-30 |
| **Faz** | 28e |
| **İlgili** | ADR 0055 (parola tekrarı), ADR 0071 (gönder düğmesi) |

## Bağlam

433 gerçek uygulama kaydında form vakaları:

- 8633 vakanın 3819'unda metin yazıldı ama form gönderilmedi.
- 202 uygulamada en az iki kez gönderilen 314 form uygulamanın başka penceresine hiç geçmedi. Bunların 219'unda bütün
  alanlar "serbest metin" sanılmıştı; aralarında saat, dakika, enlem, seviye ve renk kodu alanları var.

Öğe ağacı alanın giriş türünü vermez, tür yalnız addan ve etiketten tahmin ediliyordu. Bu yüzden "geçerli değer" de çoğu
sayı alanına harf olarak gidiyordu. Formu bütünüyle geçerli değerlerle göndermek daha önce denenmiş ve ekran sayısını
artırmamıştı (18 uygulama, 751 → 750); değerler gerçekte geçerli değildi.

Uygulama, alan odaklanınca türünü ve gönderme tuşunu klavyeye bildirir (`EditorInfo`).

## Karar

1. Alana ilk yazışta sürücü alana dokunur ve bildirilen türü `dumpsys input_method` çıktısından okur. Alan başına bir kez,
   pencere başına en çok 12 alan. Parola alanı sorulmaz.
2. Bildirilen tür (sayı, telefon, e-posta, adres) tahminin yerine geçer: sıradaki payload'lar ve geçerli değerler ona göre
   seçilir. Düz metin bildirimi tahmini değiştirmez.
3. Adı gönderime benzeyen düğme yoksa, konumdan düğme tahmin etmeden önce klavyenin gönderme tuşuna (Ara, Git, Gönder,
   Bitti) basılır. Art arda üç kez etkisiz kalırsa o pencerede bırakılır. Çok satırlı alanda Enter yeni satırdır, basılmaz.
4. Keşifte form başına en çok iki kez bütün alanlar geçerli değerle doldurulup gönderilir (`fuzz.valid_cases_per_form`).
5. Sayı için geçerli değer 42 yerine 12'dir: saat, dakika, ay ve yaş alanlarında da geçerlidir.

## Sonuçlar

- Alan başına bir kez yaklaşık bir saniye ek süre gider.
- Yalnız Android. Windows ve iOS sürücüleri isteği yok sayar, davranışları değişmez.
