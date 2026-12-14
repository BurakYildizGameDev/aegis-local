# 0032 — Proxy ayarını yok sayan uygulamalar: WireGuard tüneli

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-13 |
| **Faz** | A-Faz 13 (A13.4) |
| **İlgili** | TDD-2 §7.2; ADR 0007, ADR 0029 |

## Bağlam

Bazı ağ yığınları (ör. Flutter) Android'in proxy ayarını okumaz; `system_proxy` bu uygulamaların hiçbir isteğini
görmez. mitmproxy'nin WireGuard modu ve resmî Android istemcisiyle API 34'te ölçülenler:

- `IncludedApplications` ile tünele yalnızca seçilen uygulama giriyor; cihazın geri kalanı etkilenmiyor.
- Tünel uygulamayı uid'siyle tutuyor. Yeniden kurulumda uid değişiyor (10284 → 10286), açık tünel eskisinde kalıyor
  ve uygulama sessizce kapsam dışına çıkıyor.
- İstemci, tünel açıkken durdurulduysa bir sonraki açılışta tüneli kendisi açıyor. Anahtara dokunmak o zaman tüneli
  kapatıyor.
- VPN izin penceresi geri tuşunu yok sayıyor ve istemci durdurulunca da ekranda kalıyor.
- `127.0.0.1` cihazın kendisidir, tünelden geçmez. Emülatörde bilgisayara `10.0.2.2` ile ulaşılır.

## Karar

### Bilgisayar
- Proxy süreci iki kapıyı birden dinler: HTTP proxy (sağlık denetimi bunu kullanır) ve WireGuard (UDP
  `network.wireguard_port`, varsayılan 51820). İkisi de yalnızca `127.0.0.1`'dedir.
- UDP portu doluysa başka porta geçilmez: port cihazdaki yapılandırmada yazılıdır. Proxy başlamaz, nedeni yazılır.
- Anahtarlar CA dizininde durur ve değişmez; kullanıcı tüneli cihaza bir kez ekler. Yapılandırma özel anahtar
  içerdiği için varsayılan olarak ekrana yazılmaz ve `~/.aegis/wireguard/` altında durur.
- Emülatörün `10.0.2.2` adresi proxy'de bu bilgisayara çevrilir. Bu, `system_proxy` modunda da geçerlidir: o adresi
  kullanan uygulamanın istekleri A13.2'den beri zaman aşımına düşüyordu.

### Cihaz
- İstemci resmî WireGuard uygulamasıdır. Araç onu indirmez ve kurmaz; `aegis net wireguard` yapılandırmayı yazar ve
  adımları gösterir. VPN iznini kullanıcı verir: araç izin penceresini yalnızca iptal eder.
- Tüneli her koşuda araç açar; yeniden kurulumdan sonra yeniler. Anahtarın durumunu okumadan dokunmaz.
- Tünelin yalnızca hedef uygulamayı kapsadığı `dumpsys connectivity` ile doğrulanır. Kapsam genişse koşu başlamaz.
  Bu sayede tünelden gelen her akış ve her ret hedef uygulamanın sayılır; ADR 0029'daki ayrım gerekmez.
- Cihazda başka bir VPN açıksa ona dokunulmaz, koşu hata verir.
- Guard'a `vpn` girdisi eklendi. Geri alma istemciyi durdurur; `release_network()` da bunu yapar.

## Alternatifler

| Seçenek | Neden reddedildi |
|---|---|
| Root'lu cihazda `iptables` yönlendirmesi | Root ister, hedef adres bilgisi kaybolur, sürümden sürüme değişir |
| Yapılandırmayı root'la istemcinin dizinine yazmak | Başka bir uygulamanın iç dosya düzenine bağımlılık |
| VPN iznini `appops` ile vermek | Çalışıyor, ama kullanıcının vereceği bir izni sessizce vermek olurdu |

## Sonuçlar

- API 30, 34 ve 36 emülatörlerinde cihaz testiyle doğrulandı. `dumpsys connectivity` çıktısı sürüme göre değişiyor
  (API 30: `Uid: 10173`, API 34: `Uids: <{10303-10303, …}>`); ikisi de okunur.
- Yalnızca emülatör. Telefonda tünelin bilgisayara ulaşması için proxy'nin yerel ağı dinlemesi gerekirdi.
- HTTPS için uygulamanın proxy CA'sına güvenmesi yine gerekir (`debug_overrides` ya da ADR 0031).
- `127.0.0.1` kullanan uygulamalar bu modda görünmez; `system_proxy` görür.
- HTTP dışı protokoller kayda geçmez.
- İstemci elle açılırsa son tüneli geri açabilir; proxy çalışmıyorken uygulama ağsız kalır.
