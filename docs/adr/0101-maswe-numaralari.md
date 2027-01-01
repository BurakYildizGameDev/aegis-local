# 0101 — Bulgular OWASP MASWE numarası taşır

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2027-01-01 |
| **Faz** | 38 |
| **İlgili** | ADR 0006 (şiddet tablosu), ADR 0003 (rapor olaylardan kurulur) |

## Bağlam

Bulgularda CWE ve MASVS denetim grubu var. MASVS grubu geniştir: `MASVS-PLATFORM-1` hem korumasız bileşeni hem deep link'i
kapsar. OWASP'ın MASWE 1.0 listesi 78 mobil zayıflığa tek tek numara verir ve güvenlik ekipleri raporları bu numarayla eşler.

## Karar

- Eşleme tek yerde, `core/maswe.py` içindedir; oracle'lar ve statik kurallar numarayı bilmez.
- Numara rapor kurulurken eklenir. Böylece eski bir koşu `aegis report` ile yeniden raporlanınca da numara alır.
- Bir kural en çok bir numara alır: bulguyu anlatan en yakın zayıflık.
- MASWE yalnız mobil içindir. Windows ve sahte platform koşularında aynı kural numara almaz.
- `Finding.maswe` isteğe bağlı bir alandır (varsayılanı boş, geriye uyumlu); `report.schema.json` yeniden üretildi.
- `aegis static` koşunun gerçek platformunu olay günlüğüne yazar; önceden EXE ve IPA için de `android` yazıyordu.

## Numara verilmeyen kurallar

Yanlış numara, numarasızlıktan kötüdür. Zayıflık metni okunarak şunlar dışarıda bırakıldı:

- **Sunucu tarafı:** `AUTHZ-*`, `NET-5XX-*`, `NET-REFL-001`. MASWE uygulamanın kendisini anlatır.
- **Olumlu ya da bilgi:** `NET-TLS-001`, `STATIC-AND-NSC-004`, `STATIC-AND-CODE-010`, `STATIC-SECRET-FIREBASE-URL`, `PRIV-LOG-003`,
  `PRIV-STORE-002`.
- **Tam karşılığı yok:** `PRIV-3P-001`, `STATIC-AND-013` (görev yığını), `STATIC-AND-SIG-*`, `STATIC-IOS-012`, `STATIC-IOS-015`.
- **Güvenlik dışı:** kararlılık, performans ve kullanıcı deneyimi kuralları.

## Sınırlar

- `CMP-PROV-001` üç ayrı hatayı bildirir (açık veri, SQL enjeksiyonu, klasör dışı dosya); hepsi MASWE-0018 alır.
- Liste MASWE v1.0.0'a göredir. Beta sürümündeki numaralar farklıdır; yeni sürümde eşleme yeniden gözden geçirilmeli.
