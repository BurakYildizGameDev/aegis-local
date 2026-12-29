# 0080 — Dokunulacak öğesi olmayan ekrana ızgarayla dokunulur

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-29 |
| **Faz** | 26w |
| **İlgili** | ADR 0068 (tahmini dokunma yerleri), ADR 0073 (bomboş ekran) |

## Bağlam

Dokunmayı kendi işleyen görünümler (oyun tahtası, çizim alanı) Android'in ağacında "tıklanabilir" görünmez.
Ağaç yine de öğe bildirdiği için ekran kör sayılmıyor, ızgara devreye girmiyordu. Geriye yalnız döndürme ve
uzun basma kalıyordu. 372 uygulama kaydının 25'inde bu ekranlarda en az altı boş aksiyon var:

| Uygulama | Ekran | Boş aksiyon |
|---|---|---|
| SolitaireCG | yalnız uzun basılabilen tahta | 256 |
| Track & Graph | tek satır yazı | 162 |
| Block'Buster | 148 öğeli tahta, hiçbiri tıklanabilir değil | 56 |

## Karar

Ekranın bütün adayları döndürme, geri ve uzun basmadan ibaretse, her biri doyduktan sonra ekran ızgara stratejisine
bırakılır. Izgaranın pencere başına sınırı (16 karar, verimsizse yarısı) burada da geçerlidir.

## Sonuçlar

- Tuşu ya da bağlantısı olan ekranlar değişmez. Yalnız kaydırılabilen ekranlar da değişmez.
- Gerçekten yalnız yazı gösteren ekranda dokunuşlar boşa gider; önceden döndürmeler boşa gidiyordu.
