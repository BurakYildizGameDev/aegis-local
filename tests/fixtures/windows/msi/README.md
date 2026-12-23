# MSI test örnekleri (ADR 0045)

`msi.py` birim testleri içindir; kurulmaz, çalıştırılmaz.

- `aegis-test-mszip.msi`: `kurulum-mszip.wxs` + `config.ini` + `readme.txt`, WiX 5.0.2 ile
  `CompressionLevel="mszip"` (gömülü CAB MSZIP, tür 0x1).
- `aegis-test-high.msi`: aynı kaynak, `CompressionLevel="high"` (gömülü CAB LZX:21, tür 0x1503) → LZX açıcı sınaması.

İkisinde de `ElevatedCmd` özel eylemi `Execute="deferred" Impersonate="no"` (tür 34 + 0x400 + 0x800 →
`STATIC-WIN-015`), `PlainCmd` ise yükseltilmemiş (bulgu yok). `config.ini` sahte bir AWS anahtarı içerir
(`STATIC-SECRET-AWS`).

Yeniden üretmek için (`high` için wxs'teki `CompressionLevel`'i değiştirin):

```powershell
wix build kurulum-mszip.wxs -arch x64 -o aegis-test-mszip.msi
```
