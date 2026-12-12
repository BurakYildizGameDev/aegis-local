# 0028 — Servis, receiver ve provider denemeleri; statik ve dinamik bulguların bağlanması

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-12 |
| **Faz** | A-Faz 12 (A12.3) |
| **İlgili** | TDD-2 §8.2, §9.2, §9.3, §11; ADR 0003, ADR 0025, ADR 0026, ADR 0027 |

## Bağlam

A12.3 bileşen fazına ekranı olmayan bileşenleri ekliyor. API 34'te ölçülenler:

- Hedef arka plandayken `am startservice` reddediliyor (`app is in background uid null`). Ön plandaki bir
  saldırgan uygulamanın aynı isteği kabul edilir; yani kısıt gerçek riski değil, kabuktan çağırmayı engelliyor.
- `am start-foreground-service`, `startForeground()` çağırmayan her servisi sistemin öldürmesine yol açıyor
  (`ForegroundServiceDidNotStartInTimeException`). Çökmeyi araç üretmiş oluyor.
- Çöken servisi sistem 1 sn sonra yeniden başlatıyor ve aynı çökme bir sonraki vakaya karışıyor.
- `am broadcast`, receiver bitince dönüyor; olmayan receiver için hata vermiyor.
- `content` komutu ~1 sn sürüyor. Provider'ın istisnası çağırana dönüyor, uygulama çökmüyor.

## Karar

### Servis ve receiver
- Servisten önce hedef uygulama 10 sn'lik geçici izin listesine alınır
  (`cmd deviceidle tempwhitelist -d 10000`): ön plandaki çağıranın durumunu taklit eder. Süre dolunca kendiliğinden
  düşer, kalıcı cihaz ayarı değildir; bu yüzden guard'a girmez. `start-foreground-service` kullanılmaz.
- Her servis denemesinden sonra uygulama süreci `am force-stop` ile kapatılır; yeniden başlatma da biter. Bu
  adım vaka sayılmaz. Önce `am stopservice` denendi: 1 sn'lik yarışı bazen kaybediyor, yeniden başlayan süreç
  çökerken ardından gönderilen yayın kayboluyordu (üç kabul koşusundan birinde X06 bu yüzden kaçtı).
- Bekleme 800 ms ile sınırlıdır (yeniden başlatma 1 sn'de). Sistem yine de yetişirse aynı denemenin ikinci
  çökmesi olayda `ignored: service_restart` ile işaretlenir, bulgunun tekrar sayısını artırmaz.
- `am_kill` kaydının nedeni `stop <paket> …` ise ölüm aracındır. Kapatılan süreç `pidof`'ta görünmeyecek kadar
  yeni olabilir; PID'i önceden işaretlenemediği için araç onu 2,5 sn boyunca olası bir çökme sanıyordu.
- Ekran okunmaz ve BACK gönderilmez. İstisna: vaka çöktüyse ya da sonuçsuz kaldıysa ekran bir kez okunur.
  Üst üste çökmede sistem diyalog açar ve çöken süreci diyalog kapanana kadar donuk tutar; kapatılmazsa
  sonraki yayın o sürece gidip 15 sn zaman aşımına uğrar (cihazda görüldü).
- **Ayıklama:** bileşen fazında çökmenin nedeni `BackgroundServiceStartNotAllowedException`,
  `ForegroundServiceStartNotAllowedException` ya da (API 26–30) `IllegalStateException: Not allowed to start
  service Intent` ise bulgu üretilmez, sayısı rapora sınırlama olarak yazılır. Uygulamayı arka planda tutan
  araçtır. Kural yalnızca bileşen fazında geçerlidir: keşif ya da streste görülürse kullanıcı da görür, bulgudur.
- Receiver'ın filtre aksiyonları ayrı vaka grubudur. Sistem yayınları (ör. `BOOT_COMPLETED`) uygulamalara
  yasaktır; reddedilmeleri receiver'ın diğer vakalarını kapatmaz.

### Provider (`CMP-PROV-001`)
- Yalnızca okuma yapılır: `content query` ve `content read`. Ekleme, silme ve güncelleme denenmez.
- Üç kanıt; her biri ayrı bulgudur (parmak izi `bileşen|kanal`), güven CONFIRMED:
  - `data`: sorgu satır döndürdü (CWE-926).
  - `sql`: `--projection "* FROM sqlite_master --"` veritabanı şemasını döndürdü (CWE-89). Karar dört sütun
    adının birlikte görülmesine bakar. `--where` hataları kanıt sayılmaz: koşulu çağıranın vermesi normaldir.
  - `file`: `..%2F` ile `/system/etc/hosts` okundu (CWE-22). Dosya her cihazda vardır ve gizli değildir.
- **Rapora veri yazılmaz:** sürücü yalnızca satır sayısını, sütun adlarını ve işaretin bulunduğunu döndürür.
- Kanıtın tanımı tek yerdedir (`core/provider_probe.py`); oracle bulgu için, fuzzer kalan vakaları atlamak
  için aynısını kullanır.
- `static.depth: full` ise `UriMatcher.addURI` yolları (`ComponentHint.provider_paths`) önce denenir.

### Bağlama
- `FindingCandidate.link_key` (`component|<sınıf>`) ve `Finding.linked`. Statik bileşen bulguları ile dinamik
  bulgular **ayrı kalır** ama birbirine bağlanır: biri nedeni, diğeri kanıtı anlatır.
- Olaya yalnızca sonradan bulunanın bağı yazılır; rapor üretici tersini kendisi kurar.
- `STATIC-AND-007` zaten CONFIRMED/high olduğu için ayrıca güven yükseltme gerekmedi.

### Süre
- Bir çökmenin maliyeti ~4 sn'den ~2 sn'ye indi: çökmesi yayımlanmış sürecin ölüm kaydı artık eşleşme için
  2,5 sn bekletilmiyor. Bu, koşunun bütün fazlarını etkiler.
- Maliyet tür başına ölçülür; sığmayan vaka atlanır ve kalan süreye daha kısa bir tür sığabilir. Faz sonundaki
  yeniden başlatmaya 2,8 sn ayrılır (ölçülen: 2,0–2,7 sn); ilk başlatma 1,6 sn'den uzun sürdüyse o süre + 1,2 sn.
  Önce ilk başlatmaya sabit pay ekleniyordu: soğuk cihazda gereğinden çok süre ayırıp son vakaları düşürüyordu.
- Salt okunur cihaz sorguları (`AdbClient.query`: `pidof`, `settings get`, `dumpsys`, `getprop`…) 3 sn'de
  dönmezse bir kez yinelenir. Emülatörde arada bir tek komut takılıyor: bir koşuda 10 sn'ye ve kalan vakalara,
  bir replay'de bütün denemeye mal oldu. Durum değiştiren komutlar yinelenmez.
- Temel vakaların sırası: önce her bileşene bir vaka (ekranlar, provider, servis, receiver), sonra deep link,
  SQL, dosya ve filtre vakaları, en son deep link'i olan activity'lerin boş başlatması. Receiver'lar tümüyle
  sonda iken yavaş koşularda hiç denenmeden kalıyordu (X06).

## Sonuçlar

- Rapor: `report.components` ve HTML'de "Bileşen fazı" tablosu (bileşen, tür, vaka, çökme).
- AegisTarget 0.0.7: X04 (T11'in arayüzden tetiklenen eşi; birleştirme cihazda sınanıyor), X05 servis, X06
  receiver, X07 SQL, X08 dosya, X09 veri; `RefreshReceiver` negatif kontrol. X03 sayfayı 2 sn gecikmeyle yükler:
  yavaş WebView beklemesi her koşuda sınanır.
- Servise bağlanma (`bindService`), Parcelable extra'lar ve izinle korunan bileşenler denenmez.
- Android 12 ve sonrasında arka planda servis başlatan receiver'lar gerçek hayatta da çökebilir. Yol haritası
  bunu sistem davranışı saydığı için bulgu değil, sınırlama satırı olarak görünür.
- Şema: `report.schema.json` — `Report.components`, `Finding.linked` (varsayılanları boş, geriye uyumlu).
