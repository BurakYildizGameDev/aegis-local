# 0024 — Replay, minimizasyon ve diff

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-12 |
| **Faz** | A-Faz 10 |
| **İlgili** | TDD-1 §17 (replay, minimizasyon); TDD-2 §6 (tekrarlanabilirlik sınırı); ADR 0003, ADR 0016, ADR 0020 |

## Bağlam

A9'a kadar her bulgunun `repro.replay_command` alanı vardı ama komut yoktu. A10'da bir bulguyu kayıttan
yeniden üretmek, zincirini küçültmek ve iki koşuyu karşılaştırmak gerekiyor. Sözleşmeye dokunan sorular:

1. Replay ayrı bir motor mu olmalı, yoksa orkestratörün bir fazı mı? Oracle'lar, kurtarma, setup flow'lar,
   kanıt ve olay günlüğü replay'de de aynen gerekli.
2. Hangi aksiyonlar oynatılmalı? Setup flow sırları olaylarda maskeli; kurtarma aksiyonları o anki duruma
   bağlı. Olay günlüğü 1000 karakterden uzun payload'ları kısaltıyor.
3. Minimizasyon sonucu nereye yazılmalı? Rapor yalnızca olaylardan türüyor (ADR 0003), ama özgün koşu
   bitmiş: son olayı `run_finished`.
4. Zincirin sonu çoğunlukla bir ekranın içinde; o ekrana ulaşmak için gereken gezinme zincirin başında.
   Düz ddmin bunu pahalıya buluyor.

## Karar

- **Replay orkestratörde bir test fazı:** `RunState.REPLAY` (`TEST_PHASES`'e eklendi; kurtarmadan sonra
  replay'e dönülür). `Orchestrator(replay=ReplayPlan)` verilirse test fazları yerine `_replay_phase`
  çalışır. Başlangıç: seçilen seviyede sıfırlama (`--reset`, varsayılan `clear_data`; snapshot isteğe
  bağlı, ADR 0020) ve o seviyenin setup flow tetikleri.
- **Betik** (`engine/replay.py`, `load_script`): `origin ∈ {explorer, fuzzer, stress, static, llm}`.
  Setup flow aksiyonları alınmaz (flow'lar tetiklerle kendiliğinden çalışır; sırlar `--config`'ten),
  kurtarma aksiyonları alınmaz (replay'de gerekirse yeniden tetiklenir). `--until F-xxxx` bulgunun İLK
  görüldüğü andaki repro zincirini (son başlatmadan beri) alır; `--full` koşu başından bulgu anına kadar.
  Kısaltılmış payload `payload_id` + ana tohumdan yeniden üretilir ve uzunluğu kayıtla karşılaştırılır
  (kütüphane değiştiyse adım atlanır, `skipped`). Canary'ler aynı değerleriyle `CanaryRegistry.adopt`
  ile izlemeye alınır.
- **Adım:** kayıttaki `screen_hash_before` ile şimdiki ekran karşılaştırılır. Fark varsa
  `technical/replay_divergence` olayı; `strict` durur (`replay_diverged`), `tolerant` locator ile devam
  eder. Özgün aksiyon hedef uygulama öndeyken yapılmışsa ve uygulama önde değilse kurtarma çalışır ve aynı
  adım yeniden denenir (süreç ölümü senaryosunun arka plan adımları için kurtarma yapılmaz).
  Oynatılan aksiyon `origin: "replay"`, `params.replay_of: <özgün kimlik>` ile yazılır.
- **Hedef:** bulgunun parmak izi bu koşuda görülünce (`FindingsManager.seen`) durulur:
  `replay_reproduced`. Son adımdan sonra gecikmeli çökme için `grace_s` (5 sn) beklenir.
  `run_finished.replay` → `report.replay` (özgün koşu, hedef, yeniden üretildi mi, adım, sapma).
- **Minimizasyon** (`engine/minimizer.py`): her deneme ayrı bir replay koşusu (`<çıktı>/<app>_minimize_*/
  attempt_NN`). Sıra: tam zincir → adaylar → (aday yoksa) son ek araması → ddmin; aynı alt küme iki kez
  denenmez, deneme (`--max-attempts`, 30) ve süre (`--time-budget`) bütçesi. Adaylar
  (`minimization_hints`): kayıttaki ekran geçişlerinden kurulan grafikte başlangıç ekranından son
  1, 2, 4… ekran girişine en kısa yol + o girişten sonrası. Kabul edilen her küme bulguyu gerçekten
  üretmiştir; cihazda rastlantısal bir başarısızlık yalnızca küçültmeyi kaçırtır.
- **Sonucun kaydı:** `finding_minimized` koşu SONRASI olay olarak özgün `events.jsonl`'a eklenir
  (`append_annotation`: sıra numarası devam eder, zaman damgası son olayınki; duvar saati yazılmaz).
  `POST_RUN_KINDS` = {`finding_minimized`}: `RunDir.is_finished` bunları atlar. Rapor kurucu bulgunun
  `repro.action_ids`'ini minimal zincirle değiştirir ve `minimized: true` yapar; `findings.json` ve HTML
  ("Minimal adımlar") yeniden üretilir.
- **Diff** (`aegis diff A B`): parmak iziyle yeni (yalnız B), kapanan (yalnız A — B'de görülmedi),
  süren. Parmak izi sürümleri farklıysa karşılaştırma reddedilir. `--json`, `--fail-on-new`.
- **Yapılandırma:** `run.json`'daki yapılandırma maskelidir; setup flow'da maskeli değer varsa replay
  `--config` ister. Yapılandırma özgünden farklıysa (`config_sha256`) uyarı; APK sürümü farklıysa uyarı.

## Sonuçlar

- Fake sürücüde T01 benzeri çökmenin 605 adımlık zinciri 13 denemede 3 adıma iniyor ("Yeni not",
  5001 karakterlik başlık, Kaydet); adaylar olmadan aynı bütçeyle ancak %38 kısalıyordu (zincirin sonu
  4 adımlık bir döngü ve ikinin kuvveti uzunluktaki her son ek ana ekrandaki bir BACK ile başlıyordu).
- Replay "en iyi çaba"dır (TDD-2 §6): uygulamanın kendi zamanlaması ve sunucu verisi deterministik değil.
  Zamanlamaya bağlı hatalar (T03) her denemede üretilmeyebilir; `--attempts` oranı gösterir.
- Sıfırlama seviyesinin altındaki durum (ör. `clear_data` silmeyen harici depolama) özgün koşudan farklı
  olabilir; `--reset reinstall` ya da snapshot daha yakın bir başlangıç verir.
- "Kapanan" yalnızca "B'de görülmedi" demektir: hedefli bir replay'le tam koşu karşılaştırılırsa replay'in
  hiç denemediği bulgular da kapanan görünür. Anlamlı diff iki tam koşu arasındadır.
- Şema: `report.replay` (isteğe bağlı); olay türleri değişmedi (`finding_minimized` A1'den beri kayıtlı);
  `phase_changed.to` artık `replay` olabilir.
