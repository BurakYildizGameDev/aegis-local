# 0019 — Parmak izi sürüm 2: APK'ya gömülü native frame'ler ve D8/R8 lambda köprüleri

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-09 |
| **Faz** | A-Faz 5 |
| **İlgili** | ADR 0013, TDD-2 §6.7 (native çökme ayrıştırma) |

## Bağlam

`extractNativeLibs=false` (AGP varsayılanı) ile paketlenen uygulamalarda native kütüphane APK'dan
doğrudan yüklenir; tombstone frame'i şöyle görünür (API 34 emülatöründe ölçüldü):

```text
#01 pc 00000000000008e8  /data/app/~~x==/com.aegis.target-y==/base.apk!libaegisnative.so (offset 0xc28000) (Java_com_aegis_target_NativeLib_check+152) (BuildId: e808…)
```

Sürüm 1 normalizasyonu ilk parantezi fonksiyon sanıyordu: anahtar
`base.apk!libaegisnative.so!offset 0xc28000` oluyordu. Ofset APK içindeki konumdur ve her derlemede
değişebilir; aynı çökme yeni bir bulgu sayılır, fonksiyon adı da kaybolur.

Aynı ölçümde (T03, API 34) Java tarafında D8'in lambda köprüsü göründü:

```text
at com.aegis.target.EditorFragment.$r8$lambda$QfMwsfY3TKfVsdym0rsTLQf1LOk(Unknown Source:0)
```

`$r8$lambda$` sonrasındaki karma, lambda gövdesinden üretilir; kodda ilgisiz bir değişiklik bile
anahtarı değiştirebilir. Frame yalnızca bir köprüdür; asıl lambda bir üstteki frame'dedir.

## Karar

- `(offset 0x…)` grubu atlanır; fonksiyon adı sonraki parantezden alınır.
- Modül adı `!` işaretinden sonraki kısımdır (`base.apk!libx.so` → `libx.so`).
- Java: `…$r8$lambda$<karma>` frame'leri `access$N` erişimcileri gibi tamamen atılır.
- `FINGERPRINT_VERSION = 2`. Sürüm 1 anahtarları yalnızca bu iki tür frame'de farklıdır; diğer Java,
  ANR ve URL anahtarları değişmez.

Örnek anahtar: `SIGABRT|libc.so!abort|libaegisnative.so!Java_com_aegis_target_NativeLib_check`.

## Sonuçlar

- `aegis diff` (A10) sürüm 1 ile 2 raporlarını karşılaştırmaz (ADR 0013).
- Golden testler: `tests/unit/core/test_fingerprint.py::test_native_apk_embedded_library`,
  `::test_r8_lambda_bridge_dropped`.
