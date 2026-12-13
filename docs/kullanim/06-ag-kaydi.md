# Ağ kaydı (`aegis net record`)

Proxy'den geçen HTTP ve HTTPS trafiğini kaydeder; sonunda uygulamanın kullandığı uç noktaların haritasını ve
bir OpenAPI belgesi çıkarır.

> Şimdilik proxy'yi uygulamaya siz tanıtıyorsunuz. Cihazın otomatik ayarlanması ve ağ bulguları sonraki
> sürümde gelecek.

```bash
uv sync --extra android --extra network        # mitmproxy'yi kurar (bir kez)
aegis net record                               # Ctrl+C'ye kadar kaydeder
aegis net record --duration 60 --port 9090
```

Komut proxy adresini ve CA dosyasının yolunu yazar. `--port` doluysa sıradaki boş port kullanılır. Proxy yalnızca
`127.0.0.1`'de dinler.

## HTTPS

HTTPS içeriğini görmek için istemcinin AegisLocal'ın CA'sına güvenmesi gerekir:
`~/.aegis/mitm-ca/mitmproxy-ca-cert.pem`. Bu CA'yı bilgisayarınızın sistem deposuna eklemeyin. Güvenmeyen
istemci için ekranda "TLS reddedildi" satırı çıkar.

Geliştirme sunucunuzun sertifikası kendi imzalıysa `--upstream-insecure` ekleyin. Verilmezse sunucu sertifikası
doğrulanır ve hata ekranda görünür.

## Çıktı

`reports/net_record_<zaman>/network/`:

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
