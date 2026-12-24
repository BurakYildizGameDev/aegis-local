# 0021 — Stres modu, sistem komutları ve süreç ölümü senaryosu

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-10 |
| **Faz** | A-Faz 8 |
| **İlgili** | TDD-1 §9 (stres), §6 (fazlar); TDD-2 §10 (süreç ölümü + geri yükleme); ADR 0002, ADR 0003, ADR 0004, ADR 0005, ADR 0018 |

## Bağlam

A8 stres fazını kendi motoruyla çalıştırır: hızlı dokunma, işlem sırasında döndürme, arka plan/ön plan,
art arda BACK, bellek baskısı ve Android'e özgü **süreç ölümü sonrası geri yükleme**. Sözleşmeye dokunan
sorular:

1. Bellek baskısı (`am send-trim-memory`) ve arka plandaki süreci öldürme (`am kill`) hangi aksiyon
   türüyle ifade edilmeli? TDD-1 §9 "KEY_EVENT dışı komut; sürücü `params` ile destekler" der ama türü
   belirlemez.
2. "Dokunuştan 100–500 ms sonra döndür" iki ayrı aksiyonla yapılırsa araya motorun ekran okuması ve
   oturma beklemesi girer (cihazda ~0,5–1 sn); hedeflenen aralık tutturulamaz.
3. Süreç ölümü senaryosunda uygulama bilerek arka plandadır. Mevcut döngü hedef dışı ekranı "uygulamadan
   çıkıldı" sayıp kurtarma merdivenini başlatır; senaryo yarıda kalır.
4. Aracın kendi `am kill`'i süreç ölümü olarak algılanır (STAB-DEATH-001 yanlış pozitifi).
5. Son görevlere dönüşün başarısını ne kanıtlar? Ölçüldü (API 34, Pixel launcher): son görevler ekranı
   başlatıcının içindedir, `mCurrentFocus` HOME ile aynıdır; geri yüklenen süreç T16'da ~1,4 sn içinde
   çöker, ön plan sorgusu bunu kaçırabilir.

## Karar

- **Yeni aksiyon türü `ActionType.SYSTEM`**, `params.command` ile:
  - `trim_memory` (`params.level`): `MEMORY_PRESSURE` yeteneği ister.
  - `kill_background`: `PROCESS_KILL` yeteneği ister.
  - Komut → yetenek eşlemesi `core.models.SYSTEM_COMMANDS`'dadır. Bu türü bilmeyen sürücü `UNSUPPORTED`
    döndürür; yanlışlıkla tuşa basmaz.
- **`kill_background` sürücüde sıra doğrulaması yapar.** Sürücü önce ön plandaki paketi okur.
  - Hedef öndeyse `am kill` hiç çağrılmaz; sonuç `TARGET_IN_FOREGROUND` olur.
  - Değilse PID'ler önce araç kaynaklı ölüm olarak işaretlenir (force-stop ile aynı yol), ardından
    `am kill` çalışır ve süreç yok olana kadar en çok 2 sn beklenir.
  - `achieved` alanına öldürme sırasındaki ön plan paketi ve öldürülen PID'ler yazılır.
- **Son görevden dönüş: `FOREGROUND` + `params.via = "recents"`.** `KEYCODE_APP_SWITCH` gönderilir,
  ardından ekran ortasındaki en son görev kartına dokunulur.
  - Başarı ölçütü: `am_proc_start` olay kaydında hedef için yeni süreç görülmesi ya da hedefin önde ve
    canlı olması.
  - `achieved.component` başlatılan bileşeni verir. Geri yüklemede bu, giriş noktası değil üstteki
    Activity'dir (AegisTarget'ta `LoginActivity` değil `MainActivity`).
  - Başarısızsa HOME'a basılıp başlatıcı yoluyla (monkey) açılır ve `method: launcher_fallback` yazılır.
- **İşlem sırasında döndürme sürücüde yapılır:** `TAP` + `params.rotate_after_ms`. Sürücü dokunur,
  hedef süre dolana kadar bekler ve döndürür. Gerçekleşen gecikme `achieved.rotate_after_ms` alanına
  yazılır. Art arda BACK `BACK` + `params.count`/`interval_ms` ile yapılır; aralıklar ölçülür.
  `BACKGROUND` artık `params.duration_ms` alır.
- **Stres motoru** (`engine/stress.py`) stres fazında aksiyonları seçer.
  - Önce etkin her senaryo tohumlu bir sırayla bir kez denenir; sonra her seferinde tohumlu
    ağırlıklarla bir senaryo seçilir. `*_probability` değerleri ağırlıktır; kalan pay rapid tap'e gider.
    İlk tur, 5 dakikalık koşuda stres fazının yalnızca ~10 senaryo seçebilmesinden geliyor: ağırlığı
    0,10 olan süreç ölümü koşuların ~%35'inde hiç denenmiyordu (A9 kabulü, seed 41/42).
  - Yeteneği olmayan senaryonun ağırlığı sıfırlanır ve payı başka senaryoya kaymaz.
  - Gönderim adayı gerektiren senaryolar (rapid tap, döndürme) gönderim adayı görülmüş ekranlardan en az
    stres görmüş olanına `path_to` ile gider.
  - Süreç ölümü senaryosu, alanı olan bir forma gider ve ilk alana stres kaynaklı bir canary yazar.
    Geri yüklemeden sonra ekranın aynı olup olmadığı ve değerin korunup korunmadığı ölçülür. Bu ölçüm
    bilgi amaçlıdır; geri yüklemedeki çökmeyi çökme oracle'ı bulur.
- **Arka plan adımları kurtarmayı atlar.** Kuyruktaki sıradaki adım `background_ok` ise (öldürme, dönüş),
  orkestratör hedef dışı ekranı "uygulamadan çıkıldı" saymaz; adımı çalıştırır. Kurtarma başlarsa yarım
  senaryo bırakılır (`interrupted`).
- **Stres aksiyonları ekran grafiğine kenar olarak girmez** ve "etkisiz aksiyon" sayacını artırmaz.
  Arka plan/geri yükleme kenarları gezinme yolu olmamalıdır.
- **Rapor:** `report.stress` alanı `run_finished.data.stress`'ten gelir (ADR 0003: rapor olaylardan
  türetilir). İçerdiği bilgiler:
  - senaryo sayıları;
  - rapid tap için hedef aralık ve gerçekleşen aralığın ortalaması, p95'i ve en büyüğü;
  - dokunuştan döndürmeye kadar gerçekleşen gecikmenin en küçüğü, ortalaması ve en büyüğü;
  - süreç ölümü için öldürme sayısı, dönüş yolları ve geri yükleme sonuçları.

  Rapid tap tekil dokunuşlara düştüyse ya da süreç ölümü çalışamadıysa bu, `limitations` içinde yazılır.
  CLI özeti aynı satırları gösterir.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| `KEY` aksiyonuna `params.command` | Eski sürücü bilinmeyen komutu Enter tuşu sanar; anlamı da yanlış |
| `WAIT` aksiyonuna `params.command` | Desteklemeyen sürücüde komut sessizce "bekleme" olur; sonuçta iz kalmaz |
| HOME + öldürme + dönüş tek `BACKGROUND` aksiyonunda | Sıra doğrulaması sürücü içinde gizli kalır, adım adım replay ve kısmi başarısızlık raporu kaybolur |
| Döndürmeyi ayrı `ROTATE` aksiyonu olarak motordan zamanlamak | Ekran okuması + oturma beklemesi (~0,5–1 sn) 100–500 ms penceresini kaçırır |
| Dönüşü `am start`/monkey ile yapmak (birincil) | TDD-2 §10 son görevler yolunu ister; launcher intent yeni Activity başlatabilir; yalnızca yedek |
| Dönüş başarısını ön plan paketinden okumak | Son görevler başlatıcının içinde; geri yüklenen süreç ön plan sorgusundan önce çökebilir |

## Sonuçlar

- Şema değişiklikleri:
  - `ActionType.SYSTEM`; `Capability.MEMORY_PRESSURE` ve `PROCESS_KILL`; `CanaryOrigin` içine `stress`.
  - `StressSection`'a yeni alanlar: `rotate_after_tap_ms`, `rapid_back`, `rapid_back_probability`,
    `memory_pressure_probability`, `trim_memory_levels`, `process_death_probability`,
    `process_death_background_ms`. Ağırlık toplamı 1'i aşamaz.
  - `Report.stress`.
  - `SCHEMA_VERSION` ve `FINGERPRINT_VERSION` değişmez: yeni alanlar isteğe bağlıdır.
- Android sürücüsü `MEMORY_PRESSURE` yeteneğini her zaman bildirir. `PROCESS_KILL` yeteneği
  `platform.android.stress.process_death_restore` (varsayılan açık) ile bildirilir. Fake sürücü ikisini
  de destekler ve geri yüklemede `when.restore`, işlem sırasında döndürmede `when.rotate_after_tap` hata
  tetikleyicileri vardır.
- Son görevler yolu başlatıcıya bağlıdır: ekran ortasında görev kartı olmayan başlatıcılarda yedek yol
  (monkey) kullanılır ve rapora `launcher_fallback` olarak yazılır.
- `am send-trim-memory` uygulamanın davranışını değiştirebilir; bellek trendi oracle'ı ölçüm öncesi bunu
  hâlâ göndermez (TDD-2 §6.9). Yalnızca stres senaryosu gönderir.

## Ek (2026-12-24): formu kapanan süreç ölümü senaryosu

#70'in kabul koşusu (tohum 93) T16'yı kaçırdı. Hızlı dokunma senaryosunun kaydettiği not formu 1,5 saniye sonra kapattı;
o sırada süreç ölümü senaryosu metni yazmıştı. Süreç liste ekranında öldürüldü, taslağı geri yüklerken çöken form hiç
denenmedi.

Metin yazıldıktan sonra ekranda düzenlenebilir alan kalmadıysa senaryo arka plana almadan bırakılır ve forma dönülüp bir
kez baştan kurulur. Form uygulama arka plandayken de kapanabilir (#71, tohum 93): geri yüklenen ekranda alan yoksa senaryo
yine bir kez yinelenir. İkincisinde form yine kapanırsa yinelenmez.

## Ek (2026-12-24): uygulamadan çıkışların maliyeti

18 gerçek uygulama koşusunun (10.800 sn) 1.384 saniyesi uygulamadan çıkıp dönmekle geçti. İlk çıkışlar keşfin doğal
parçası; yinelenenlerin çoğu stres aşamasındaydı (253 sn, üç uygulamada toplanıyor). Üç kural eklendi:

- **Stres hedefi.** Hızlı dokunma ya da döndürme sırasında aynı pencerede 2 kez (çökme olmadan) uygulamadan çıkaran düğme
  bir daha hedef seçilmez. KeePassDX'te tek gönderim adayı dosya seçiciyi açıyordu: 135 saniyelik aşamanın 97 saniyesi.
  47 kayıtlı AegisTarget koşusunun hiçbirinde kural devreye girmiyor.
- **Kurtarma.** BACK'in döndürmediği, FOREGROUND'un döndürdüğü uygulamada (ana ekran) sonraki çıkışlarda BACK atlanır;
  FOREGROUND işe yaramazsa eski sıraya dönülür. Kayıtlarda 22.252 saniyenin 247'si; öğrenildikten sonra BACK'in
  işe yaradığı durum görülmedi.
- **Yol.** Aynı pencerenin başka hâlinden ödünç alınan ilk adım (ör. BACK) bu ekranda uygulamadan çıkardıysa yol sayılmaz.

## Ek (2026-12-24): art arda giriş cihazın kabuğunda

Hedef 50 ms iken gerçek uygulama koşularında dokunuş aralığı ortalama 271 ms, 100 ms hedefli "geri" aralığı ortanca
1 sn çıktı: uiautomator2 her girişten sonra bekliyor. Emülatörde 20 dokunuş, yol başına üçer kez ölçüldü:

| Yol | Android 11 | Android 12, 13, 14, 16 |
|---|---|---|
| uiautomator2 döngüsü | 263–281 ms | 271–354 ms |
| kabukta sıralı `input` | 547–575 ms | 73–115 ms |
| kabukta sıralı `cmd input` | 0 döner, **hiçbir dokunuş ulaşmaz** | 62–98 ms |
| kabukta `input … &` | 95–106 ms | 74–80 ms, Android 16'da 17/20 ulaşır (12 ve 13 ölçülmedi) |

Belirtilmeyen her yerde 20 dokunuşun 20'si ulaştı.

- Hızlı dokunma ve art arda "geri" Android 12'den başlayarak tek kabuk komutunda sıralı `cmd input` ile atılır. Android
  11'de uiautomator2 kalır. `&` kullanılmaz: kaybolan dokunuşu rapor bilemez.
- Başarılı giriş çıktı yazmaz; çıktı ya da hata kodu varsa giriş olmamış sayılır.
- Zaman damgası cihazın saatinden, giriş gerçekleştikten sonra yazılır. `achieved.count` gerçekleşen giriş sayısıdır.
- Kabuk hiç giriş yapamazsa uiautomator2 döngüsüne dönülür. Başlamış dizi u2 ile tamamlanmaz.
- Tek "geri" uiautomator2'de kalır. Kabukta Android 13 ve 14'te yaklaşık yarı sürüyor, ama ardından okunan ağaç 10
  denemenin hiçbirinde oturmuş yeni ekran değildi (uiautomator2'de 6 ve 3).
