# 0035 — CI çıktıları: JUnit, bulgu bastırma, çıkış kodları

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-14 |
| **Faz** | A-Faz 16 (A16.2) |
| **İlgili** | TDD-1 §16.2, §16.4, §18.3, §20 R4; ADR 0003, ADR 0024, ADR 0027 |

## Bağlam

Araç CI'da koştuğunda sonucu insan değil makine okur. Üç soru var: koşu "geçti" mi, hangi bulgu yeni, bilinen bir bulgu
işi her seferinde düşürmeden nasıl taşınır? Yanlış "geçti" en pahalı hatadır: A16.1'in ilk turunda işler yeşilken aranan
hata hiç bulunmamıştı.

## Karar

### JUnit (`reporting/junit.py`)
- Eşik (`--fail-on`) ve üstündeki **her bulgu ayrı bir başarısız testtir**. TDD kategori başına tek test diyordu; CI
  arayüzleri testin yalnızca ilk hatasını gösterdiği için öteki bulgular görünmezdi.
- Eşik üstü bulgusu olmayan alan (kararlılık, gizlilik, ağ…) tek bir geçen testtir.
- **Denenmeyen alan `skipped` olur**, geçmez: ağ yakalama kapalıysa `ağ`, yetki testi kapalıysa `yetkilendirme`.
- Yarıda kalan koşu `error`dur ve hiçbir alan geçmiş sayılmaz. Bunun için rapora `run.reason` eklendi.
- XML'de bulunamayan karakterler değiştirilir: payload'lar ve uygulama metinleri bunları taşır.

### Bastırma (`core/suppressions.py`)
- Kural (joker olabilir) ya da parmak izi; `match` ile daraltılır. `reason` zorunlu, `expires` isteğe bağlı (gün dahil).
  Her şeyi bastıran desen ve bilinmeyen alan reddedilir. Dosya koşudan **önce** okunur.
- **Olay günlüğü değişmez**: bastırma rapor kurulurken uygulanır. Bulgu raporda gerekçesiyle ayrı bölümdedir; şiddet
  dağılımına, çıkış koduna ve JUnit hatalarına katılmaz. Çökme sayısı gibi ölçümler aynı kalır.
- Kurallar koşu dizinine (`suppressions.json`) kopyalanır ve süre koşunun gününe göre değerlendirilir: rapor aylar sonra
  yeniden üretildiğinde aynı çıkar. `aegis report --suppressions` yenisini uygular.
- Süresi dolan kural uygulanmaz ve sınırlamalarda yazar.
- Parmak iziyle bastırma, birleşmiş bulguda (ADR 0027) yalnızca ana parmak izine bakar; yeni bir hata eskisinin arkasına
  saklanmasın.
- `aegis diff` bastırılan bulguyu "kapanan" saymaz, ayrı listeler; `--fail-on-new` onun için düşmez.
- SARIF sonuçlarında yer almaz, `properties.suppressed` içindedir.

### Çıkış kodları
- TDD-1 §18.3'teki tablo. Beklenmeyen istisna artık **2** (araç hatası); Python'un varsayılanı olan 1, "bulgu var" demekti.
- `aegis report` ve `aegis static` geçersiz `--format` ya da eksik koşu dizini için 2 yerine 3 (yapılandırma hatası) döner.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Bastırılan bulguyu hiç yazmamak | Neyin gizlendiği görünmez; gerekçe ve süre denetlenemez |
| SARIF `suppressions` alanını kullanmak | Yok sayan araçta her bastırılan bulgu yeniden uyarı açar |
| Şiddet tablosunda düşürmek | Bütün uygulamalarda geçerli olur, gerekçesi ve süresi yoktur |

## Sonuçlar

- Parmak izi sürümü değişirse parmak iziyle yazılmış bastırmalar geçersizleşir ve bulgular yeniden görünür.
- Şema: `run.reason`, `suppressed` ve `report.suppressions_file` eklendi; hepsi varsayılanlıdır, `SCHEMA_VERSION` değişmez.
