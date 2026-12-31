# Ayarlar

<!-- Üretilir: uv run python scripts/config_reference.py — elle düzenlemeyin. -->

Değerler şu sırayla birleşir, sonraki öncekini ezer: varsayılanlar → `config/profiles/<mode>.yaml` →
`--config` dosyası → ortam değişkenleri → komut satırı.

- **YAML:** `--config ayarlar.yaml` dosyasında yalnızca değiştirmek istediğiniz anahtarları yazın.
- **Ortam değişkeni:** `AEGIS_` + bölüm ve anahtar, büyük harfle, `__` ile ayrılmış. Örnek: `network.port` →
  `AEGIS_NETWORK__PORT=9090`.
- Bilinmeyen anahtar ya da geçersiz değer koşuyu başlatmaz (çıkış kodu 3).
- `quick` ve `aggressive` modları bazı varsayılanları değiştirir. Koşuda geçerli olan değerler
  `run.json`'dadır.

Giriş adımları (`setup_flows`) için: [İlk koşu](02-ilk-kosu.md).

## run

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `run.duration_s` | `300` | tamsayı (> 0) | Testin süresi (sn); kurulum, yetkilendirme testi ve rapor buna eklenir |
| `run.mode` | `standard` | `quick`, `standard`, `aggressive` | süre ve faz payları için hazır profil |
| `run.master_seed` | yok | tamsayı | verilmezse rastgele, run.json'a yazılır |
| `run.phases` | `auto` | `auto` ya da liste (`explore`, `fuzz`, `stress`, `net_chaos`) | auto: hepsi; liste verilirse yalnızca onlar |
| `run.phase_ratios` | `{"explore": 0.4, "fuzz": 0.35, "stress": 0.15, "net_chaos…` | eşleme | Fazların süredeki payı; toplamı 1 olmalı. Kapalı fazın payı ötekilere oranlarıyla dağıtılır |
| `run.max_findings` | `200` | tamsayı (> 0) | Bu sayıdan sonra yeni bulgu kaydedilmez |
| `run.max_recoveries` | `15` | tamsayı (≥ 0) | Art arda bu kadar kurtarma denemesi sonuç vermezse koşu biter |
| `run.settle_ms` | `300` | tamsayı (≥ 0) | Her aksiyondan sonra beklenen süre |
| `run.correlation_window_s` | `5.0` | sayı (> 0) | Ağ isteği, ondan en çok bu kadar önce biten aksiyona bağlanır |
| `run.output_dir` | `reports` | metin | Koşu dizinlerinin yazıldığı yer |

## explore

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `explore.strategy` | `unvisited_first` | metin | Keşif stratejisi: unvisited_first, weighted_novelty, random_walk ya da coordinate_grid |
| `explore.abstraction_level` | `auto` | `auto` ya da tamsayı (≥ 0, ≤ 3) | İki ekran neye göre aynı sayılır. 0: pencere adı, 1: + etkileşimli öğeler, 2: + sabit metinler, 3: + işaretli ve etkin durumları, auto: 1 ile başlar, gereken ekranda 2'ye geçer |
| `explore.refine_threshold` | `4` | tamsayı (≥ 1) | auto iken: bir ekranın bu sayıdan fazla farklı metinli hali görülürse metinler de ayırt edici olur |
| `explore.max_actions_per_screen` | `40` | tamsayı (> 0) | Bir ekranda en çok bu kadar aksiyon denenir |
| `explore.max_actions_per_window` | `40` | tamsayı (≥ 0) | (W9b) Aynı adlı pencerede art arda bu kadar aksiyondan sonra, başka pencerede denenmemiş aday varsa oraya gidilir (yol bilinmiyorsa BACK ile pencere kapatılır). 0: kapalı |
| `explore.stuck_after_actions` | `8` | tamsayı (≥ 2) | Ekran içeriği bu kadar ardışık aksiyonda hiç değişmezse "donuk": BACK, sonra RESTART |
| `explore.crash_loop_threshold` | `3` | tamsayı (≥ 1) | Aynı parmak izli başlatma çökmesi art arda bu kadar olursa çökme döngüsü: CLEAR_DATA |
| `explore.dangerous_probability` | `0.05` | sayı (≥ 0, ≤ 1) | tehlikeli öğeye dokunma olasılığı |
| `explore.foreign_app_max_actions` | `3` | tamsayı (≥ 0) | izinli dış uygulamada en fazla aksiyon |
| `explore.grid.rows` | `8` | tamsayı (≥ 1, ≤ 40) | Öğe ağacı vermeyen ekranlarda (oyun, canvas) dokunma ızgarasının satırları |
| `explore.grid.cols` | `4` | tamsayı (≥ 1, ≤ 40) | Aynı ızgaranın sütunları |
| `explore.dangerous_patterns` | `["(?i)log ?out\|sign ?out\|çıkış\|oturumu kapat", "(?i)delet…` | liste (metin) | Metni eşleşen öğelere (çıkış, hesap silme) nadiren dokunulur |
| `explore.avoid_patterns` | `[]` | liste (metin) | Metni eşleşen öğelere hiç dokunulmaz |
| `explore.allowed_foreign_apps` | `["com.google.android.permissioncontroller", "com.android.…` | liste (metin) | Öne geçtiğinde kısa süre gezilebilen dış uygulamalar (izin penceresi, dosya seçici) |
| `explore.inline_fuzz` | `true` | `true`, `false` | Keşif yeni bir form görünce hemen birkaç fuzz vakası çalıştırır |
| `explore.navigation_first` | `true` | `true`, `false` | (W9b) unvisited_first önce yeni ekran açabilecek öğeleri dener ("..." ile bitenler en önde); metin alanları ve onay kutuları, gezinme adayı kalmış ekran yoksa denenir |

## fuzz

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `fuzz.payload_file` | `payloads/fuzz_payloads.yaml` | metin | Fuzz payload dosyası |
| `fuzz.prompt_injection_file` | `payloads/prompt_injection.yaml` | metin | Yalnızca alan "sohbet/asistan" gibi göründüğünde seçilir (hedef tipi `chat`); "" → kapalı |
| `fuzz.categories` | `["boundary", "encoding", "type_mismatch", "injection", "f…` | liste (metin) | Kullanılan payload kategorileri |
| `fuzz.max_payloads_per_field` | `12` | tamsayı (> 0) | Alan başına ilk turda denenecek payload sayısı; bütün formlar bitip süre kalırsa ötekiler de denenir |
| `fuzz.max_dictionary_per_field` | `4` | tamsayı (≥ 0) | Uygulamanın kodundan çıkarılan sabitlerden alan başına denenecek sayı; 0 → kapalı |
| `fuzz.submit_after_input` | `true` | `true`, `false` | Payload yazıldıktan sonra form gönderilir |
| `fuzz.toggle_options` | `true` | `true`, `false` | (W8) Formun ilk vakasından sonra onay kutuları ve anahtarlar varsayılanın tersine çevrilip öyle bırakılır: seçenek açıkken çalışan kod yolları da (başka ekranlarda da) denensin |
| `fuzz.inline_cases_per_screen` | `2` | tamsayı (≥ 0) | explore.inline_fuzz: keşif yeni bir form ekranı görünce o ekranda (ve aynı adlı pencerede toplam) hemen çalıştırılan vaka sayısı |
| `fuzz.valid_values` | `{"email": "aegis+{canary}@example.com", "password": "{can…` | eşleme | Gönderimde diğer alanlara yazılan geçerli değerler; `{canary}` yeni canary ile değişir |

## privacy

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `privacy.storage_scan_interval_s` | `120.0` | sayı (> 0) | Uygulama depolaması (yetenek varsa) bu aralıkla, parola canary'li gönderimden sonra ve koşu sonunda taranır |
| `privacy.storage_scan_after_submit_s` | `5.0` | sayı (≥ 0) | parola canary'li gönderimden sonra |
| `privacy.watch_setup_secrets` | `true` | `true`, `false` | Setup flow'daki `secret: true` değerler de canary gibi izlenir (log/depolama sızıntısı) |
| `privacy.min_secret_length` | `6` | tamsayı (≥ 4) | daha kısa sırlar her yerde eşleşir |

## stress

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `stress.rapid_tap.count` | `20` | tamsayı (> 0) | Art arda dokunma sayısı |
| `stress.rapid_tap.interval_ms` | `50` | tamsayı (> 0) | Dokunuşlar arasındaki süre |
| `stress.rotate_probability` | `0.15` | sayı (≥ 0, ≤ 1) | işlem sırasında döndürme |
| `stress.rotate_after_tap_ms` | `[100, 500]` | [en az, en çok] | gönderim dokunuşundan sonra döndürme gecikmesi |
| `stress.background_probability` | `0.1` | sayı (≥ 0, ≤ 1) | Uygulamayı arka plana alıp geri getirme |
| `stress.background_duration_ms` | `[200, 5000]` | [en az, en çok] | Arka planda kalma süresi |
| `stress.rapid_back.count` | `5` | tamsayı (> 0) | Art arda geri tuşu sayısı |
| `stress.rapid_back.interval_ms` | `100` | tamsayı (> 0) | Basışlar arasındaki süre |
| `stress.rapid_back_probability` | `0.05` | sayı (≥ 0, ≤ 1) | Art arda geri tuşu |
| `stress.memory_pressure_probability` | `0.05` | sayı (≥ 0, ≤ 1) | Bellek baskısı bildirimi gönderme |
| `stress.trim_memory_levels` | `["RUNNING_CRITICAL", "RUNNING_LOW"]` | liste (metin) | Gönderilen bellek baskısı seviyeleri |
| `stress.process_death_probability` | `0.1` | sayı (≥ 0, ≤ 1) | HOME → kill → son görev |
| `stress.process_death_background_ms` | `1000` | tamsayı (≥ 0) | Süreç öldürülmeden önce arka planda geçen süre |
| `stress.setting_change_probability` | `0.05` | sayı (≥ 0, ≤ 1) | Sistem temasını ya da yazı boyutunu değiştirip geri alma . Toplam 1'i aşarsa ağırlıklar orantılı küçülür |
| `stress.resize_probability` | `0.05` | sayı (≥ 0, ≤ 1) | (W8, ADR 0046) Windows senaryoları. Yalnızca sürücünün yeteneği varsa ağırlığa girer; Android'de seçim dağılımı değişmez. Pencereyi uç boyutlara getirme (en küçük, en büyük, ekrandan büyük) |
| `stress.dpi_change_probability` | `0.03` | sayı (≥ 0, ≤ 1) | Pencereye DPI değişimi bildirme |
| `stress.theme_change_probability` | `0.03` | sayı (≥ 0, ≤ 1) | Açık/koyu tema değişimi (geri alınır) |
| `stress.second_instance_probability` | `0.03` | sayı (≥ 0, ≤ 1) | Uygulamanın ikinci örneğini başlatma |
| `stress.paste_probability` | `0.05` | sayı (≥ 0, ≤ 1) | Odaktaki alana panodan uzun ya da bozuk metin yapıştırma |

## telemetry

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `telemetry.sample_every_n_actions` | `5` | tamsayı (> 0) | Kaç aksiyonda bir bellek ve işlemci ölçülür |
| `telemetry.memory_trend.min_samples` | `12` | tamsayı (≥ 2) | Bellek artışı için en az ölçüm sayısı |
| `telemetry.memory_trend.slope_kb_per_min` | `2048` | sayı (> 0) | Bundan hızlı artış (KB/dk) bulgu olur |
| `telemetry.memory_trend.r2` | `0.8` | sayı (≥ 0, ≤ 1) | Artışın doğrusallığı en az bu kadar olmalı |

## evidence

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `evidence.enabled` | `true` | `true`, `false` | Bulgulara kanıt (ekran görüntüsü, log, stack trace) eklenir |
| `evidence.screenshot_on_new_screen` | `true` | `true`, `false` | İlk kez görülen ekranın görüntüsü alınır |
| `evidence.screenshot_every_n_actions` | `10` | tamsayı (≥ 0) | halka tampon için; 0 = kapalı |
| `evidence.ring_size` | `10` | tamsayı (≥ 0) | kalıcı olmayan son ekran görüntüleri |
| `evidence.pin_preceding` | `3` | tamsayı (≥ 0) | bulguda kalıcılaştırılan önceki ekran görüntüleri |
| `evidence.max_mb` | `500` | sayı (> 0) | Kanıt dizininin sınırı; aşılınca en eski kalıcı olmayan dosyalar silinir |
| `evidence.log_buffer_s` | `300` | tamsayı (> 0) | log penceresi için tutulan geçmiş |
| `evidence.max_log_window_lines` | `2000` | tamsayı (> 0) | Bulguya eklenen log satırı sınırı |

## network

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `network.enabled` | `false` | `true`, `false` | HTTP(S) trafiği yakalanır (`--enable-proxy`) |
| `network.mode` | `system_proxy` | `none`, `system_proxy`, `wireguard`, `local_capture` | system_proxy: cihazın proxy ayarı; wireguard: onu yok sayan uygulamalar için tünel (`aegis net wireguard`); local_capture Android'de yok |
| `network.port` | `8080` | tamsayı (≥ 1, ≤ 65535) | doluysa otomatik boş port |
| `network.wireguard_port` | `51820` | tamsayı (≥ 1, ≤ 65535) | `mode: wireguard` (UDP). Cihazdaki tünel yapılandırmasında yazılıdır; doluysa başka porta geçilmez |
| `network.ca_strategy` | `auto` | `auto`, `debug_overrides`, `system_store_root`, `none` | system_store_root: root'lu emülatörde CA yalnızca hedef uygulamaya sistem CA'sı gibi görünür |
| `network.verify_window_s` | `30.0` | sayı (> 0) | HTTPS'in yakalanabildiğine karar vermek için beklenen süre |
| `network.upstream_insecure` | `false` | `true`, `false` | Sunucu sertifikasını doğrulama: yalnızca kendi imzalı geliştirme sunucuları için |
| `network.read_only` | `false` | `true`, `false` | İnternete yalnız okuma istekleri (GET/HEAD/OPTIONS) çıkar; yalnızca proxy'den geçen trafikte |
| `network.chaos.enabled` | `false` | `true`, `false` | Sunucu yanıtları bilerek bozulur (`--enable-proxy-chaos`) |
| `network.chaos.rules_file` | `payloads/chaos_rules.yaml` | metin | Bozma kuralları |
| `network.chaos.window_s` | `8.0` | sayı (> 0) | bozuk yanıttan sonra bu sürede olan çökme ona bağlanır |
| `network.chaos.loading_timeout_s` | `15.0` | sayı (> 0) | yüklenme göstergesi bu kadar durursa bulgu |
| `network.chaos.reopen_app` | `true` | `true`, `false` | kaos fazında uygulama yeniden açılır: açılış istekleri de denensin |
| `network.chaos.min_duration_s` | `60.0` | sayı (≥ 0) | Kısa koşuda fazın oranı yetmezse faz buna uzatılır; koşunun en çok beşte biri (run.phases: auto iken) |
| `network.record_offline_mock` | `true` | `true`, `false` | ham kayıt (network/flows.mitm): sunucusuz yeniden oynatma için |
| `network.raw_log_max_mb` | `200` | tamsayı (> 0) | Ham kayıt bu boyutu aşacakken yeni dosyaya geçilir; en çok 2 eski parça saklanır (toplam 3 katı) |
| `network.offline_mock.file` | yok | metin | bir koşunun network/flows.mitm dosyası |
| `network.offline_mock.match` | `template` | `body`, `query`, `path`, `template` | Birebir aynı istek kayıtta yoksa eşleşme en çok bu kadar gevşetilir (template: /notes/{id}) |
| `network.offline_mock.on_missing` | `502` | `passthrough`, `404`, `502` | kayıtta olmayan istek |

## authz

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `authz.enabled` | `false` | `true`, `false` | scope.yaml olmadan açılamaz |
| `authz.scope_file` | `config/scope.yaml` | metin | İzin verilen hostlar ve yetki beyanı |
| `authz.similarity_threshold` | `0.9` | sayı (> 0, ≤ 1) | A'nın yanıtına benzerlik |
| `authz.max_examples` | `3` | tamsayı (≥ 1) | bir uç noktada denenen en çok kayıt |
| `authz.timeout_s` | `10.0` | sayı (> 0) | istek başına |
| `authz.login_wait_s` | `10.0` | sayı (≥ 0) | B girişinden sonra kimliğinin görülmesi için |

## llm

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `llm.enabled` | `false` | `true`, `false` | Bu sürümde LLM kullanan bir özellik yok; bölüm ileriki sürümler için ayrılmıştır |
| `llm.base_url` | `http://127.0.0.1:11434` | metin | Yalnızca bu bilgisayardaki sunucu kabul edilir |
| `llm.model` | boş | metin | Model adı |
| `llm.timeout_s` | `30.0` | sayı (> 0) | İstek zaman aşımı |

## redaction

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `redaction.patterns` | `["(?i)bearer\\s+(?P<secret>[a-z0-9._~+/=-]+)", "(?i)\"(?:…` | liste (metin) | `secret` adlı grup varsa yalnızca o kısım maskelenir; yoksa eşleşmenin tamamı |

## static

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `static.enabled` | `true` | `true`, `false` | Android koşularında STATIC fazı (`aegis run --no-static` kapatır) |
| `static.depth` | `manifest` | `manifest`, `full` | manifest \| full (DEX kod kuralları, zaman sınırlı) |
| `static.timeout_s` | `300.0` | sayı (> 0) | `depth: full` analizinin süre sınırı |
| `static.required_target_sdk` | `36` | tamsayı (> 0) | STATIC-AND-011 (Play zorunlu seviyesi, 2026-12) |
| `static.required_ios_sdk` | `26` | tamsayı (> 0) | STATIC-IOS-016 (App Store'un kabul ettiği en eski iOS SDK'sı, 2026-12) |
| `static.required_ios_min` | `13` | tamsayı (> 0) | STATIC-IOS-017 (App Store'un kabul ettiği en düşük hedef iOS sürümü, 2026-12) |
| `static.ignore_packages` | `["androidx.", "android.support.", "com.google.", "kotlin.…` | liste (metin) | Kod kurallarında atlanan kitaplık paketleri A17: kripto/yardımcı kütüphanelerin kendi şifre kipi ve EST istemcisi uygulamanın kararı değil |

## report

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `report.suppressions_file` | boş | metin | bilinen bulgular; boş → yok |

## platform

| Ayar | Varsayılan | Değerler | Açıklama |
|---|---|---|---|
| `platform.android.device_serial` | yok | metin | birden çok cihaz varsa zorunlu |
| `platform.android.avd_name` | yok | metin | verilirse ve cihaz yoksa emülatör başlatılır (ör. aegis34) |
| `platform.android.headless` | `false` | `true`, `false` | Aracın başlattığı emülatör penceresiz açılır |
| `platform.android.emulator_gpu` | yok | `auto`, `host`, `swiftshader_indirect`, `swangle_indirect` | Aracın başlattığı emülatörün çizim yolu (`-gpu`). Verilmezse penceresizde swiftshader_indirect, pencerelide emülatörün kendi seçimi. Uygulama emülatörü kapatıyorsa swangle_indirect deneyin |
| `platform.android.boot_timeout_s` | `180.0` | sayı (> 0) | Emülatörün açılması için en uzun bekleme |
| `platform.android.use_snapshot` | `false` | `true`, `false` | Kurtarmada emülatör anlık görüntüsüne dönülür. Her biri ~4 GB disk kullanır; Windows'ta (WHPX) yükleme emülatörü çökertebildiği için kapalıdır |
| `platform.android.disable_animations` | `true` | `true`, `false` | Koşu süresince sistem animasyonları kapatılır; sonunda geri açılır |
| `platform.android.grant_runtime_permissions` | `true` | `true`, `false` | çalışma zamanı izinleri kurulumda verilir |
| `platform.android.allow_uninstall_existing` | `false` | `true`, `false` | İmzası farklı kurulu uygulama kaldırılabilir; verisi silinir |
| `platform.android.permission_dialog_policy.allow` | `0.8` | sayı (≥ 0, ≤ 1) | İzin penceresinde izin verme olasılığı |
| `platform.android.permission_dialog_policy.deny` | `0.2` | sayı (≥ 0, ≤ 1) | Reddetme olasılığı; `allow` ile toplamı 1 olmalı |
| `platform.android.ui.dump_timeout_s` | `10.0` | sayı (> 0) | Ekran okumanın zaman aşımı |
| `platform.android.ui.fallback_uiautomator_cli` | `true` | `true`, `false` | uiautomator2 yanıt vermezse `uiautomator dump` denenir |
| `platform.android.ui.allowed_foreign_apps` | `["com.google.android.permissioncontroller", "com.android.…` | liste (metin) | Öğeleri okunabilen dış uygulamalar |
| `platform.android.input.long_text_chunk` | `1000` | tamsayı (> 0) | Uzun metin bu boyda parçalarla yazılır |
| `platform.android.input.hide_keyboard_after_input` | `true` | `true`, `false` | Metin yazıldıktan sonra klavye kapatılır |
| `platform.android.telemetry.fd_metrics` | `auto` | `true`, `false` ya da `auto` | auto → debuggable ise açık |
| `platform.android.telemetry.gc_before_meminfo` | `auto` | `true`, `false` ya da `auto` | meminfo'dan önce `run-as <paket> kill -10 <pid>` (ART: SIGUSR1 → GC). Toplanmamış Activity'ler "Activities" sayısını oynatır; GC sonrası sayı yalnızca tutulanları gösterir. auto → debuggable ya da root'lu emülatör |
| `platform.android.telemetry.gc_settle_ms` | `100` | tamsayı (≥ 0) | Çöp toplamadan sonra ölçüme kadar beklenen süre |
| `platform.android.telemetry.activity_holders` | `true` | `true`, `false` | Kapatılmış ekran bellekte kalıyorsa onu tutan nesne bellek dökümünden bulunur (koşu başına en çok 6 kez) |
| `platform.android.storage.scan` | `auto` | `true`, `false` ya da `auto` | auto → debuggable ise açık (run-as) |
| `platform.android.storage.max_file_kb` | `1024` | tamsayı (> 0) | prefs/files: daha büyük dosya atlanır |
| `platform.android.storage.max_db_kb` | `51200` | tamsayı (> 0) | databases/*.db |
| `platform.android.components.enabled` | `true` | `true`, `false` | Dışa açık bileşenler ve deep link'ler bozuk girdilerle denenir |
| `platform.android.components.budget_ratio` | `0.1` | sayı (≥ 0, ≤ 1) | toplam sürenin en çok bu kadarı (STATIC ipuçları gerekir) |
| `platform.android.components.include` | `["activity", "service", "receiver", "provider"]` | liste (`activity`, `service`, `receiver`, `provider`) | denenecek bileşen türleri |
| `platform.android.components.deep_links` | `true` | `true`, `false` | Deep link'ler de denenir |
| `platform.android.components.extras_file` | `payloads/intent_extras.yaml` | metin | genel anahtarlar + tip mutasyonları |
| `platform.android.components.settle_ms` | `1500` | tamsayı (≥ 0) | her başlatmadan sonra bekleme |
| `platform.android.components.max_same_crash` | `3` | tamsayı (> 0) | bileşen aynı çökmeyi bu kadar verirse kalanı atlanır |
| `platform.android.stress.process_death_restore` | `true` | `true`, `false` | arka planda süreci öldürüp son görevden geri yükleme |
| `platform.android.stress.check_saves` | `true` | `true`, `false` | Süreç öldürülünce bozulan ya da kaybolan kayıt dosyası aranır (debuggable ya da root'lu emülatör) |
| `platform.windows.isolation` | `none` | `none`, `sandbox`, `hyperv`, `remote` | Uygulamanın çalışacağı yalıtım düzeyi |
| `platform.windows.ui.max_depth` | `30` | tamsayı (≥ 1) | UI Automation ağacında en çok derinlik |
| `platform.windows.ui.max_elements` | `2000` | tamsayı (≥ 1) | Bir ekranda okunacak en çok öğe |
| `platform.windows.ui.read_timeout_ms` | `3000` | tamsayı (≥ 100) | Bir ağaç okumasının üst süresi |
| `platform.windows.back_strategy` | `escape_then_close` | `escape_then_close`, `escape`, `close` | Geri gitme davranışı |
| `platform.windows.confirm_button_names` | `["OK", "Tamam", "Yes", "Evet", "Save", "Kaydet", "Open", …` | liste (metin) | Onay düğmelerinde tanınan adlar |
| `platform.windows.cancel_button_names` | `["Cancel", "İptal", "No", "Hayır", "Close", "Kapat"]` | liste (metin) | İptal düğmelerinde tanınan adlar |
| `platform.windows.app_data_paths` | `["%APPDATA%\\{app}", "%LOCALAPPDATA%\\{app}"]` | liste (metin) | Uygulama verisi yolları; {app} uygulama adıyla değiştirilir |
| `platform.windows.privacy_scan_paths` | `["%APPDATA%\\{app}", "%LOCALAPPDATA%\\{app}", "%USERPROFI…` | liste (metin) | Gizlilik taramasında taranacak veri dizinleri; {app} uygulama adıyla değiştirilir |
| `platform.windows.privacy_registry_keys` | `["Software\\{app}"]` | liste (metin) | HKCU altında taranacak kayıt defteri anahtarları; {app} uygulama adıyla değiştirilir |
| `platform.windows.launch` | `exe` | `exe`, `aumid`, `shell` | Uygulamayı başlatma yöntemi |
| `platform.windows.chromium_accessibility` | `auto` | `auto`, `always`, `never` | (W9, ADR 0047) Chromium tabanlı arayüzlerde (Electron, CEF, WebView2) web içeriği ağacını açma: auto → ağaç boşsa bir kez --force-renderer-accessibility ile yeniden başlatır; always → her başlatmada |
| `platform.windows.java_access_bridge` | `auto` | `auto`, `never` | (W9b) Swing/AWT pencerelerini Java Access Bridge ile okuma. auto → Swing penceresinde UIA ağacı boşsa ve uygulamanın Java çalışma zamanında jdk.accessibility modülü ile köprü DLL'leri varsa, uygulama bir kez köprü açık olarak yeniden başlatılır (yalnız süreç ortamı; kullanıcı ayarı değişmez). never → kapalı |
| `platform.windows.surface.enabled` | `true` | `true`, `false` | Faz etkin |
| `platform.windows.surface.budget_ratio` | `0.1` | sayı (≥ 0, ≤ 1) | Koşu süresinin bu faza ayrılan payı |
| `platform.windows.surface.argv` | `true` | `true`, `false` | Komut satırı argüman fuzz'ı |
| `platform.windows.surface.uris` | `true` | `true`, `false` | Protokol (URI) işleyicisi fuzz'ı |
| `platform.windows.surface.files` | `true` | `true`, `false` | Dosya ilişkilendirmesi fuzz'ı (bozuk örnek dosyalar) |
| `platform.windows.surface.schemes` | `[]` | liste (metin) | Statik ve kayıt defteri bulgularına ek denenecek şemalar ("aegisnotes") |
| `platform.windows.surface.file_types` | `[]` | liste (metin) | Ek denenecek dosya uzantıları (".aegisnote") |
| `platform.windows.surface.flags` | `[]` | liste (metin) | Ek denenecek bayraklar ("--safe-mode") |
| `platform.windows.surface.argv_deny` | `["register", "unregister", "regserver", "unregserver", "i…` | liste (metin) | Bu sözcükleri içeren bayraklar denenmez (sistemi ya da kullanıcı verisini değiştirebilir) |
| `platform.windows.surface.max_arg_chars` | `8000` | tamsayı (≥ 64, ≤ 30000) | Bir başlatmadaki argümanların toplam uzunluğu (Windows komut satırı sınırı 32767) |
| `platform.windows.surface.max_file_bytes` | `1048576` | tamsayı (≥ 1024, ≤ 1.67772e+07) | Üretilen bozuk dosyanın en büyük boyutu |
| `platform.windows.surface.settle_ms` | `2000` | tamsayı (≥ 0) | Her başlatmadan sonra bekleme |
| `platform.windows.surface.max_same_crash` | `3` | tamsayı (> 0) | Aynı grup aynı çökmeyi bu kadar verirse kalanı atlanır |
| `platform.windows.stress.memory_headroom_mb` | `{"RUNNING_CRITICAL": 16, "RUNNING_LOW": 64, "COMPLETE": 4}` | eşleme | Bellek baskısı (iş nesnesi sınırı): trim düzeyi → anlık bellek kullanımının üstüne bırakılan pay |
| `platform.windows.stress.memory_limit_hold_ms` | `3000` | tamsayı (≥ 0) | Bellek sınırının uygulandığı süre; sonra kaldırılır |
| `platform.windows.stress.dpi_values` | `[144, 192, 96]` | liste (tamsayı) | Denenecek DPI değerleri |
| `platform.windows.stress.second_instance_wait_ms` | `3000` | tamsayı (≥ 0) | İkinci örneğin gözlendiği süre |
| `platform.windows.stress.paste_max_chars` | `100000` | tamsayı (≥ 1) | Yapıştırılan metnin en çok uzunluğu |
| `platform.ios.simulator` | boş | metin | Kullanılacak simülatörün UDID'si. Boşsa koşu için yeni bir simülatör oluşturulur ve sonunda silinir |
| `platform.ios.device_type` | boş | metin | Oluşturulacak simülatörün cihaz türü ("iPhone 17"); boşsa en yeni iOS'un ilk iPhone'u |
| `platform.ios.boot_timeout_s` | `420.0` | sayı (> 0) | Simülatörün açılması için en uzun bekleme |
| `platform.ios.wda_path` | boş | metin | Hazır WebDriverAgent klasörü; boşsa ~/.aegis/wda içinde aranır |
| `platform.ios.wda_timeout_s` | `420.0` | sayı (> 0) | WebDriverAgent'ın yanıt vermeye başlaması için en uzun bekleme |
| `platform.ios.tree_timeout_s` | `30.0` | sayı (> 0) | Ekran ağacı okumasının üst süresi |
| `platform.ios.grant_permissions` | `true` | `true`, `false` | Konum, fotoğraf, rehber gibi izinler uygulama açılmadan verilir |
| `platform.ios.max_text_chars` | `2000` | tamsayı (≥ 1) | Bir alana yazılacak en uzun metin; daha uzunu denenmez (harfler tek tek yazılır) |
| `platform.ios.crash_report_wait_s` | `90.0` | sayı (≥ 0) | Çökme raporunun yazılması için en uzun bekleme (sistem raporu 8–90 sn sonra yazar) |
| `platform.ios.storage_scan` | `true` | `true`, `false` | Uygulamanın veri klasörü gizlilik için taranır |
| `platform.ios.max_file_kb` | `1024` | tamsayı (≥ 1) | Taranan bir dosyanın en büyük boyutu |
| `platform.ios.max_db_kb` | `51200` | tamsayı (≥ 1) | Taranan bir veritabanının en büyük boyutu |
