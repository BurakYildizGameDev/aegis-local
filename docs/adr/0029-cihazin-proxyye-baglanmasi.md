# 0029 — Cihazın proxy'ye bağlanması: trafiğin sahibi, yakalamanın doğrulanması, uygulamanın ağını koruma

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-13 |
| **Faz** | A-Faz 13 (A13.2) |
| **İlgili** | TDD-2 §6.3, §7; ADR 0002, ADR 0004, ADR 0007, ADR 0014, ADR 0015 |

## Bağlam

A13.1'de yazılan proxy bu parçada `aegis run`'a bağlanıyor. API 34 emülatöründe ölçülenler:

- `http_proxy` ayarı `127.0.0.1`'e giden istekleri de proxy'ye yönlendiriyor. Yerel backend kullanan uygulama için
  ek ayar (`adb reverse`) gerekmiyor, çünkü backend'e bilgisayardaki proxy bağlanıyor.
- Ayar küresel: cihaz boştayken de `www.google.com`, `android.googleapis.com`,
  `connectivitycheck.gstatic.com` istekleri geliyor ve bu servisler CA'yı reddediyor. `adb reverse` bağlantının
  hangi uygulamadan geldiğini taşımıyor.
- CA'ya güvenmeyen uygulamanın bütün HTTPS istekleri düşüyor: yakalama, uygulamanın ağını kesmiş oluyor.
- Proxy süreci ölürse cihaz kapalı bir porta yönlü kalıyor ve uygulama ağsız kalıyor.

## Karar

### Motor ve sürücü
- Motor yakalamayı `core.network.NetworkCapture` protokolüyle görür; `ProxyManager` bunu yapısal olarak karşılar
  (K9: motor `network`'ü import edemez). Proxy `SETUP`'tan önce başlar, cihaz proxy'den ayrıldıktan sonra kapanır.
- Proxy başlamazsa koşu ağsız sürer ve raporda yazılır. Desteklenmeyen ayar ya da eksik paket ise koşu başlamadan
  hata verir.
- `adb reverse` ve `http_proxy` guard'a yazılır (K5). Bağlantı yenilenince `adb reverse` yeniden kurulur.
- `BaseDriver.release_network()` eklendi (varsayılan: hiçbir şey yapmaz). Proxy ölünce motor bunu çağırır; cihaz
  doğrudan ağa döner ve koşu sürer.
- `aegis replay` ve `aegis minimize`, ağ yakalamalı koşuyu yine ağ yakalamayla oynatır.

### Trafiğin sahibi
Her akış ve TLS hatası bir sahibe bağlanır (`owner`):

| Sahip | Ölçüt | Sonuç |
|---|---|---|
| `app` | HTTPS'i çözülen akış (CA'ya yalnızca hedef uygulama güvenir), APK'da geçen ya da yerel ağdaki adres ve geri kalan her şey | Olay, bulgu, uç nokta haritası |
| `unknown` | Uygulama CA'ya güvendiğini gösterdikten sonra APK'da geçmeyen bir adresin reddi | Bulgu olmaz, raporda sınırlama olarak yazılır |
| `system` | Google'ın servis alan adları; adres APK'da geçmiyorsa | Yalnızca sayılır |
| `foreign_app` | İstek sırasında önde başka bir uygulama vardı (ör. tarayıcı) | Akış işaretli yazılır, TLS reddi bulgu olmaz |
| `tool` | `.invalid`: aracın yönlendirme denemeleri (ADR 0027) | Yalnızca sayılır |

Akışların hepsi `network/flows.jsonl`'da kalır.

`unknown` kabul koşusunda ortaya çıktı: cihazdaki başka bir süreç `ad.doubleclick.net`'i reddetti ve debug build'de
yanlış `NET-TLS-001` oluştu. Hiçbir alan adı listesi tam olamaz; bu yüzden karar kanıta bağlandı. Uygulamanın CA'ya
güvenip güvenmediği henüz belli değilken gelen ret, doğrulama penceresi dolana kadar bekletilir.

### Yakalamanın doğrulanması
- Durum: `verified`, `partial`, `rejected`, `http_only`, `no_traffic`. İlk çözülen HTTPS akışında ya da
  `network.verify_window_s` dolunca `technical/capture_check` yazılır; son durum `run_finished.network`'tedir.
- `NET-TLS-001` her adres için bir kez açılır. Sertifika uyarısı kesin kanıttır; el sıkışırken kopan bağlantı (ör. o
  anda durdurulan uygulama) ancak yinelenirse sayılır.

### Uygulamanın ağını koruma
- CA'yı reddeden adresin sonraki bağlantıları çözülmeden geçirilir. İçerik zaten görülemiyordu; uygulama ve sistem
  servisleri çalışmaya devam eder. Adrese daha önce güvenen bir istemci görüldüyse geçirilmez.
- Sunucu sertifikası varsayılan olarak doğrulanır. Doğrulanamazsa uygulama 502 alır ve raporda çözümü yazar:
  `network.upstream_insecure: true` (yeni ayar; kendi imzalı geliştirme sunucuları için).

### CA
- `aegis cert export --format android-res|pem|der`. `android-res`, `res` dizinine sertifikayı ve
  `debug-overrides` içeren yapılandırmayı yazar; var olan yapılandırmayı değiştirmez, eklenecek bloğu ekrana yazar.
- AegisTarget'ta CA makineye özel olduğu için depoya girmez. Dosya yoksa uygulama yine derlenir.

### Bütçe
- `NET_CHAOS` fazı artık yalnızca `network.chaos.enabled` iken plana girer. Yalnızca yakalama açıkken süresi diğer
  fazlara dağılır.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Sahibi cihazda `/proc/net/tcp` UID'sinden bulmak | `adb reverse` kaynak portu taşımıyor; kısa bağlantılar yoklamada kaçar |
| Sistem adreslerini baştan çözmeden geçirmek | Firebase gibi servisleri kullanan uygulamanın trafiği hiç görülmezdi |
| Proxy ölünce yeniden başlatmak | Aynı nedenle yine ölebilir; kaydın hangi aralıkta eksik olduğu belirsizleşir |
| Reddeden adresi kesmeye devam etmek | Release build koşunun tamamında ağsız kalır, sahte hatalar çıkardı |

## Sonuçlar

- Debug build + gömülü CA ile HTTPS içeriği ek işlem olmadan görülür.
- Sınırlama: CA'ya güvenmeyen uygulama yalnızca Google adresleri kullanıyorsa ve statik analiz bu adresleri
  bulamadıysa ret "sistem" sayılır; rapor `akış yok` der.
- Sınırlama: debug build'de yalnızca bazı adreslerde yapılan sabitleme, adres APK'da bulunamazsa
  (`static.depth: manifest` kod dizelerine bakmaz) bulgu değil, sınırlama olarak görünür.
- Sınırlama: geçirilen adresin içeriği koşunun kalanında hiç denenmez.
- `wireguard`, `system_store_root` ve `apex_inject` A13.4'tedir; seçilirse koşu başlamaz.

## Ek (2026-12-25): internet izni olmayan uygulama

Kör oyun turunda (koşu 51681437425) internet izni istemeyen oyunlara `c.tenor.com` ve `www.youtube.com` gibi adreslerin reddi
yazıldı. Proxy ayarı cihazın tamamı için geçerli olduğundan bunlar başka süreçlerindi. Artık `AppInfo.network_access` alanı
(Android: `INTERNET` izni) `false` ise gelen trafiğin hiçbiri uygulamaya yazılmaz. Bilinmiyorsa (`null`) eski kurallar geçerlidir.
