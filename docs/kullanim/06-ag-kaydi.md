# Ağ trafiği

AegisLocal uygulamanızın HTTP ve HTTPS trafiğini yakalar, kullandığı uç noktaların haritasını ve bir OpenAPI
belgesi çıkarır ve trafikte güvenlik hatası arar.

```bash
uv sync --extra android --extra network        # mitmproxy'yi kurar (bir kez)
```

## Koşu sırasında yakalama

```bash
aegis run --platform android --artifact app-debug.apk --enable-proxy
```

Araç cihazın proxy ayarını kendisi yapar ve koşu sonunda geri alır. Koşu zorla kapatılırsa cihaz internetsiz
kalabilir: `aegis doctor --restore <koşu_dizini>` düzeltir.

Koşu sonunda ve raporun başında HTTPS yakalamanın durumu yazar:

| Durum | Anlamı |
|---|---|
| doğrulandı | HTTPS içeriği görülüyor |
| kısmen | Bazı adresler CA'yı reddetti (ör. sertifika sabitleme) |
| reddedildi | Uygulama CA'ya güvenmiyor; içerik yok (`NET-TLS-001`) |
| yalnızca düz HTTP görüldü | HTTPS isteği olmadı |
| akış yok | Uygulama ağ kullanmadı ya da proxy ayarını yok saydı (ör. Flutter; aşağıda WireGuard) |

Bilgisayarınızdaki geliştirme sunucusuna uygulamadan `127.0.0.1` ya da emülatörde `10.0.2.2` ile ulaşabilirsiniz;
ikisi de yakalanır.

Google servislerinin trafiği uygulamanızın sayılmaz. Araç bir bağlantının uygulamanızdan mı yoksa cihazdaki başka
bir süreçten mi geldiğini ayırt edemezse bunu raporun sınırlamalarında yazar.

### HTTPS için CA'yı debug build'e ekleyin

Android uygulamaları varsayılan olarak yalnızca sistem CA'larına güvenir. Debug build'inize bir kez ekleyin:

```bash
aegis cert export --format android-res --out app/src/debug/res
```

Komut `raw/aegis_debug_ca.pem` ve `xml/network_security_config.xml` dosyalarını yazar. Yapılandırma dosyanız zaten
varsa dokunmaz, eklemeniz gereken bloğu gösterir. Sonra `app/src/debug/AndroidManifest.xml` içine ekleyin:

```xml
<application android:networkSecurityConfig="@xml/network_security_config" />
```

- Dosyaları yalnızca **debug** source set'ine koyun. Release build `debug-overrides`'ı yok sayar.
- Sertifika bilgisayarınıza özeldir: depoya eklemeyin (`.gitignore`), başka bilgisayarda yeniden üretin.
- Release build'de HTTPS içeriği görülemez (root'lu emülatörde görülebilir, aşağıda); uygulamanın ağı yine çalışır.

Uygulama gerçek bir sunucuyla konuşuyorsa araç, bastığı düğmelerle orada kayıt oluşturabilir (form, geri bildirim,
sipariş). Bunu önlemek için `network.read_only: true` yazın: internete yalnız GET, HEAD ve OPTIONS istekleri çıkar.
Diğerleri ve WebSocket proxy'de 403 ile yanıtlanır, 1 MB'tan büyük gönderim kesilir. Proxy CA'sını reddeden
uygulamanın bağlantısı da geçirilmez, çünkü içi görülemez. Yerel sunucular etkilenmez.

İki şeyi durduramaz: proxy ayarını yok sayan uygulamaların (ör. Flutter) trafiği ve GET isteğiyle kayıt oluşturan sunucular.

Geliştirme sunucunuzun sertifikası kendi imzalıysa yapılandırmaya `network.upstream_insecure: true` yazın.

### Release build'in HTTPS'i (root'lu emülatör)

Uygulamayı değiştirmeden HTTPS içeriğini görmek için yapılandırma dosyanıza yazın:

```yaml
network:
  ca_strategy: system_store_root
```

Araç proxy CA'sını koşu boyunca yalnızca sizin uygulamanıza sistem CA'sı gibi gösterir; öteki uygulamalar ve sistem
bölümü değişmez, koşu bitince iz kalmaz.

- "Google APIs" emülatör imajı gerekir. Google Play imajlarında ve telefonlarda root olmadığı için çalışmaz.
- Sertifika sabitleyen ya da kendi CA listesini kullanan uygulamada işe yaramaz.

### Proxy ayarını yok sayan uygulamalar (WireGuard)

Bazı uygulamalar (ör. Flutter) Android'in proxy ayarını kullanmaz ve raporda "akış yok" yazar. Bu uygulamalar için
trafiği WireGuard tüneliyle yakalayın. Yalnızca emülatörde çalışır.

Bir kez hazırlayın:

```bash
aegis net wireguard --app app-debug.apk
```

Komut tünel yapılandırmasını `~/.aegis/wireguard/` altına yazar ve emülatörde yapılacak adımları gösterir: resmî
WireGuard uygulamasını kurmak, dosyayı eklemek ve tüneli bir kez açıp VPN iznini vermek. Sonra yapılandırma
dosyanıza yazın:

```yaml
network:
  mode: wireguard
```

`aegis run --enable-proxy` tüneli kendisi açar ve koşu bitince kapatır.

- Tünele yalnızca hedef uygulama girer. Her uygulama için komutu bir kez çalıştırın.
- HTTPS içeriği için uygulamanın CA'ya güvenmesi yine gerekir: `aegis cert export` ya da `system_store_root`.
- Sunucunuza `10.0.2.2` ile bağlanın. `127.0.0.1` cihazın kendisidir ve tünelden geçmez.
- Yapılandırma dosyası özel anahtar içerir; depoya eklemeyin.
- WireGuard uygulamasını elle açarsanız son tüneli kendiliğinden açabilir. Proxy çalışmıyorken uygulamanız ağsız
  kalır; tüneli uygulamadan kapatın.

## Bulgular

| Kural | Ne demek | Ne yapmalı |
|---|---|---|
| `NET-CLEAR-002` (kritik) | Parola, token ya da oturum çerezi şifresiz HTTP ile gidiyor | HTTPS kullanın. Yerel sunucuda da açılır: yayın sürümünün HTTPS kullandığını doğrulayın |
| `NET-CLEAR-001` | Yerel olmayan bir adrese şifresiz istek | HTTPS kullanın |
| `NET-DUP-001` | Düğmeye hızlı dokununca aynı istek birden çok kez gidiyor | İlk dokunuşta düğmeyi kapatın, sunucuda `Idempotency-Key` kullanın |
| `NET-5XX-002` | Sunucunun hata yanıtında SQL hatası ya da stack trace var | Ayrıntıyı yanıta yazmayın; sorgularda parametre kullanın |
| `NET-5XX-001` | Beklenmeyen girdi sunucuda hataya yol açtı | Geçersiz girdiyi 4xx ile reddedin |
| `NET-REFL-001` | Girdi HTML yanıtına kodlanmadan yazılıyor (XSS olasılığı) | HTML'e yazarken kodlayın |
| `PRIV-3P-001` | Forma girilen değer üçüncü taraf bir adrese gidiyor | Kullanıcı girdisini analitik olaylarına eklemeyin |
| `NET-TLS-001` | Uygulama CA'ya güvenmiyor; HTTPS içeriği görülemedi | CA'yı debug build'e ekleyin ya da root'lu emülatörde `system_store_root` kullanın (yukarıda) |

Bulgu kartında isteğin maskeli özeti ve onu tetikleyen aksiyonlar bulunur.

Araç, kendi sunucularınızı kapsam dosyasından öğrenir. `config/scope.example.yaml` dosyasını `config/scope.yaml`
olarak kopyalayıp `network.allowed_hosts` listesine yazın; listede olmayan adresler üçüncü taraf sayılır. Dosya
yoksa `PRIV-3P-001` yalnızca bilinen analitik, reklam ve hata izleme adreslerinde aranır.

## Yalnızca kayıt (`aegis net record`)

Uygulamayı kendiniz kullanırken ya da cihaz olmadan kayıt almak için:

```bash
aegis net record                               # Ctrl+C'ye kadar kaydeder
aegis net record --duration 60 --port 9090
```

Bu komutta proxy'yi istemciye siz tanıtırsınız; komut adresi ve CA dosyasının yolunu yazar. `--port` doluysa sıradaki
boş port kullanılır. Proxy yalnızca `127.0.0.1`'de dinler. CA'yı bilgisayarınızın sistem deposuna eklemeyin. Kendi
imzalı sunucu için `--upstream-insecure` ekleyin.

## Çıktı

Koşu dizininin `network/` klasöründe:

| Dosya | İçerik |
|---|---|
| `flows.jsonl` | Her istek için bir satır: yöntem, yol, durum, başlıklar ve gövdenin ilk 4 KB'ı (maskeli) |
| `endpoint_map.json` | Uç noktalar: çağrı sayısı, durum kodları, sorgu anahtarları, ortalama süre |
| `openapi.json` | Gözlenen trafikten çıkarılan OpenAPI 3.1 belgesi |
| `sessions.json` | Görülen kimlik bilgilerinin adları ve maskeli özetleri |
| `flows.mitm` | Ham kayıt; `mitmweb -r flows.mitm` ile açılır. 200 MB'ta bölünür (`flows.1.mitm`…), en eskiler silinir |
| `proxy.log` | Proxy'nin uyarı ve hataları |

> **`flows.mitm` maskelenmez:** gerçek parola ve token içerir, paylaşmayın. İstemiyorsanız yapılandırmada
> `network.record_offline_mock: false` yapın.

## Bilmeniz gerekenler

- `openapi.json` yalnızca görülen istekleri kapsar; API'nin tamamı değildir.
- Yoldaki değişken parçalar tanınır: `/notes/42` → `/notes/{id}`. Aynı yapıda yanıt veren beş ya da daha çok
  komşu yol da birleşir: `/users/ayse`, `/users/ali`… → `/users/{var}`.
- 5 MB'tan büyük yanıtlar ve canlı akışlar (SSE, video) uygulamaya ulaşır ama içeriği kaydedilmez.
- WebSocket iletileri kaydedilmez, yalnızca bağlantı görünür.
