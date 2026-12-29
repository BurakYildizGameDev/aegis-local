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

## Sonuçlar

- Yalnız ekran içindeki sıra değişir; hangi ekrana gidileceği ve form alanlarının sırası aynıdır.
- Metni sürekli değişen öğe (sayaç gibi) her seferinde yeni sayılır; eskiden de öyleydi.
