# ADR 0050 — Windows ağ yakalama: proxy yalnız test edilen uygulamaya

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-23
- **Faz:** W13 (Doküman 5)

## Bağlam

Plan, mitmproxy'nin `local` modunu (WinDivert, süreç bazlı) öngörüyordu. GitHub koşucularında ölçüldü (`51239216829`;
`windows-2025` x64, `windows-11-arm` x64 Python ile; istemciler curl ve .NET `HttpClient`):

| İstek | `local` modu, x64 | `local` modu, ARM64 | Ortam değişkeni, ikisi de |
|---|---|---|---|
| Dış sunucu, HTTP | Görüldü | Görülmedi | Görüldü |
| `127.0.0.1`, `localhost`, makinenin kendi adresi | Görülmedi | Görülmedi | Görüldü |
| Adla seçilen sürecin çocuğu | Görülmedi | Görülmedi | Denenmedi (ortam çocuğa geçer) |

`local` modu ayrıca yönetici hakkı ister ve bir çekirdek sürücüsü yükler. Geliştirilen uygulama çoğu zaman yerel bir
sunucuyla konuşur; onu görmeyen yakalama işe yaramaz.

## Karar

1. **Proxy yalnız başlatılan sürece verilir:** `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` (devralınan `NO_PROXY` kaldırılır),
   WebView2 için `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS`, Java için `JAVA_TOOL_OPTIONS`, Chromium dağıtımı taşıyan
   programlara `--proxy-server` ve `--proxy-bypass-list=<-loopback>`.
2. **Makine değişmez:** sistem proxy'si, kayıt defteri ve sertifika deposu yazılmaz. Geri alınacak bir şey kalmaz.
3. **HTTPS:** araç CA eklemez. Node, CA'yı `NODE_EXTRA_CA_CERTS` ile alır. CA'yı reddeden uygulamanın trafiği var olan
   kuralla çözülmeden geçirilir ve raporda yazılır.
4. **Trafik uygulamanındır:** `NetworkSpec.app_only`; akışın sahibini tahmin etmek gerekmez.
5. `local` ve `wireguard` kipleri Windows'ta reddedilir. Uzak ajanda ağ yakalama yoktur: proxy motorun makinesindedir.

## Sonuçlar

- Yönetici hakkı gerekmez, ARM64'te de çalışır (mitmproxy'nin ARM64 paketi olmadığından x64 Python ile).
- Proxy ayarını ortamdan okumayan uygulamaların (.NET Framework, WinINET/WinHTTP kullanan yerli uygulamalar) trafiği
  görünmez; raporda "akış yok" yazar.
- Paketli uygulama (MSIX, AUMID) kabukla başlatıldığından ortamı değiştirilemez; koşu ağ yakalamadan sürer.
- Proxy ölürse çalışan uygulama yeniden başlatılana kadar ağsız kalır.
