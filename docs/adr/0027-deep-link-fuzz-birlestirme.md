# 0027 — Deep link fuzz'ı, açık yönlendirme kuralı ve bulgu birleştirme

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-12 |
| **Faz** | A-Faz 12 (A12.2) |
| **İlgili** | TDD-1 §10; TDD-2 §9.4, §11; ADR 0003, ADR 0006, ADR 0013, ADR 0024, ADR 0026 |

## Bağlam

A12.2 COMPONENTS fazına deep link'leri ekliyor. Cevaplanması gereken sorular:

1. Bağlantı bileşen adıyla mı, adresle mi açılmalı?
2. Açık yönlendirme (`DL-REDIR-001`) ağ yakalama (A13) olmadan nasıl kesin görülür?
3. Aynı çökme hem deep link'ten hem arayüzden görülürse ne olur? Kurallar (`CMP-CRASH-001`,
   `STAB-CRASH-001`), dolayısıyla parmak izleri ve şiddetler farklı.

## Karar

### Adresler
- Bağlantı **paketle sınırlı örtük intent** ile açılır (`am start -a VIEW -c BROWSABLE -d <adres> <paket>`):
  hedefi, gerçek bir bağlantıda olduğu gibi, intent-filter'lar belirler. Filtreye uymayan adres
  `DEEP_LINK_UNRESOLVED` döner; bu erişilemeyen bir yoldur, bulgu değildir. Adres tarayıcıya gitmez.
- Filtrenin şema × host × yol üçlülerinden somut adres kurulur (`engine/link_targets.py`); bileşen başına en
  çok 4. `content`/`file` şemaları dosya açma işleyicisidir, deep link sayılmaz.
- Mutasyonlar `payloads/intent_extras.yaml` → `links`: 13 segment, 5 sorgu. Uzun adres `pad` ile saklanır
  (ADR 0026'daki `repeat` ile aynı gerekçe).
- **Öncelik:** ilk adresin geçerli, tip uyumsuz (`/abc`) ve yönlendirmeli vakaları temel vakalardır; geri
  kalanlar extra mutasyonlarıyla karışık gelir. Kütüphane bileşenlerinin temel vakaları uygulamanınkilerden
  sonra çalışır.
- **Gruplar:** tekrarlayan çökme ya da açılamama yalnızca kendi vaka grubunu kapatır. `/abc`'de çöken bir
  deep link'in yönlendirme vakaları yine denenir.

### Açık yönlendirme
- Parametrelere ayrılmış `.invalid` alan adında bir adres konur (`https://aegis-redirect.invalid/aegis`,
  RFC 2606): hiçbir zaman çözülmez, gerçek siteye istek gitmez. Bu host başka hiçbir yerden gelemez.
- İki kanal:
  - **Dış uygulama:** sistemin `ActivityTaskManager: START … dat=https://<host>/… from uid N` kaydı. `N` hedef
    uygulamanın kimliğiyse uygulama adresi kendisi açmıştır. Sürücü bunu `left_target_app`
    (`source: activity_start`) olayına çevirir. Sistem adresin yolunu ve sorgusunu kendisi gizler: rapora
    yalnızca host girer.
  - **Uygulama içi WebView:** ekranda hem host hem `net::ERR_…` metni.
- Süreçteki ilk WebView sayfasını geç çizebilir (ilk kabulde 3 koşunun 1'i bu yüzden X03'ü kaçırdı: bekleme
  sonunda WebView ekrandaydı ama boştu). Yönlendirme vakasında ekranda web görünümü varsa bulgu çıkana ya da
  3 sn dolana kadar ekran yeniden gözlenir; diğer vakaların süresi değişmez.
- TDD-1'de güven POSSIBLE yazıyordu; kanıt doğrudan olduğu için **CONFIRMED**. Şiddet tablodan (medium).
- Kendi hata sayfasını gösteren WebView'ler ve arka plandaki istekler görülemez; A13'te ağ katmanı
  tamamlayacak.

### Birleştirme
- `FindingCandidate.merge_key` ve `origin`. Aynı `merge_key`'li adaylar, kuralları farklı olsa da tek
  bulgudur. Çökme oracle'ı `crash|<stack anahtarı>` verir; stack'i olmayan anahtarlar (yalnızca istisna adı)
  ve başlatma çökmeleri (`STAB-CRASH-003`) birleştirilmez.
- İlk görülen kural ve parmak izi kalır; diğeri `Finding.merged`'e (kural, parmak izi, yol) yazılır.
  `Finding.origins` yolları listeler: `ui`, `component`, `deep_link`, `launch`.
- **Şiddet ikisinin yükseğidir.** Bileşen fazı önce çalıştığı için çökme önce medium bulunur; arayüzden de
  ulaşılıyorsa high'a çıkar. Aksi halde birleştirme `--fail-on high`'ı sessizce geçirirdi.
- Değişen alanlar tekrar `finding` olayına eklenir (`origins`, `merged`, `severity`); rapor yine yalnızca
  olaylardan kurulur.
- `aegis diff` bulgunun bütün parmak izlerini karşılaştırır: bir koşuda yalnızca arayüzden, diğerinde iki
  yoldan görülen çökme "kapanan + yeni" görünmez.

### Replay
- Son adımdan sonraki bekleme süresinde ekran da gözlenir. Önceden yalnızca cihaz olayları okunuyordu; ekrandan
  anlaşılan bir bulgu son adımdaysa hiçbir zaman yeniden üretilemiyordu.

## Sonuçlar

- AegisTarget 0.0.6: X02 (`redirect` → dış tarayıcı) ve X03 (`url` → WebView). T11, X02 ve X03 cihazda tek
  aksiyonluk replay ile yeniden üretiliyor.
- Bir koşu çökmeyi yalnızca deep link'ten, diğeri yalnızca arayüzden görürse parmak izleri farklıdır; `diff`
  bunları eşleştiremez.
- Şema: `report.schema.json` — `Finding.origins`, `Finding.merged` (varsayılanı boş, geriye uyumlu).
  Parmak izi hesabı değişmedi (`FINGERPRINT_VERSION` 2).

## Ek (2026-12-24): birleşen çökmenin diğer mesajları

Aynı kod noktası farklı istisna mesajlarıyla çökebilir (T03: "not attached to a context" ve "after
onSaveInstanceState"). Parmak izi aynı olduğu için tek bulgudur ve öyle kalır; ama rapor yalnızca ilk mesajı
gösteriyordu. `Finding.other_messages` (varsayılanı boş, geriye uyumlu) açıklamadakinden farklı en çok 5 mesajı tutar.
Sayı ve nesne kimlikleri dışında aynı olan mesajlar bir kez yazılır. Parmak izi hesabı değişmedi.
