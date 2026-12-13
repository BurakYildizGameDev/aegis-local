# 0030 — Ağ oracle'ları ve UI–ağ korelasyonu

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-13 |
| **Faz** | A-Faz 13 (A13.3) |
| **İlgili** | TDD-1 §8.4, §9, §10, §14.2; ADR 0006, ADR 0007, ADR 0022, ADR 0029 |

## Bağlam

A13.2'den sonra motor, uygulamanın her isteğini maskeli özet (`FlowSummary`) olarak görüyor. TDD-1 §10'daki yedi ağ
kuralı bu özetlerden üretilecek. Üç soru açıktı:

- Oracle'lar ana süreçte ve yalnızca maskeli, 4 KB'ta kesilmiş veriyi görüyor. Parola alanının varlığı ya da sayfanın
  sonundaki bir yansıma buradan anlaşılamaz.
- Motor akışları sonraki adımda okuyor. "Son yapılan aksiyon" çoğu zaman isteği başlatan aksiyon değil.
- "Üçüncü taraf" ve "çift istek" tanımları gevşek bırakılırsa her uygulamada yanlış bulgu çıkar.

## Karar

### Özet şemasına eklenenler
Ham veriye bakması gereken denetimler proxy sürecinde, maskelemeden önce yapılır; ana sürece değer geçmez.

| Alan | İçerik |
|---|---|
| `query` | Maskeli sorgu dizesi (en çok 2 KB) |
| `credentials` | Kimlik bilgisi taşıyan alanların yeri ve **adı** (başlık, çerez, sorgu, gövde) |
| `reflections` | HTML yanıtında kodlanmadan geri dönen, `<` içeren istek değerleri (maskeli, en çok 200 karakter) |

CSRF belirteçleri ve sıradan çerezler (`theme`, `consent`) kimlik bilgisi sayılmaz.

### Korelasyon
- `network_flow` olayına üç alan eklendi: `triggered_by_action`, `rapid_tap_action` (varsa) ve `certain` (akış
  kesinlikle uygulamanın mı).
- Tetikleyen aksiyon, isteğin **kendi zamanından** (`ts_request`) önce başlamış son aksiyondur. Aksiyonun bitişinden
  sonra `run.correlation_window_s` geçtiyse ya da uygulama arada yeniden başlatıldıysa istek hiçbir aksiyona bağlanmaz.
- Hızlı dokunmanın penceresi, dokunma bittikten sonra da sıradaki istekler için açık kalır; yeni bir dokunuş ya da
  uygulamanın yeniden başlaması kapatır. Yoksa aynı içerikli iki ayrı gönderim çift gönderim sayılırdı.
- Bulgunun aksiyon zinciri ve log penceresi de bu zamana göre kurulur.

### Kurallar
| Kural | Koşul | Sayılmayanlar |
|---|---|---|
| `NET-CLEAR-002` | Düz HTTP'de kimlik alanı ya da parola canary'si; yerel sunucuda da | Boş alan, CSRF belirteci |
| `NET-CLEAR-001` | Yerel olmayan adrese düz HTTP; adres başına tek bulgu | 127.0.0.1, 10.0.2.2 gibi yerel adresler |
| `NET-DUP-001` | Aynı hızlı dokunma içinde, aynı içerikli ve **başarılı** iki POST/PUT/PATCH/DELETE | Başarısız isteğin yinelenmesi, `Idempotency-Key` taşıyan istek |
| `NET-5XX-002` | 5xx gövdesinde SQL hatası ya da stack trace | — |
| `NET-5XX-001` | İstek, son 20 aksiyondaki bir fuzz girdisini taşıyor ve 5xx döndü | 502–504 (ağ geçidi), geçerli form değerleri |
| `NET-REFL-001` | `reflections` dolu | JSON yanıtlar: API'nin girdiyi geri döndürmesi normaldir |
| `PRIV-3P-001` | Canary ya da setup flow sırrı üçüncü taraf bir adrese **istekle** gitti | Yalnızca yanıtta görülen canary |

- `NET-CLEAR-002` yerel sunucuda da açılır (T09): aynı kod yayında gerçek adresle çalışır. Açıklamada adresin yerel
  olduğu yazar.
- Düz HTTP'de akışın sahibi kanıtlanamaz (ADR 0029). Adres APK'da geçmiyorsa `NET-CLEAR-*` güveni `LIKELY` olur.
- `foreign_app` akışları hiçbir kuralı tetiklemez.

### Üçüncü taraf tanımı
Kapsam dosyası (`config/scope.yaml`) varsa `network.allowed_hosts` uygulamanın kendi adresleridir, gerisi üçüncü
taraftır. Dosya yoksa yalnızca bilinen analitik, reklam ve hata izleme adresleri (`TRACKERS`) sayılır ve rapora
sınırlama yazılır.

### Stres önceliği
- Tekil bir dokunuşu POST/PUT/PATCH/DELETE izlediyse o düğme, adı ne olursa olsun gönderim düğmesi sayılır.
- Sayaç (senaryo, form) çiftini tutar: her senaryo önce istek gönderen formda, sonra diğerlerinde denenir. Yalnızca
  form sayılınca, düzenleyicide yapılan süreç ölümü döndürme senaryosunu arama ekranına kaydırıyordu.
- Hedef ekrana yol yoksa sıradaki hedef denenir. Giriş düğmesi de istek gönderdiği için öne geçiyordu; oturum açıkken
  o ekrana yol olmadığından senaryo rastgele bir düğmede harcanıyordu (kabul koşusunda T06 ve T03 böyle kaçtı).
- Hızlı dokunmadan öğrenilmez. İlk denemede ilk dokunuş düzenleyiciyi açtı, kalan 19 dokunuş aynı noktadaki Kaydet'e
  gitti ve istek yanlış düğmeye yazıldı; stres bu yüzden yanlış ekrana yöneldi.

### Formun kimliği
Arama ekranı eklenince fuzz fazının tamamı (95 sn) o ekranda geçti: her sonuç ekranın kimliğini değiştiriyor, fuzzer
de planı baştan başlatıyordu. Fuzz planı ve stres sayacı artık forma bağlı: pencere, alanlar ve gönder düğmesi.
Alanların kararlı kimliği yoksa eski davranış sürer, böylece iki ayrı form birleşmez. Alanı olmayan ekrandaki "Ara"
düğmesi de gönderim değil, gezinme sayılır.

### Kanıt ve rapor
- Ağ bulgularına isteğin maskeli özeti `network_flow` kanıtı olarak eklenir.
- HTML raporda "Ağ" tablosu: uç nokta, çağrı sayısı, durum kodları, ortalama süre (en çok 50 satır).

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Ham gövdeyi ana sürece aktarmak | Parola ve token olay günlüğüne bir hata uzaklığında olurdu |
| APK'da geçmeyen her adresi üçüncü taraf saymak | Adresini çalışma zamanında alan uygulamanın kendi sunucusu bulgu olurdu |
| Çift isteği sabit süreyle (ör. 2 sn) aramak | Yoklama ve yeniden deneme de yakalanırdı; hızlı dokunma kaydı kesin pencere verir |
| Yansımayı JSON yanıtta da saymak | Kaydedilen her not "yansıma" olurdu |

## Sonuçlar

- Şema değişikliği: `FlowSummary.query`, `.credentials`, `.reflections`; yeni modeller `FlowCredential` ve
  `FlowReflection`. Alanların varsayılanı var, eski koşular okunmaya devam eder.
- `EventWriter.started_at` eklendi: olay zamanının sıfırı.
- Korelasyon zamana dayalıdır. Arka plandaki bir yoklama isteği, hemen önceki dokunuşa bağlanabilir.
- Çift gönderim, sürücünün gerçek dokunma aralığıyla sınırlıdır (bu emülatörde ortalama ~170 ms). Daha kısa süreli bir
  koruması olan uygulamada hata kaçabilir.
