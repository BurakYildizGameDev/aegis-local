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
