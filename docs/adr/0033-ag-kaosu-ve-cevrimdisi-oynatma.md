# 0033 — Ağ kaosu ve çevrimdışı oynatma

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-14 |
| **Faz** | A-Faz 14 |
| **İlgili** | TDD-1 §14.3, §14.4; TDD-2 §12; ADR 0007, ADR 0024, ADR 0027, ADR 0029, ADR 0030 |

## Bağlam

Uygulamaların çoğu sunucunun hep doğru yanıt vereceğini varsayar. A14 sunucu yanıtlarını bilerek bozar (NET_CHAOS
fazı) ve bunun yol açtığı çökmeyi nedeniyle birlikte raporlar. Cevaplanması gereken sorular:

1. Faz kısadır (5 dakikalık standart koşuda 30 sn). Kurallar TDD'deki gibi birbirinden bağımsız zarlarla
   seçilirse aynı kural yinelenir, asıl ilginç durum (zorunlu alanın eksik gelmesi) denenmeden kalabilir.
2. Uygulamalar isteklerinin çoğunu açılışta gönderir. Keşif uygulamayı yeniden açmaz; bu yanıtlar hiç bozulmazdı.
3. Çökme hangi bozuk yanıttan doğdu? Kaos fazında arayüz hataları da ortaya çıkabilir.
4. Kaosun ürettiği 500, kırpılmış giriş yanıtı ya da eksik alan; maskeleme, API şeması ve sunucu kurallarını
   yanıltmamalı.
5. Bozulma rastgele olduğuna göre bulgu nasıl yeniden oynatılır?

## Karar

### Kural seçimi (`network/chaos.py`)
- `payloads/chaos_rules.yaml` pydantic ile doğrulanır; hatalı dosya koşuyu başlatmadan bildirilir.
- **Seçim uç nokta başınadır** (yöntem + host + yol şablonu) ve `derive_seed(master, "chaos", uç nokta)` ile
  tohumludur: bir uç noktadaki kararlar başka uç noktaların trafiğine bağlı değildir. İstek sayısı zamanlamaya bağlı
  olduğu için tek ortak üreteç, aynı tohumla bile farklı koşular verirdi.
- Kuralların `probability` toplamı bir isteğin bozulma olasılığıdır. Uç noktanın denemeleri (kural; JSON
  kurallarında kural + alan) **ağırlıklı, yinelemesiz bir sırayla** yapılır; iç içe alanlar en sona kalır.
  Ölçüm (2000 tohum, `{"items": […], "total": 1}`): `items` alanı ortanca 4., %90 olasılıkla en geç 9., en kötü
  17. istekte silinir.
- **Ek (Faz 22d):** aynı düzeydeki alanlardan liste ya da nesne taşıyanlar tek değerlilerden önce bozulur; öteki
  denemelerin yeri değişmez. T12 tohum 85 ve 92'de üç sürümün ikisinde kaçıyordu: `GET /notes` 4–6 kez bozuluyor, `items`
  7. isteğe kalıyordu. Ölçüm (2000 tohum): `items`'ın ilk 4 istekte bozulma olasılığı %73'ten %96'ya, çok alanlı bir
  yanıtta %61'den %99'a çıktı.
- TDD'deki olasılıklar bu yönteme göre yeniden ayarlandı (toplam 0,87; alan silme 0,25).

### Uygulama (`addon_chaos.py`)
- Kaos eklentisi kayıttan önce çalışır: `status` ve `resp_*` uygulamanın gördüğüdür. Sunucunun özgün yanıtı
  `FlowSummary.chaos` içinde taşınır (kural, alan, yapılan, özgün durum ve gövde alıntısı); ikisi tek kanıt
  dosyasında yan yana durur.
- **Token'lar, kimlik alanları ve API şeması her zaman özgün yanıttan okunur.** Giriş yanıtı 500'e çevrildiğinde
  token öğrenilmeseydi sonraki akışlarda maskesiz kalırdı.
- Sunucu kuralları (NET-5XX-*, NET-REFL-001) aracın bozduğu ya da kayıttan verdiği yanıta bakmaz.
- Sistem servislerinin adresleri bozulmaz. Akıtılan (büyük) yanıtlar atlanır: `response` kancası gövde gittikten
  sonra çalışır, kayda yapılmamış bir bozulma yazılırdı.

### Faz (`engine/net_chaos.py`)
- Kaos yalnızca `NET_CHAOS` durumunda açıktır; kurtarma sırasında da kapanır. Bozulma için isteğin kaos açıkken
  başlamış olması gerekir.
- İstek kaynakları: uygulamanın yeniden açılması (`RESET restart`, yalnızca açılışta istek gönderdiği görüldüyse;
  `network.chaos.reopen_app`) ve koşuda istek tetiklediği görülen dokunuşlar. Setup flow'un (giriş) başlattığı
  istekler açılışın sayılır. Her iki denemeden biri yeniden açmadır: açılış istekleri her kullanıcıda, her açılışta
  gider. Dokunuşlarda uç nokta başına en az denenmiş kaynak seçilir. Her denemenin ardından bir keşif aksiyonu
  yapılır. Bu aksiyonların kaynağı `origin: chaos`'tur.
- **Faz en az 60 saniyedir** (`network.chaos.min_duration_s`; koşunun en çok beşte biri). Beş dakikalık koşularda
  %10'luk pay ~25 sn bıraktı: uygulama bir kez yeniden açıldı, kalan sürenin yarısı bir yüklenme göstergesini
  beklemekle geçti ve T12 üç koşunun hiçbirinde bulunmadı. 10 dakikadan uzun koşularda pay değişmez.
- Bellek örneği alınmaz: şişirilmiş yanıtlar ve üst üste açılışlar sızıntı gibi görünürdü.

### Çökmenin bağlanması
- Çökmenin **kendi zamanından** önceki `window_s` (8 sn) içinde bozulan ve aynı süreçte alınan yanıtlar olayın
  `chaos` alanına yazılır. İstisna metninde adı geçen alanın yanıtı başa alınır, yoksa en yakın olanı.
- NET-CHAOS-001'in güveni: ayrıştırma/ağ istisnası ya da alanın adı geçiyorsa **CONFIRMED**, yalnızca zaman
  yakınlığı varsa **LIKELY**. (TDD her durumda CONFIRMED diyordu.)
- Aynı stack kaos olmadan da görüldüyse olay bağlanmaz: nedeni ağ değildir.
- Çökme kuralı aynı bulguda birleşir (`merge_key`, ADR 0027); yolu `network`'tür. Kaosun çökerttiği açılış
  STAB-CRASH-003 (kritik, "uygulama açılmıyor") sayılmaz. Uygulama bozuk veriyi diske yazıp kaos kapalıyken de
  açılamıyorsa çökme döngüsü bulgusu yine çıkar.

### Bitmeyen yüklenme (NET-CHAOS-002)
- Bozuk yanıttan sonra yüklenme göstergesi `loading_timeout_s` (15 sn) kaybolmazsa bulgudur; bu sürede ekrana
  dokunulmaz. Fazın kalan süresi yetmiyorsa bekleme hiç başlatılmaz. 15 sn en uzun kural gecikmesinden (5 sn) ve yaygın 10 sn'lik istemci zaman aşımından uzundur.
- UI ağacında artık `ProgressBar` sınıfları tutulur (`attributes.progress`); kimliksiz oldukları için eleniyorlardı.
- Kaos yokken de göstergesi duran pencereler sayılmaz.

### Yeniden oynatma
- Bulguya yol açan bozulma olaydan okunur (`ChaosPin`: uç nokta, kural, alan). Replay ve minimizasyonda proxy
  yalnızca o uç noktayı, hep aynı biçimde bozar. Replay yeni zar atmaz.

### Çevrimdışı oynatma (`recording.py`, `addon_replay.py`)
- `--offline-mock <koşu>/network/flows.mitm`: istekler kayıttan yanıtlanır. Anahtar kademelidir (gövde → sorgu →
  yol → yol şablonu); `network.offline_mock.match` en gevşek kademeyi belirler. Aynı isteğin yanıtları kayıttaki
  sırayla verilir. Kaosun bozduğu kayıtlarda özgün yanıt oynatılır.
- Kayıtta olmayan istek varsayılan olarak **502** alır: koşu gerçek sunucuya sessizce veri göndermesin.
  `passthrough` ve `404` seçilebilir. Sistem servislerinin istekleri her zaman geçer; aksi halde Android cihazı
  internetsiz sayar.
- mitmproxy `connection_strategy: lazy` ile çalışır: sunucu kapalıyken HTTPS el sıkışması da tamamlanır.

## Değerlendirilen alternatifler

- **TDD'deki bağımsız olasılıklar:** 30 saniyelik fazda sonuç şansa kalırdı.
- **Kaosu bütün fazlarda açmak:** arayüz hatası ile ağ hatası ayrılamazdı (TDD-1 §14.3 de bunu yasaklar).
- **Uygulamayı `LAUNCH` ile öne getirmek:** süreç yaşadığı için açılış istekleri gitmez.
- **Durumlu sahte sunucu (`mock_server.py`):** TDD'de isteğe bağlı; kayıttan oynatma yeterli, v1'e alınmadı.

## Sonuçlar

- `FlowSummary`: `chaos_rule_id` yerine `chaos` nesnesi; yeni `mocked`. `ActionOrigin`: `chaos`. Yapılandırma:
  `network.chaos.loading_timeout_s`, `network.chaos.reopen_app`, `network.chaos.min_duration_s`, `network.offline_mock`.
- Uç nokta haritası sunucunun gerçek durum kodlarını gösterir; aracın ürettiği 404/502 haritaya girmez.
- Ham kayıt (`flows.mitm`) gerçek token içerir; çevrimdışı oynatma için paylaşılacaksa bu unutulmamalı.

## Ek (2026-12-24): uç noktanın ilk isteği başarısız olur

X13 (istek başarısız olunca kapanmayan gösterge) her cihaz koşusunda 6 tohumun 2'sinde bulunuyordu. Kaçan dört koşuda arama
1–3 kez tetiklenmişti, ama göstergeyi açık bırakan `/search/page` isteği hiç başarısız olmamıştı: HTML yanıtlarda kural
olasılıklarının toplamı 0,40'tır, isteklerin %60'ı bozulmadan geçer. Bir koşuda da yanıt gecikirken ekrandan çıkılmıştı.

- **Uç noktanın ilk isteği zar atılmadan başarısız olur** (5xx; öyle bir kural eşleşmiyorsa kopan bağlantı).
  Sonraki istekler eskisi gibi seçilir ve kullanılan kural sıradan düşer.
- Araç bir istek tetikledi ve gösterge açıksa yanıt en çok 7 sn beklenir (en uzun kural gecikmesi 5 sn).

Ölçüm (2000 tohum, gönderilen kurallar, `n` istek içinde denenme olasılığı):

| | 1 | 2 | 3 | 5 | 7 | 9 |
|---|---|---|---|---|---|---|
| X13: sayfa başarısız, önce | %20 | %35 | %48 | %69 | %82 | %90 |
| X13, sonra | %100 | %100 | %100 | %100 | %100 | %100 |
| T12: `items` silinir, önce | %16 | %31 | %46 | %67 | %83 | %92 |
| T12, sonra | %0 | %17 | %33 | %59 | %78 | %91 |

T12'nin payı biraz düşer; `/notes` uygulamanın her açılışında istendiği için koşu başına en çok denenen uç noktadır.

İlk cihaz turunda (51503574364) X13 6 tohumun 4'ünde bulundu. Kaçan iki koşunun nedenleri düzeltildi:

- **Tohum 93:** ilk istek bağlantı koparılarak bozulmuştu. Android'in HTTP istemcisi GET'i hemen yineledi, ikinci istek 200 aldı
  ve uygulama hatayı görmedi. İlk istek bu yüzden sunucu hatasıyla başarısız olur; kopan bağlantı sonraki isteklerde denenir.
- **Tohum 91:** arama düğmesine hiç basılmadı. En az kullanılan kaynak seçiliyordu, ama yolu bulunamayan kaynağın kullanım
  sayısı artmıyor, başarısızlık sayacı da her yeniden açılışta sıfırlanıyordu. Ulaşılamayan denemeler de artık sayılır.
