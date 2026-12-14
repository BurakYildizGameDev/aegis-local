# 0007 — mitmproxy ayrı süreçte; akış kaydı, uç nokta haritası ve şema çıkarımı

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-13 |
| **Faz** | A-Faz 13 (A13.1) |
| **İlgili** | TDD-1 §14.1–14.2, §19; TDD-2 §7; ADR 0003, ADR 0004, ADR 0010, ADR 0015, ADR 0017 |

## Bağlam

Ağ trafiği mitmproxy ile yakalanıyor. mitmproxy kendi asyncio döngüsünü yönetir, ana döngü ise tek thread'dir
(ADR 0004). Proxy'nin çökmesi koşuyu, koşunun uzun bir adımı da uygulamanın trafiğini durdurmamalı. Akışlar
gerçek parola ve token içerir; rapora giden hiçbir dosyada bunlar görünmemeli.

A13 tek PR için büyük olduğundan dörde bölündü (yol haritasında yazılı). Bu ADR cihaz gerektirmeyen çekirdeği
(A13.1) kapsar; kaos (A14) aynı eklenti sürecine eklenecek.

## Karar

### Süreç
- mitmproxy `multiprocessing` ile ayrı süreçte çalışır ve yalnızca orada import edilir. Başlatma yöntemi her
  platformda `spawn`'dır (Windows'ta tek seçenek, Linux'ta `fork` asyncio ile güvenli değil).
- İletişim iki tek yönlü **boruyla** yapılır. `multiprocessing.Queue` kullanılmaz: süreç yazarken öldürülürse
  kuyruğun kilidi bozulup ana süreci bekletebilir; boruda ise ana süreç `EOF` alır.
- Alt süreç boruya ayrı bir thread'den yazar. Ana süreç uzun süre okumasa da uygulamanın trafiği akar.
- Kontrol borusunun kapanması ana sürecin öldüğü anlamına gelir; proxy kendini kapatır. Ana süreç
  `kill` ile öldürülse bile portu tutan sahipsiz proxy kalmaz.
- Port doluysa sıradaki denenir. Boşluk hem dinleyerek hem bağlanarak sınanır: Windows, `0.0.0.0`'da dinlenen
  portu `127.0.0.1`'de yeniden açmaya izin verir ve başka bir programın trafiği bize gelirdi.
- "Hazır" demek için üç koşul aranır: port dinleniyor, eklentiler hatasız açıldı, sağlık isteği koşuya özel
  rastgele değeri döndürdü (portta yanıt veren gerçekten bizim proxy'miz).
- Kapanış merdiveni: düzgün kapatma → 5 sn sonra `terminate` → 10 sn sonra `kill`.
- Proxy ölürse `technical/proxy_died` bir kez yazılır, koşu sürer. Rapor "Ağ yakalama kesildi (t=…)" der.
- CA, kullanıcının `~/.mitmproxy`'sinden ayrı olarak `~/.aegis/mitm-ca/` altındadır.

### Kayıt
- Alt süreç her akışı `network/flows.jsonl`'a (maskeli özet) ve `network/flows.mitm`'e (ham) yazar. Özet aynı anda
  ana sürece gider ve `network_flow` olayı olur. Zaman damgaları olay günlüğüyle aynı eksendedir.
- `FlowSummary` çekirdektedir (ADR 0015). TDD-1 §14.2'den farkları:
  - `canaries_found` yerine `canaries`: her canary için **nerede** görüldüğü (istek/yanıt, URL/başlık/gövde) ve
    alan adı. Yansıma, düz HTTP ve üçüncü taraf kuralları bu ayrım olmadan yazılamıyor.
  - `error` (yanıt neden alınamadı), yanıt başlıkları ve gövde boyutları eklendi.
  - `tls_error` yalnızca sunucu tarafındaki TLS hatasıdır. İstemcinin CA'yı reddetmesinde ortada bir istek yoktur;
    o `technical/tls_failed_client` olayıdır.
- 5 MB'tan büyük gövdeler ve sürekli yanıtlar (SSE, video, ses) istemciye akıtılır, saklanmaz.
- `flows.mitm` 200 MB'ı aşacakken döner, iki eski parça tutulur.

### Maskeleme
- Gövde önce yapısıyla (JSON, form, multipart) maskelenir, **sonra** 4 KB'a kısaltılır. Tersi yapılsaydı sınıra
  denk gelen bir parolanın başı açıkta kalırdı.
- Yakalanan token'lar öğrenilir: aynı değer sonra bir yolda ya da başka bir gövdede geçerse orada da maskelenir.
- `SessionStore` gerçek değerleri yalnızca bellekte tutar (A15 için); diske maskeli `sessions.json` yazılır.
- **`flows.mitm` maskelenmez.** Çevrimdışı mock (A14) gerçek yanıtları ister ve dosya mitmproxy araçlarıyla
  açılabilmelidir. Dosya POSIX'te `0600` izinle açılır, `aegis net record` uyarı yazar,
  `network.record_offline_mock: false` ile kapatılır. Rapor bu dosyadan veri almaz.

### Uç nokta haritası ve OpenAPI
- Şema her akış için alt süreçte çıkarılır (tam gövde yalnızca oradadır) ve `flows.jsonl`'a değersiz yazılır.
  `endpoint_map.json` ile `openapi.json` yalnızca bu dosyadan üretilir; proxy öldürülse de çıkarlar.
- "Aynı konumda 5+ farklı değer → `{var}`" kuralı daraltıldı: yalnızca istek ve başarılı yanıt **yapısı aynı**
  olan (en az iki alan) komşular birleşir. Kural olduğu gibi uygulansaydı beşten çok uç noktası olan her API'de
  `/login`, `/notes`, `/search`… tek bir `/{var}` olurdu.
- Yalnızca 404/405 dönen yollar haritada durur, OpenAPI belgesine girmez.

### Bağımlılık
- mitmproxy 12.3.1 `tornado<=6.5.10` istiyor; o sürümde bilinen açıklar var. `uv.lock`'ta `tornado>=6.6.1`
  zorlandı (`tool.uv.override-dependencies`). tornado'yu yalnızca mitmweb ve konsol arayüzü kullanır; proxy
  süreci onu yüklemez. `pip install aegis-local[network]` ile kuranlarda bu zorlama **geçerli değildir**.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| mitmproxy'yi ana süreçte thread'de çalıştırmak | Çökme ve zamanlama hataları birbirine bulaşır |
| `mitmdump -s eklenti.py` alt süreci | Yapılandırma ve sırlar komut satırına/dosyaya düşer; iletişim için yine kanal gerekir |
| Şemayı ana süreçte 4 KB'lık kesitten çıkarmak | Kesilmiş JSON ayrıştırılamaz; uzun listelerin şeması kaybolur |
| `flows.mitm`'i maskelemek | Çevrimdışı mock'un yanıtları bozulur |
| Tornado açığını `pip-audit`'te yok saymak | Yamalı sürüm varken gereksiz istisna |

## Sonuçlar

- `aegis net record` cihazsız çalışır; `aegis run --enable-proxy` ve cihazın proxy'ye yönlendirilmesi A13.2'dedir.
- Proxy'nin açılması ~1,3 sn sürer (mitmproxy import'u dahil).
- WebSocket iletileri ve ham TCP/UDP akışları özetlenmez; WebSocket bağlantısı tek akış olarak görünür.
- Rapor şeması değişmedi: `summary.network_flows`, `summary.endpoints` ve `network` alanları ilk kez dolduruluyor.
