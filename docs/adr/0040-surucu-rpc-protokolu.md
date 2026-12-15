# 0040 — Sürücü RPC protokolü: uzunluk önekli JSON-RPC, token'lı el sıkışma, tek istemci, dosyalar ayrı kanalda

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-15 |
| **Faz** | W-Faz 1 (Doküman 5) |
| **İlgili** | TDD-1 §12.3.1; ADR 0002 (serileştirilebilir sürücü arayüzü), ADR 0011 (Windows yol haritası) |

## Bağlam

Windows'ta UI Automation hedef uygulamayla aynı masaüstü oturumunda çalışmak zorunda. Uygulama Windows Sandbox'ta, bir
Hyper-V sanal makinesinde ya da başka bir bilgisayarda çalışacaksa sürücü de orada çalışmalı, motor ise kullanıcının
makinesinde kalmalı. Home sürümünde Sandbox yok: orada izolasyon ayrı bir bilgisayardaki ajanla sağlanır
(`isolation: remote`). Aynı katman Android sürücüsünü de ayrı süreçte çalıştırabilmeli.

## Karar

1. **Çerçeve:** 4 bayt büyük-endian uzunluk + UTF-8 JSON gövde. Uzunluk gövdeden önce okunur: sınırı
   (varsayılan 16 MiB) aşan ileti okunmadan reddedilir. Satır sonuyla ayrılmış JSON'da sınır ancak okurken
   denetlenebilirdi.
2. **Mesajlar JSON-RPC 2.0.** Her `BaseDriver` yöntemi aynı adla bir RPC yöntemidir. Parametre ve dönüş tipleri
   `drivers/rpc/protocol.py`'deki `METHODS` tablosunda; iki taraf da aynı Pydantic doğrulamasını yapar. Tablo dışında
   kalan bir `BaseDriver` yöntemi testte hata verir (`supports` istemcide karşılanır).
3. **El sıkışma:** ilk ileti `hello` (token, protokol sürümü, şema sürümü, araç sürümü). Token sabit zamanlı
   karşılaştırılır (`hmac.compare_digest`), en az 32 karakterdir ve her ajan başlatılışında rastgele üretilip dosyaya
   yazılır. Protokol sürümü birebir, şema sürümünün ana numarası aynı olmalı. Yanıt (`Welcome`): platform, yetenekler,
   ajanın makinesi (işletim sistemi, build, mimari, sürüm türü; makine adı yalnızca özet olarak) ve paylaşılan klasör
   olup olmadığı. El sıkışmadan önce gelen her istek `UNAUTHORIZED` ile reddedilir ve bağlantı kapanır.
4. **Hatalar:** `core/errors.py`'deki sürücü hataları sunucu tanımlı kodlara (-32010 …) birebir eşlenir; istemci aynı
   istisnayı yeniden oluşturur. Motor uzak sürücüyü yerel sürücüden ayırmaz: `DeviceUnavailable` → kurtarma,
   `DriverTimeout` → kurtarma politikası. Tanınmayan istisna `INTERNAL_ERROR` olur; karşı tarafa yalnızca türü gider,
   stack trace gitmez.
5. **Tek istemci, sıralı çağrı.** Orkestratör sürücüyü tek thread'den çağırır (ADR 0004); sunucu da aynı anda tek
   bağlantı kabul eder, ikincisine `BUSY` döner. Bağlantı koparsa sürücü durumu sunucuda kalır: istemci bir kez
   yeniden bağlanıp el sıkışmayı yineler, olmazsa `DeviceUnavailable`.
6. **Dosyalar iletide taşınmaz.** Paylaşılan klasör varsa yalnızca göreli yol gider. Yoksa (ayrı bilgisayar) `file_*`
   yöntemleriyle 1 MiB'lık parçalar halinde aktarılır ve SHA-256 ile denetlenir. Sunucu yalnızca kendi ürettiği
   `file_id`'leri tanır; istemcinin verdiği bir yolu hiçbir zaman açmaz. Ekran görüntüsü isteğinde istemci yalnızca
   dosya adı verir (`[A-Za-z0-9._-]`), klasör değil.
7. **TLS yok.** Sunucu varsayılan olarak `127.0.0.1`'e bağlanır; geniş adres (`0.0.0.0`) açık bir bayrak ister.
   Uzak ajan yalnızca güvenilir ağda ya da SSH tüneliyle kullanılır (belgede yazar). Token ağdan açık geçer.

## Sonuçlar

- Motor, oracle'lar ve rapor değişmez: uzak sürücü bir `BaseDriver`'dır.
- Her çağrı bir gidiş-dönüş ekler. Yerel ağda ekran okuma başına ~1 ms; keşif hızına etkisi W1 kabulünde ölçülür.
- Protokol sürümü ilk sürümde 1. Geriye dönük uyumsuz değişiklik sürümü artırır; eski ajan açık bir hatayla reddedilir.
- TLS'siz tasarım, ajanın güvenilmeyen bir ağda açılmasını belgeyle sınırlar. İleride gerekirse SSH tüneli yerine
  karşılıklı TLS eklenebilir (çerçeve değişmez).
