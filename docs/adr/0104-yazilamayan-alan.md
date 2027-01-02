# 0104 — Elle yazmaya kapalı alana metin yazılmaz

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2027-01-02 |
| **Faz** | 44 |
| **İlgili** | ADR 0010 (fuzzer) |

## Bağlam

Tarih ve saat alanlarının çoğu bir `EditText`'tir ama uygulama onu `setFocusable(false)` ile elle yazmaya kapatır; dokununca
takvim açılır. Araç bütün `EditText`'leri yazılabilir sayıyor, metni erişilebilirlik üzerinden doğrudan koyuyordu. Kullanıcının
yapamayacağı bu işlem, kullanıcının görmeyeceği bir çökme üretti.

Gerçek bir uygulamada görüldü: tarih alanına metin yazıldı, kaydederken `date must not be null` çökmesi yüksek şiddetle
bildirildi. Emülatörde klavyeyle denenince alan değişmedi; `uiautomator` da alanı `focusable="false"` gösteriyor.

Önceki 372 uygulamalık turda, adı tarih ya da saat alanı olduğunu düşündüren yerlere 10 uygulamada 190 kez yazılmış. Bunların
kaçının yazmaya kapalı olduğu o kayıtlardan anlaşılamıyor.

## Karar

- Android'de `focusable="false"` olan metin alanı düzenlenebilir sayılmaz. Tıklanabiliyorsa düğme, değilse metin olarak okunur.
- Böyle alana yalnız dokunulur; açılan takvim ya da saat seçici olağan keşifle gezilir.
- Alanın metni öğenin kimliğine yazılmaz: tarih her gün değişir, replay öğeyi bulamazdı.
- Öznitelik hiç yoksa alan eskisi gibi yazılabilir sayılır.

## Sınırlar

- Odaklanabilen ama yazılanı yok sayan alanlar (ör. Compose `readOnly`) ayırt edilmez.
- Uygulamanın bu alana bozuk tarih koyan başka bir yolu varsa (ör. içe aktarma) araç onu artık bu yolla bulmaz.
