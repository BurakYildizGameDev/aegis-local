# 0006 — Oracle şiddet belirlemez; şiddet tablosu yapılandırmada

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-09 |
| **Faz** | A-Faz 1 |
| **İlgili** | TDD-2 §5 "Oracle Arayüzü", TDD-1 §10; altın kural K6; `core/severity.py`, `config/severity_rules.yaml` |

## Bağlam

Bir bulgunun ne kadar ciddi olduğu kuruma ve uygulamaya göre değişir: bir bankacılık
uygulamasında `STATIC-AND-002` (allowBackup) önemsizken bir oyunda hiç önemsiz olabilir; bir
ekip ANR'leri yayın engeli sayarken diğeri saymaz. Şiddet oracle kodunun içine gömülürse
değiştirmek kod değişikliği ister, iki oracle aynı kurala farklı şiddet verebilir ve
`--fail-on high` eşiğinin anlamı koddan okunamaz hale gelir.

## Karar

- `Oracle.on_event` ve statik kurallar yalnızca `FindingCandidate` üretir: `rule_id` +
  `confidence` (+ açıklama, kanıt istekleri). `FindingCandidate`'te şiddet alanı **yoktur**.
- Şiddet, bulgu yöneticisince `config/severity_rules.yaml`'dan atanır (`SeverityRules.severity_for`).
  Tablo `version: 1` + `rules: {RULE-ID: severity}` biçimindedir; tam ad önce, sonra en uzun
  joker desen (`STATIC-SECRET-*`) eşleşir.
- Her yeni `rule_id` tabloya eklenmelidir; tanımsız kural `KeyError` verir (sessizce `info`
  sayılmaz). Test: `expected_findings.yaml`'daki her kural tabloda tanımlı.
- Bir kuralın birden çok şiddeti olacaksa kural **alt kimlikle** bölünür
  (`STATIC-AND-004` / `STATIC-AND-004-SENSITIVE`, `STATIC-AND-NSC-004` / `-EXPIRED`).

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Oracle şiddeti döndürür, yapılandırma yalnızca geçersiz kılar | İki kaynak: varsayılan kodda dağınık kalır, "bu kural neden HIGH?" sorusu dosya dosya aranır |
| Şiddet `confidence`'tan türetilir | Güven ile etki farklı eksenler: kesin ama önemsiz (INP-LEN-001) ve belirsiz ama kritik bulgular var |
| Kural başına koşullu ifade (`if name contains Debug → medium`) | Yapılandırma dilini karmaşıklaştırır; alt kimlik aynı ifadeyi veri olarak taşır |

## Sonuçlar

- Kullanıcı risk iştahını kod değiştirmeden ayarlar; rapordaki şiddet her zaman tablodan izlenebilir.
- Alt kimlik kullanımı kural sayısını biraz artırır; `aegis diff` parmak izi `rule_id` içerdiği için
  alt kimliğe geçen bir bulgu "kapandı + yeni" görünür (yalnızca kural ilk tanımlanırken).
- Şema etkisi yok (`Finding.severity` raporda kalır; yalnızca atanma yeri belirlendi).
