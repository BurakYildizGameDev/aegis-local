# 0037 — Süre ve bellek ölçümü, üretilen ayar referansı

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-14 |
| **Faz** | A-Faz 16 (A16.4) |
| **İlgili** | TDD-1 §18.1, TDD-2 §17; ADR 0003, ADR 0004, ADR 0022 |

## Karar

### Ölçüm (`cli/metrics.py`, `run.json`)
- Sürücünün yavaş çağrıları (`get_screen`, `perform`, ekran görüntüsü, telemetri, kurulum) **dışarıdan** sarılarak
  ölçülür; motor ve sürücü değişmez. Emülatör açılışı, statik analiz, rapor ve toplam ek yük de ölçülür.
- Sonuç olay günlüğüne değil `run.json`'a yazılır: `timings` (sayı, medyan, p95, en yüksek), `explore_actions_per_s`,
  `over_budget`, `memory`. Günlük aynı tohumla bayt bayt aynı kalmalıdır (ADR 0004).
- TDD-2 §17 bütçesini aşan işlemler koşu sonunda yazılır; **çıkış kodunu etkilemez**: bütçe donanıma bağlıdır.
- Gerileme: `aegis diff`, medyanı en az 1,5 kat ve 0,1 sn yavaşlayan işlemleri listeler.
- Bellek, aracın ve proxy sürecinin RSS'idir; her telemetri örneğinde okunur. Sızıntı göstergesi koşunun **son
  yarısındaki** artıştır, çünkü ilk yarıda önbellekler dolar.
- Yeni bağımlılık: `psutil`. Standart kitaplıkta başka bir sürecin belleğini üç işletim sisteminde okuyan bir yol yok.

### Uzun koşu
- `network.raw_log_max_mb` eklendi (varsayılan 200, önceki sabit değer).
- `device.yml`'de elle başlatılan 2 saatlik iş (`only: uzun`) ve kabul betiği `scripts/ci/long_run.py`. Sınırlar, kota
  ve bölme gerçekten devreye girsin diye küçüktür.
- İlk 2 saatlik koşu (49370073194) bellekte geçti, iki denetimde kaldı:
  - Ham kayıt parçası 5 MB yerine 11,9 MB oldu. **Ürün hatası:** sınıra, gelen akış hesaba katılmadan bakılıyordu.
    Artık akış sığmıyorsa önce yeni parçaya geçilir; parça ancak tek bir akış sınırdan büyükse sınırı aşar.
  - Kota hiç dolmadı. **Test kusuru:** halka tampon (10 görüntü) kanıtı zaten 7,3 MB'ta tuttu. İşte halka 200 yapıldı.
  - Ham kayıt sınırı işte 15 MB'a çıktı (ağ kaosu tek yanıtta ~12 MB üretiyor), ölçüt ise sıkılaştı: "sınır + 5 MB"
    yerine "en çok sınır".
- İkinci 2 saatlik koşu (49406795872) bütün denetimlerde geçti: 5377 aksiyon; en yüksek bellek 280,9 MB (araç 124,0,
  proxy 157,9); son yarıda büyüme saatte 26,1 MB (sınır 30); kanıt 9,8 MB (kota 10, devreye girdi); ham kayıt 3
  parçaya bölündü, en büyüğü 9,8 MB; proxy günlüğü 20 MB'ın altında. Son yarıdaki büyüme ilk koşudakinin (saatte
  6,5 MB) dört katı ve sınıra yakın; kaynağı ayrıca incelenmedi.

### Ayar referansı
- `docs/kullanim/ayarlar.md`, `RunConfig`'ten ve alanların yanındaki yorumlardan üretilir. Açıklaması olmayan ayar ya
  da eski belge CI'ı düşürür.
- Üretirken hiçbir kodun okumadığı üç ayar bulundu ve **kaldırıldı**: `run.adaptive_settle`,
  `platform.android.snapshot_name`, `platform.android.telemetry.meminfo_every_n_actions`. Bunları yazan bir dosya artık
  yapılandırma hatası verir. `llm` bölümü ileriki sürümler için ayrılmıştır; `aegis doctor` bunu söyler.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Süreleri olaylara yazmak | Aynı tohumlu iki koşunun günlüğü farklı olur |
| Bütçe aşımında çıkış kodu 1 | Yavaş bir CI makinesi "bulgu var" gibi görünür |
| Açıklamaları `Field(description=…)`'a taşımak | Her ayarın tanımı uzar; yorumların çoğu zaten vardı |

## Ek (2026-12-24): kaydırma süresi

Kaydırma 0,3 sn istenerek 60 adımla yapılıyordu. uiautomator2 bir adımı 5 ms sayar, ama her adım ekranın çizilmesini
bekler: GitHub'daki emülatörde ~35 ms. 281 kaydırmanın ortalaması 2,3 sn çıktı (koşu süresinin %5'i) ve hareket hızlı
kaydırma değil yavaş sürükleme oldu. Adım sayısı artık bir önceki kaydırmada ölçülen adım süresinden hesaplanır (10–60).
