# 0008 — Yetkilendirme testi yalnızca gerçek backend'e ve kapsam dosyasıyla

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-14 |
| **Faz** | A-Faz 15 |
| **İlgili** | TDD-1 §14.5, §18.2, §18.3; TDD-2 §12; ADR 0007, ADR 0010, ADR 0024, ADR 0033 |

## Bağlam

"Başka kullanıcının kaydına erişilebiliyor mu?" sorusunun cevabı sunucudadır. Sahte bir sunucunun döndürdüğü 403
gerçek sunucu hakkında bir şey söylemez; soru ancak gerçek (yerel ya da deneme) backend'e istek göndererek
cevaplanır. Araç ilk kez kendi adına istek gönderiyor. Cevaplanması gereken sorular:

1. Yetkisiz bir adrese, izinsiz bir yöntemle ya da istenenden hızlı istek gitmesi nasıl engellenir?
2. İkinci kullanıcının kimliği nereden gelir ve gerçekten ikinci kullanıcıya ait olduğu nasıl bilinir?
3. Yakalanan isteklerin hangileri yeniden gönderilir?
4. "B de 200 aldı" tek başına hata değildir. Yanıtın A'nın verisi olduğu nasıl anlaşılır?

## Karar

### Tek kapı (`network/scope_guard.py`)
- `GuardedHttpClient` aracın sunucuya gönderdiği her isteğin geçtiği tek yerdir. Her istekte sırayla yetki beyanı ve
  host (`ScopeGuard`), yöntem izni, `max_requests` ve hız sınırı denetlenir. HTTP istemcisi başka modülde import
  edilemez (kırmızı çizgi testi K8; yerel LLM istemcisi ayrıdır).
- Denetlenen adres httpx'in ayrıştırdığı adrestir: `http://izinli@baska.test/` geçmez.
- **Yönlendirmeler izlenmez** (hedef kapsam dışında olabilir) ve ortamdaki `HTTP_PROXY` yok sayılır.
- **POST hiçbir zaman gönderilmez**, `allow_mutating_methods: true` olsa bile: her istek yeni kayıt açardı.
- Hız sınırı istekler arası en az `1/rps` saniyedir. TDD'deki token bucket birikmiş hakla patlama yapabilir; ölçülen
  hız sınırı aşardı.
- `10.0.2.2` (emülatörde bu bilgisayar) `127.0.0.1`'e kapsam denetiminden **sonra** çevrilir.
- Kapsam ihlali (`ScopeViolation`) koşuyu durdurur. Başka bir hata yalnızca bu testi bitirir.

### Başlama koşulu
- `authz.enabled: true` (varsayılan kapalı), dolu yetki beyanı, `active_tests.authz: true` ve dolu `allowed_hosts`
  gerekir. Eksikse koşu dizini bile oluşturulmadan yapılandırma hatası verilir.
- `--offline-mock` ile birlikte kullanılamaz.

### Faz (`AUTHZ`)
- Test fazlarının hepsi bitince çalışır, koşu süresine dahil değildir. Koşu yarıda kesildiyse çalışmaz.
- Sıra: depolama taranır, A'nın kimliği ve istekleri sabitlenir, uygulama verisi silinir, `when: [authz_user_b]` akışı
  B ile giriş yapar, istekler gönderilir. B'nin kimliği kapsam dosyasındaysa ya da böyle bir akış yoksa uygulama
  verisine dokunulmaz.
- Açılışta çökme görülürse girişten bir kez daha denendikten sonra vazgeçilir: stresten kalan bir çökme kaydı girişe denk
  gelebiliyor.
- Veri silindikten sonra `after_clear_data` akışları çalıştırılmaz; A'yı yeniden açarlardı.

### Kimlikler (`network/authz/sessions.py`)
- Kaynak: koşuda yakalanan kimlik (yalnızca bellekte) ya da `scope.yaml` → `sessions` (`${env:…}`). Kapsam dosyası
  önceliklidir. Yakalanan kimlik yalnızca görüldüğü adrese gönderilir.
- B'nin kimliği yalnızca **giriş akışı başarıyla bittiyse** ve **veri silindikten sonra** görüldüyse kabul edilir. Aksi
  hâlde A'nın o arada yenilenen token'ı B sanılır, A kendi kaydını okurken kesin IDOR raporlanırdı.
- B'de A'nın kullandığı bütün kimlik başlıkları bulunmalıdır: yalnızca ortak API anahtarı görülmesi giriş sayılmaz.

### Plan (`network/authz/planner.py`)
- Uygulamanın kimlik bilgisiyle gönderip başarılı yanıt aldığı istekler seçilir. Belirli bir kaydı gösterenler
  (`/notes/{id}`, `?user_id=`) A, B ve kimliksiz; öteki GET'ler (`/admin/stats`) A ve kimliksiz denenir. B'nin kendi
  listesini alabilmesi hata değildir.
- Uç nokta başına en çok `max_examples` (3) farklı kayıt denenir; önce canary taşıyanlar, sonra en yeniler.
- Atlananlar nedeniyle raporlanır: kapsam dışı, kimliksiz, başarısız, durağan dosya, maskeli (istek aynen kurulamaz),
  oturumu kapatabilecek ya da veri silebilecek GET'ler (`/logout`).
- `--dry-run` yalnızca planı gösterir; hiçbir istek gitmez.

### Karar (`comparator.py`, `tester.py`)

| Durum | Sonuç |
|---|---|
| Kimliksiz yanıt A'nın verisi | `AUTHZ-NOAUTH-001` |
| B'nin yanıtında A'nın canary'si | `AUTHZ-IDOR-001`, CONFIRMED |
| B'nin yanıtı A'nınkine ≥ 0,9 benzer | `AUTHZ-IDOR-002`, LIKELY |
| 401, 403, 404, 3xx ya da farklı veri | korunuyor |
| A kendi kaydını alamadı, 5xx, 429, ağ hatası, boş yanıt | sonuçsuz |

- **Önce A yeniden denenir.** Oturumu düşmüşse B'nin reddedilmesi koruma kanıtı değildir.
- Canary isteğin içinde de yazıyorsa kanıt sayılmaz: arama metnini geri yazan uç nokta veri sızdırmaz.
- Benzerlik, JSON'daki yol–değer çiftlerinin Jaccard oranıdır. Zaman ve kimlik alanlarının yalnızca varlığına bakılır.
  Ayırt edici değer taşımayan yanıt (`{"items": []}`) karşılaştırılmaz.
- Kimliksiz alınabilen kaydı B de alır; ikinci bir bulgu yazılmaz.
- Değiştiren yöntemlerde (izin verildiyse) istek A olarak yinelenmez, kayıttaki yanıt taban alınır.
- `AUTHZ-NOAUTH-001` canary görülürse CONFIRMED'dır. (TDD her durumda LIKELY diyordu.)

### Bulgu ve kayıt
- Her uç nokta bir `authz_check` olayıdır; bulgular ve rapordaki tablo olaylardan üretilir (ADR 0003).
- Bu bulguların aksiyon zinciri yoktur: isteği uygulama değil araç gönderdi. Yeniden denemek için `aegis authz`.
- Bütün istekler maskeli olarak `network/authz_flows.jsonl`'a yazılır. Token'lar hiçbir maskeli dosyada yer almaz.
- `aegis authz --run <koşu>` cihazsız çalışır ve kendi koşu dizinini üretir (`mode: authz`); kaynak koşu değişmez.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Sahte sunucuda denemek | Sunucunun yetki denetimini göstermez |
| B'yi ayrı bir emülatörde açmak | İkinci cihaz gerektirir; istekler zaten cihazdan değil araçtan gönderiliyor |
| Kimlikleri koşular arasında diske yazmak | Gerçek token'lar diskte kalırdı |
| Kimlik numaralarını artırarak taramak (`/notes/1`, `/2`, …) | Aracın oluşturmadığı, başka kişilere ait kayıtlara erişirdi |
| httpx'i birden çok modülde kullanıp her çağrıda denetim istemek | Bir çağrının denetimi unutması yeter |

## Sonuçlar

- Yalnızca uygulamanın bu koşuda gönderdiği istekler denenir; görülmeyen uç noktalar ve rol ayrımı (yönetici / kullanıcı)
  aranmaz. Rapor bunu yazar.
- Bilerek paylaşılan kayıtlar (ör. ürün sayfası) oturumla isteniyorsa `AUTHZ-IDOR-002` ya da `AUTHZ-NOAUTH-001` olarak
  çıkabilir; bulgu metni bunu belirtir.
- Kimliksiz denemede API anahtarı (`x-api-key`) da çıkarılır. Yalnızca anahtarla korunan bir uç nokta bu yüzden
  "korunuyor" görünür.
- Şema: yeni olay türü `authz_check`, yeni akış tetikleyicisi `authz_user_b`, `authz` bölümünde dört yeni alan. Hepsi
  ektir; `SCHEMA_VERSION` ve `FINGERPRINT_VERSION` değişmez.
