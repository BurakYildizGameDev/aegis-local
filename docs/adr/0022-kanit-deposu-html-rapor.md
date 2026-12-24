# 0022 — Kanıt deposu, log penceresi ve HTML rapor

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-11 |
| **Faz** | A-Faz 9 (v0.1) |
| **İlgili** | TDD-1 §16 (kanıt, rapor); TDD-2 §13; ADR 0002, ADR 0003, ADR 0004, ADR 0010, ADR 0018 |

## Bağlam

A8'e kadar oracle'lar bulgularla birlikte kanıt istiyordu (`screenshot_now`, `ui_tree_now`,
`log_window:-5s:+2s`), ama bu istekleri karşılayan bir şey yoktu ve rapor yalnızca JSON'du. A9'da
paylaşılabilir, kanıtlı bir rapor hedefleniyor. Sözleşmeye dokunan sorular:

1. Kanıt bulguya nasıl bağlanmalı? `finding` olayı bulgu oluştuğu anda yazılır, ama log penceresinin
   "+2 sn" kısmı henüz yaşanmamıştır. Rapor ise yalnızca olaylardan türemelidir (ADR 0003).
2. Log penceresi için satırlar nereden gelmeli? Android sürücüsü `main` akışını okuyucu thread'de
   süzüyor; kuyruğa yalnızca çökme/ANR/canary satırları giriyor. Uygulamanın kendi satırları hiç motora
   ulaşmıyor.
3. Ekran görüntüsü her aksiyonda alınırsa Android'de aksiyon başına 150–400 ms kaybedilir ve disk dolar.
4. Rapor dışarıya bağlanmamalı ve fuzz payload'ları (XSS dahil) HTML'de çalışmamalı.

## Karar

- **Kanıt ayrı bir olaydır:** yeni `evidence` olay türü, alanları `finding_id` ve `ref` (`EvidenceRef`).
  - Kanıt bulgu oluştuğu anda ya da (log penceresinde) gecikmeli olarak eklenebilir.
  - Rapor üretici bu olayları bulguların `evidence` listesine birleştirir.
  - `finding` olayının biçimi değişmez.
  - Kalıcı olmayan halka tampon ekran görüntüleri olay yazmaz: bir bulguya bağlanmadıkça rapora girmez.
- **Kanıt deposu** (`evidence/store.py`):
  - Dosya adı içeriğin sha256'sından gelir: aynı içerik bir kez yazılır ve aynı `evidence_id`'yi alır.
    Yollar koşu dizinine göreli ve `/` ayraçlıdır.
  - Kalıcı olmayan ekran görüntülerinden yalnızca son `ring_size` tanesi diskte tutulur. `pin` ile
    işaretlenen kanıt kalıcı olur.
  - Toplam boyut `max_mb`'ı aşarsa en eski kalıcı olmayan dosyalar silinir; kalıcılar korunur. Kota
    aşımı rapora sınırlama olarak yazılır.
- **Toplayıcı motorda** (`engine/evidence_collector.py`). Yalnızca koşu dizini varken çalışır; birim
  testlerinde kapalıdır.
  - Ekran görüntüsü yeni ekranda ve her `screenshot_every_n_actions` aksiyonda halka tampona alınır;
    bulgu anında ise kalıcı olarak alınır.
  - `screenshot_now` isteğinde halka tampondaki önceki `pin_preceding` görüntü de kalıcılaştırılır;
    bulgudan hemen önceki ekranlar da kanıt olur.
  - `ui_tree_now`: motorun gördüğü ekranın JSON'u yazılır, sırlar maskelenir. Ham UI Automator XML'i
    yazılmaz; ekran soyutlaması ve oracle'lar da bu modeli görür.
  - Cihaz olayında ham blok (stack trace, tombstone, ANR kaydı, eşleşen log satırı) varsa her zaman
    ayrı bir dosyaya yazılır.
  - Depolama bulgusunda, sürücünün maskeli alıntılarıyla eşleşmeler yazılır.
  - `log_window:-Xs:+Ys` bekletilir: olay zamanından Y sn sonra ya da koşu sonunda kesilir.
- **Log satırları sürücüden gelir:** yeni metot `BaseDriver.drain_log_lines() -> list[AppLogLine]`.
  - Varsayılanı boş listedir; mevcut sürücüler bozulmaz.
  - Android: `LogcatHub`, süzgeçten ÖNCEKİ `main/system` satırlarını sınırlı bir tamponda tutar
    (20.000 satır). Sürücü bunlardan yalnızca hedef paketin bilinen PID'lerine ait olanları host
    saatine çevirir.
  - Motor satırları **maskeleyerek** `LogBuffer`'a koyar (son `log_buffer_s` sn). T07 gibi parolayı
    loglayan uygulamada da kanıt dosyasına sır yazılmaz.
- **HTML rapor** (`reporting/html_report.py`, `templates/report.html.j2`, Jinja2 autoescape):
  - Tek dosyadır: CSS/JS satır içi. `Content-Security-Policy: default-src 'none'; img-src data:`
    olduğundan rapor dış bir kaynak yükleyemez ve çevrimdışı açılır.
  - Ekran görüntüleri 270 px JPEG önizleme olarak gömülür (Pillow varsa); tam boyutları `evidence/`
    altındaki göreli bağlantıdadır.
  - Bölümler: yönetici özeti, sınırlamalar, filtrelenebilir ve gruplanabilir (kategori/MASVS) bulgu
    kartları, stres, keşif haritası (SVG, kökten katmanlı), bellek/CPU (SVG), koşu bilgileri.
  - Koyu/açık tema ve `@media print` desteği vardır.
  - Veriler betiğe gömülmez: yalnızca kaçırılmış `data-*` öznitelikleri kullanılır.
- **`aegis report <koşu dizini> [--format html,json]`** raporu olaylardan yeniden üretir.
  `aegis run` artık `report.html`'i de yazar.
- **Otomatik sınırlamalar:**
  - ağ kapalı (önceden vardı);
  - uygulama depolaması okunamadı (debuggable olmayan APK);
  - UI ağacı okunamayan ekran sayısı;
  - kanıt kotası aşıldı;
  - rapid tap hedef aralığı tutturulamadı (A8);
  - log akışı koptu (önceden vardı).

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Kanıtı `finding` olayının içine yazmak | "+2 sn" log penceresi bulgu anında yoktur; olay sonradan değiştirilemez |
| Log penceresini bulgu anında `logcat -d -t` ile cihazdan çekmek | Bulgu anında motor bloklanır; "+2 sn" için yine bekleme gerekir; satırlar maskelenmeden diske düşer |
| Bütün `main` satırlarını kuyruğa almak | Sistem genelinde saniyede binlerce satır; olay birleştirici her satırı ayrıştırır |
| Ham UI Automator XML'ini kanıt olarak yazmak | Platforma özgüdür ve maskelenmesi zordur (parola alanı metni) |
| CDN'den grafik/çizim kütüphanesi | Çevrimdışı açılma ve "dış istek yok" kabulüyle çelişir |
| Ekran görüntülerini tam boyut base64 gömmek | 30 dk koşuda rapor onlarca MB olur; tam boyut zaten `evidence/` altında |

## Sonuçlar

- Şema değişiklikleri: `EVENT_KINDS`'e `evidence`; `AppLogLine` modeli; `EvidenceSection`'a `enabled`,
  `screenshot_every_n_actions`, `pin_preceding`, `log_buffer_s`, `max_log_window_lines`;
  `run_started.data.capabilities`. `SCHEMA_VERSION` ve `FINGERPRINT_VERSION` değişmez: yeni alanlar
  isteğe bağlıdır, eski olay dosyalarından rapor üretilebilir.
- Aynı tohumla `events.jsonl` yine bayt bayt aynıdır. Kanıt yolları içerik adreslidir, kimlikler
  sıralıdır ve kanıt alma zamanı motor saatinden gelir.
- Pillow yoksa ekran görüntüsü önizlemesi yalnızca küçük PNG'ler için gömülür, siyah ekran (FLAG_SECURE)
  tespiti de yapılmaz.
- SARIF ve JUnit çıktıları bu fazın kapsamı dışındadır (TDD-1 §16.4); sonraki bir fazda gelecek.

## Ek (2026-12-24): aynı içeriğin görüntüsü yeniden çekilmez

20 gerçek uygulama koşusunda (12.091 sn) ekran görüntüleri sürenin %11'ini aldı. Çekimlerin yarısından fazlası UI ağacı
birebir aynı bir ekranın yeniden görülmesiydi; durum çubuğundaki saat değiştiği için içerik adresli depo bunları
ayrı dosya sayıyordu. Artık içeriği aynı ekranın görüntüsü diskteyse çekilmez, tamponun sonuna alınır. Raporda önceki
ekran olarak gösterilen görüntü bu yüzden daha erken çekilmiş olabilir (`captured_at` gerçek çekim zamanıdır). Bulgu
anındaki görüntü, ağacı okunamayan ekranlar ve aynı ekranda kalınırken yapılan düzenli çekim değişmedi.
