# 0059 — Oyunlarda sürükleme ve basılı tutma

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-24 |
| **Faz** | 22c |
| **İlgili** | ADR 0056 (görüntüyle gezinme) |

## Bağlam

Araç ağaçsız ekranda yalnız dokunuyordu. Sürüklemeyle oynanan oyunlarda (ör. 2048) oyunun kendisi hiç sınanmıyordu.

## Karar

1. Android ve iOS'ta, test edilen uygulamanın ağaçsız ekranında dört yöne sürükleme aday olur. Görünen yerler ve
   geri dönüş denendikten sonra gelir. İlk hâlinde önceliği düğmelerle aynıydı; oyun turlarında (51649635670,
   51653850213) görülen ekran sayısı artmadı.
2. Bulunan bir yere basılı tutma, bilinen yerler denendikten sonra gelir. Tehlikeli sayılan düğmeye basılı tutulmaz.
3. Windows'ta yapılmaz: fareyle sürüklemek pencereyi ya da içindeki öğeleri taşıyabilir.
4. Ağacı olan ekranlarda davranış değişmez.

## Sonuçlar

- Sürükleme ekranın ortasından geçer; belirli bir parçayı belirli bir yere taşımak denenmez.
- Çoklu dokunma (yakınlaştırma) bu kararın dışındadır.
