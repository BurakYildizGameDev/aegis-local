# 0026 — Bileşen fuzz fazı: tipli extra'lar, yeni örnek bayrağı, bütçe ve çökme bağlama

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-12 |
| **Faz** | A-Faz 12 (A12.1: altyapı + Activity; A12.2 deep link ve A12.3 service/receiver/provider bunun üstüne kurulur) |
| **İlgili** | TDD-1 §6.1; TDD-2 §9; ADR 0003, ADR 0006, ADR 0015, ADR 0024, ADR 0025 |

## Bağlam

A12 tek PR yerine üç PR'a bölündü. İlki `COMPONENTS` fazını ve dışa açık Activity fuzz'ını getiriyor.
Emülatörde (API 34) yapılan ölçümler TDD-2 §9.1'deki taslağı üç yerde değiştirdi:

1. `am start -n` ile başlatılan Activity zaten en üstteyse Android yeni örnek açmıyor; intent çalışan örneğe
   iletiliyor ("delivered to currently running top-most instance"). `onCreate` hiç çalışmıyor: deneme
   yapılmış görünüyor ama hiçbir şey sınanmamış oluyor.
2. `am start -W` art arda çökmelerden sonra 10 sn bekleyebiliyor (`Status: timeout`). 5 dakikalık koşuda
   fazın bütçesi 30 sn; tek bekleme üçte birini yiyor.
3. `--ei n 99999999999` uygulamaya ulaşmadan `am`'ı `NumberFormatException` ile düşürüyor. `am` bazı
   hatalarda da 0 dönüyor ("Error type 3").

## Karar

- **`IntentExtra` (core/intents.py):** motor üretir, sürücü komuta çevirir. Tip ve aralık model düzeyinde
  denetlenir; NUL ve eşsiz surrogate reddedilir. Uzun değerler `value` × `repeat` olarak saklanır: olay
  günlüğü kısa kalır, replay değeri kayıttan birebir kurar (ayrı geri üretim gerekmez).
- **Yeni örnek:** Activity'ler `-f 0x18000000` (`NEW_TASK | MULTIPLE_TASK`) ile başlatılır. `singleTask`/
  `singleTop` bileşende yine de var olan örneğe iletilirse `achieved.delivered_to_existing` yazılır ve
  özette sayılır.
- **`-W` yok:** beklemeyi motor yapar (`components.settle_ms`, varsayılan 1500 ms). Sonuç `am` çıktısından
  okunur: `COMPONENT_DENIED`, `COMPONENT_NOT_FOUND`, `COMPONENT_BAD_INTENT`. `am`'ın geri yazdığı
  "Starting: Intent …" satırı sınıflandırmaya girmez (payload yanıltmasın).
- **Plan sırası:** önce her bileşenin boş başlatması, sonra filtreye uyan başlatmalar, en son extra
  mutasyonları (bileşenler arasında dönüşümlü, tohumla karışık). Bütçe küçük olduğu için en verimli vakalar
  önde. Mutasyon bütün anahtarlara birlikte uygulanır; yanlış tip denemesi böyle kendiliğinden oluşur.
  Anahtarlar koddan biliniyorsa (`static.depth: full`) ayrıca "diğerleri geçerli, biri bozuk" vakaları
  gelir. Launcher bileşeninin boş başlatması (normal açılış) ve izin korumalı bileşenler atlanır;
  kütüphane bileşenleri sona kalır.
- **Bütçe:** faz, toplam sürenin en çok `budget_ratio` kadarıdır ve sondaki yeniden başlatma da buna
  dahildir. Vaka ancak o ana kadarki en pahalı vaka + yeniden başlatma süresi sığıyorsa başlar. Faz planı
  (`run_started.phase_plan`) değişmez; bileşen fazı bitince kalan fazlar kalan süreye oranları korunarak
  dağıtılır (`technical/phase_plan_rebased`), böylece kullanılmayan süre keşfe, fuzz'a ve strese kalır.
- **Çökme bağlama olay zamanıyla:** çökme bloğu ~1 sn gecikmeyle, bazen sonraki vaka başladıktan sonra
  gelir. Orkestratör olay zamanından önceki son aksiyona bakar; bileşen başlatmasıysa olaya
  `context: "component"` ve `component` (ad, vaka, girdi, aksiyon kimliği) yazar. Araya başlatma/sıfırlama
  girdiyse bağlanmaz. Çökme oracle'ı bu bağlamda `CMP-CRASH-001` üretir. Aynı kural replay'de de çalıştığı
  için parmak izi değişmez.
- **Repro tek aksiyondur:** bileşen başlatma önceki ekrana bağlı değildir. Replay bu adımda ekran
  karşılaştırması ve kurtarma yapmaz.
- **Keşfi etkilemez:** bileşen vakaları ekran grafiğine kenar eklemez (keşif yolu `START_COMPONENT` içermez),
  fazda bellek örneği alınmaz (üst üste açılan örnekler PERF-MEM-002'ye sızıntı gibi görünür), faz sonunda
  uygulama `RESTART` ile temiz başlar. Açılan ekranlar kapsama sayılır.
- **Tekrarlayan çökme:** bir bileşen aynı çökmeyi `max_same_crash` (3) kez verince kalan vakaları atlanır.
- **Kompozisyon:** motor platform yapılandırmasını okumaz; CLI `ComponentSetup` (yapılandırma + sözlük)
  verir. Sözlük `payloads/intent_extras.yaml`.
- **Yapılandırma:** `platform.android.components.extras_file`, `settle_ms`, `max_same_crash`.

## Sonuçlar

- `run_finished.components` ve konsolda özet satırı. `report.components` A12.3'te gelecek; o zamana kadar
  rapor sınırlaması yalnızca Activity'lerin denendiğini ve bütçeye sığmayan vaka sayısını söyler.
- STATIC fazı kapalıysa (`--no-static`) ipucu olmadığından bileşen fazı da çalışmaz (sınırlama yazılır).
- `MULTIPLE_TASK` gerçek bir saldırgan uygulamanın da verebileceği bir bayraktır; bulguyu yapaylaştırmaz.
- Bileşen çökmesinden sonra sistem uygulamayı kendiliğinden yeniden başlatır; bu geri yüklemede oluşan bir
  çökme de bileşene bağlanır (tetikleyen odur).
- Şema: yalnızca `config.schema.json` değişti (üç yeni alan, hepsi varsayılanlı).

## Ek (24 Aralık 2026): boş ekran beklemesi bütçeye dahildir

Motor, açılan uygulama öğelerini çizmeden eylem yapmaz ve boş ekranı en çok 3 sn bekler. Bu bekleme bileşen
fazının maliyet tahmininde yoktu. Öğe çizmeyen `PreviewActivity` fazın sonuna denk gelince vaka yaklaşık 5 sn
sürdü ve 30 sn'lik faz iki cihaz koşusunda da 30,9 sn'de bitti. Artık bekleme, sondaki yeniden başlatmaya ayrılan
süreye girmeden kesilir. Erken kesilen bekleme pencereyi "boş" diye işaretlemez.
