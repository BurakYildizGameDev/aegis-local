# 0013 — Parmak izi normalizasyonu ve `FINGERPRINT_VERSION`

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-09 |
| **Faz** | A-Faz 1 |
| **İlgili** | TDD-2 §5 "Bulgu Parmak İzi"; `core/fingerprint.py`; `tests/unit/core/test_fingerprint.py` |

## Bağlam

Aynı hata bir koşuda onlarca kez tetiklenebilir, farklı koşularda farklı PID, satır numarası,
lambda indeksi ve bellek adresiyle görünür. Tekilleştirme (koşu içi) ve `aegis diff`
(koşular arası "yeni / kapandı") kararlı bir anahtara dayanır. Anahtar fazla ayrıntılıysa aynı
hata çoğalır; fazla kabaysa farklı hatalar birleşir.

## Karar

`fingerprint(rule_id, key) = sha256(rule_id + "|" + key)[:16]`; `key` kural türüne göre normalize edilir:

| Tür | Anahtar |
|---|---|
| Yönetilen çökme | Kök neden istisna sınıfı (son `Caused by:`) + kök nedenin uygulamaya ait ilk 5 frame'i; frame yoksa (`... N more`) ilk bloğunkiler. Satır no, `$lambda$N`, `lambda$m$N`, `$$ExternalSyntheticLambdaN`, anonim `$N` indeksleri atılır; sentetik `access$NNN` frame'leri tamamen atılır; `Suppressed:` blokları (ve içlerindeki `Caused by`) yok sayılır |
| Native çökme | Sinyal adı + ilk 5 `modül!fonksiyon` (yol, adres, `+offset`, `BuildId` atılır) |
| ANR | Sebep kategorisi (input/broadcast/service/provider/other) + ana thread'in ilk 5 frame'i; yoksa Activity |
| Ağ | Yöntem + yol şablonu (`/notes/{id}`, `{uuid}`, `{email}`, `{hex}`, `{token}`; sorgu dizesi atılır) |

`FINGERPRINT_VERSION = 1` rapora ve `run_started` olayına yazılır. Normalize fonksiyonlarının
**çıktısını** değiştiren her değişiklik sürümü artırır ve yeni bir ADR gerektirir. Testler sabit
(golden) anahtar ve hash değerleri içerir; değişiklik bu testleri kasıtlı olarak kırar.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Tüm stack trace'in hash'i | Satır no / derleme farkıyla her sürümde "yeni" bulgu |
| Yalnızca istisna sınıfı | Uygulamadaki tüm NPE'ler tek bulguya çöker |
| Benzerlik tabanlı kümeleme | Deterministik değil; `aegis diff` için kararlı kimlik gerekir |

## Sonuçlar

- `aegis diff` sürümler arası çalışır; yalnızca aynı `FINGERPRINT_VERSION`'lı raporlar
  karşılaştırılır (farklıysa diff uyarır).
- Uygulama paketleri bilinmiyorsa (`app_packages` boş) ilk 5 frame kullanılır; çerçeve frame'leri
  anahtara girer ve farklı hatalar birleşebilir. Motor `AppInfo.app_id`'yi geçirir.
- Yol şablonunda "aynı konumda 5+ farklı değer → `{var}`" kuralı uç nokta haritasının (A13) işidir.
