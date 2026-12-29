# 0083 — Keşif önce hiç görülmemiş öğeyi dener

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-29 |
| **Faz** | 28b |

## Bağlam

Keşif, ekrandaki denenmemiş öğelerden birini rastgele seçiyordu. Ekranın her hali ayrı ekran sayıldığı için aynı
menü ve araç çubuğu düğmeleri her halde yeniden "denenmemiş" oluyordu.

398 gerçek uygulama kaydında keşif dokunuşları:

| Dokunuş | Sayı | Yeni ekran getiren |
|---|---|---|
| Öğeye ilk kez | 9823 | %28 |
| Aynı öğe, ekranın başka hali | 9513 | %16 |
| Aynı listenin 2. ve 3. satırı | 3267 | %16 |
| Aynı listenin 4. ve sonraki satırı | 2495 | %13 |

388 uygulamanın 242'sinde keşif bittiğinde en az 30 öğe hiç denenmemişti: süre yetmiyor, sıra önemli.

## Karar

Denenmemiş adaylar arasında, bu pencerede daha önce hiç dokunulmamış öğe önce gelir. Aynı ekranda aynı türden üç
satır denendiyse kalan satırlar da tanıdık sayılır. Tanıdık öğeler atlanmaz, yenisi kalmayınca denenir.

Ekranı döndürmek de pencere başına bir kez yeni sayılır, sonrakiler sona kalır.

## Sonuçlar

- Yalnız ekran içindeki sıra değişir; hangi ekrana gidileceği ve form alanlarının sırası aynıdır.
- Metni sürekli değişen öğe (sayaç gibi) her seferinde yeni sayılır; eskiden de öyleydi.

## Ölçüm

40 gerçek uygulama, iki tohum, onar dakikalık koşular (toplam 80 koşu):

| | Eski | Yalnız yeni öğe önce | Döndürme de bir kez |
|---|---|---|---|
| Dokunulan farklı öğe | 5437 | 6094 | 6190 |
| Görülen ekran | 3449 | 3646 | 3846 |
| Döndürmeyle açılmayan ekran | 3129 | 3186 | 3599 |
| Bulgu türü (uygulama başına, toplam) | 44 | 40 | 50 |
| Farklı çökme | 21 | 20 | 21 |

- Farklı öğe artışı gürültünün üstünde (uygulama başına +9,4; standart hata 2,9).
- Ekran artışı kesin değil: döndürmeyle açılmayan ekran uygulama başına +5,9, standart hata 3,3, ortanca +0,75.
  Artışın büyük bölümü birkaç uygulamadan geliyor (en çok `everest`).
- Yeni öğeyi öne almak tek başına yetmedi: açılan her yeni ekranda bir döndürme daha yapıldı (2605 → 3044).
