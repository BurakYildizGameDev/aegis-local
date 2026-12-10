# 0020 — Ekran soyutlama motorda, kurtarma merdiveni, setup flow'lar ve isteğe bağlı snapshot

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-10 |
| **Faz** | A-Faz 6 |
| **İlgili** | TDD-1 §7 (ekran soyutlama, keşif), §11 (kurtarma, setup flow'lar); TDD-2 §6.12, §10; ADR 0009 (planlanan soyutlama ADR'si bu kayıtla karşılandı), ADR 0002, ADR 0005 |

## Bağlam

A5'e kadar ekran kimliği sürücüde (Android `l1_screen_hash`) üretiliyordu ve keşif `random_walk` ile
yürüyordu. A5'in uçtan uca koşusunda donmuş bir ekranda takılma görüldü (T02: 150 sn'de 16 aksiyonda
13 ANR), giriş gerektiren ekranlara ulaşmanın yolu yoktu ve kurtarma yalnızca "yeniden başlat / öne
getir"den ibaretti. A6'nın sözleşmeye dokunan kararları:

1. Soyutlama seviyesi kararı (L1 → L2 inceltme) koşu boyunca birikmiş bilgiye dayanır; sürücü bunu
   bilemez ve platformdan bağımsız olmalıdır (K1).
2. Setup flow'lar yapılandırmada yaşar ve `${env:}` sırları taşır.
3. Kurtarma merdiveninin 7. basamağı ("sürücüyü yeniden başlat") için sürücüde bir giriş noktası
   gerekir.
4. TDD-2 §14.1 `use_snapshot: true` varsayılanını öngörür.

## Karar

- **Ekran kimliği motorda üretilir** (`engine/screen_abstraction.py`). Sürücünün `ScreenState.screen_hash`
  değeri yalnızca ağaçsız ekranlar için kullanılır; ağaç varsa motor L0–L3 hash'ini hesaplayıp
  `ScreenState`'i `model_copy` ile günceller. Hash biçimi `s<seviye>:<sha1[:10]>`; algısal hash
  `img:<64 bit>`. `screen_observed` olayına `abstraction_level`, `visits` ve (yalnızca hedef uygulama
  için, düzenlenemez) `texts` alanları eklenir. `screen_observed` artık metinler değiştiğinde de
  yazılır (hash aynı kalsa bile): hata diyaloğu oracle'ı Snackbar gibi yapısı değişmeyen metinleri görür.
- **Yapılandırma eklemeleri** (geriye uyumlu, `CONFIG_SCHEMA_VERSION` değişmez): `explore.refine_threshold`,
  `stuck_after_actions`, `crash_loop_threshold`, `dangerous_probability`, `foreign_app_max_actions`,
  `grid`; `abstraction_level` 0'ı kabul eder; kökte `setup_flows: {ad: SetupFlow}`. Akış adımları
  deklaratiftir (`tap`, `long_press`, `input_text`, `clear_text`, `back`, `wait`, `expect`), TDD-1
  §11.2'ye ek olarak `only_if` (oturum hatırlanıyorsa girişi atla) ve `element_gone` koşulu vardır.
- **`BaseDriver.reconnect() -> bool`** soyut olmayan yeni metottur; varsayılan `False` (yenilenecek
  bağlantı yok → merdiven koşuyu `driver_unresponsive` ile bitirir). Android uiautomator2 bağlantısını
  ve okuyucu/girdi katmanını yeniden kurar.
- **`max_actions_per_screen` art arda sayılır** (toplam değil): çok ziyaret edilen merkez ekran
  (ana liste) gezinme için kullanılmaya devam edebilir.
- **Çökme döngüsü ayrı bulgudur**: merdiven `recovery` olayı (`step: crash_loop_detected`) yazar;
  `CrashOracle` bunu STAB-CRASH-003 ("kalıcı bozuk durum", anahtar `crash_loop|<çökme anahtarı>`)
  yapar. `recovery` olayları artık oracle'lara verilir (UX-STUCK-001 de bunu kullanır).
- **Snapshot isteğe bağlıdır**: `platform.android.use_snapshot` varsayılanı `false`.

## Snapshot ölçümü (aegis34, API 34, WHPX, emulator 35.5.10, Windows 11)

- Elle `adb emu avd snapshot save/load`: kaydetme ~2 sn, yükleme ~4–6 sn, uygulama ve uiautomator2
  açıkken de çalıştı.
- Uzun bir cihaz testi oturumundan sonra (35 test, 3,5 dk) sürücünün aldığı snapshot'a dönüşte emülatör
  `WHPX: Failed to set virtual processor context, hr=c0350015` ile **çöktü**.
- Bayat bir snapshot kaydı (listede görünen ama diskte olmayan) yüklenmeye çalışıldığında `KO: Snapshot
  load failure` döndü ve misafir Android **bozuldu** (`cmd: Can't find service: settings`): guard
  geri yüklemesi bile yapılamadı, emülatör soğuk başlatılıp ayarlar guard dosyasından geri alındı.
- Her snapshot RAM boyutunda (bu AVD'de ~4 GB) disk kullanır.

Bu yüzden SNAPSHOT yeteneği yalnızca `use_snapshot: true` ile, emülatörde ve kurulum sonrası snapshot
alınabildiyse bildirilir. Yükleme başarısız olursa yetenek düşer (`snapshot_unavailable` bildirimi) ve
bir daha denenmez; merdiven REINSTALL'a geçer. Ad `aegis_<pkg>_<port>_<apkhash8>`; aynı APK için
koşular arasında yeniden kullanılır, paketin eski snapshot'ları silinir.

## Sonuçlar

- Replay (A10) soyutlama kararını `screen_observed.abstraction_level`'dan okur; hash'ler sürücü
  değişse de motor sürümüyle kararlıdır.
- Fake ve Android sürücüsü aynı soyutlamadan geçer: sözleşme testleri değişmeden geçer.
- `config.schema.json` yeniden üretildi (`aegis schema export`).
- KVM/HVF'li ortamlarda `use_snapshot: true` yeniden ölçülmeli; varsayılanı değiştirmek yeni ADR ister.
