# Ağ trafiği

AegisLocal uygulamanızın HTTP ve HTTPS trafiğini yakalar, kullandığı uç noktaların haritasını ve bir OpenAPI
belgesi çıkarır. Ağ bulgularının çoğu sonraki sürümde gelecek.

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
| akış yok | Uygulama ağ kullanmadı ya da proxy ayarını yok saydı (ör. Flutter) |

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
- Release build'de HTTPS içeriği görülemez; uygulamanın ağı yine çalışır.

Geliştirme sunucunuzun sertifikası kendi imzalıysa yapılandırmaya `network.upstream_insecure: true` yazın.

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
| `flows.mitm` | Ham kayıt; `mitmweb -r flows.mitm` ile açılır |
| `proxy.log` | Proxy'nin uyarı ve hataları |

> **`flows.mitm` maskelenmez:** gerçek parola ve token içerir, paylaşmayın. İstemiyorsanız yapılandırmada
> `network.record_offline_mock: false` yapın.

## Bilmeniz gerekenler

- `openapi.json` yalnızca görülen istekleri kapsar; API'nin tamamı değildir.
- Yoldaki değişken parçalar tanınır: `/notes/42` → `/notes/{id}`. Aynı yapıda yanıt veren beş ya da daha çok
  komşu yol da birleşir: `/users/ayse`, `/users/ali`… → `/users/{var}`.
- 5 MB'tan büyük yanıtlar ve canlı akışlar (SSE, video) uygulamaya ulaşır ama içeriği kaydedilmez.
- WebSocket iletileri kaydedilmez, yalnızca bağlantı görünür.
