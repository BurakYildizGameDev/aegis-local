# 0002 — Sürücü arayüzü serileştirilebilir; RPC'ye hazır

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-09 |
| **Faz** | A-Faz 0 |
| **İlgili** | TDD-2 §5 "Sözleşme Kuralları" 1, "Platform Sürücü Arayüzü"; altın kural K2 |

## Bağlam

Android sürücüsü motorla aynı süreçte çalışabilir. Ama tam projede Windows sürücüsü
Windows Sandbox / Hyper-V içinde bir ajan olarak, iOS sürücüsü macOS'ta çalışacak
(tam proje Faz 15). Arayüz bugünden süreç sınırına uygun tasarlanmazsa o noktada
motorun yeniden yazılması gerekir.

## Karar

`BaseDriver`'ın her metodu yalnızca Pydantic modelleri (veya `str`, `Path`, `frozenset` gibi
düz değerler) alır ve döndürür. Canlı nesneler — soket, `uiautomator2.Device`, `Popen`,
dosya tanıtıcısı — sürücünün dışına çıkmaz. Orkestratör sürücüyü tek thread'den çağırır;
her çağrı zaman aşımlıdır (`DriverTimeout`).

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Sürücünün kütüphane nesnelerini doğrudan döndürmesi | Hızlı başlangıç ama RPC'ye geçişte tüm motor değişir |
| Baştan gRPC/protobuf | Tek platformlu ilk sürüm için aşırı; Pydantic → JSON-RPC geçişi yeterli |

## Sonuçlar

- Tam proje Faz 15'teki RPC katmanı yalnızca bir istemci/sunucu sarmalayıcısıdır; motor değişmez.
- Büyük veriler (ekran görüntüsü) yol olarak döner (`capture_screenshot(dest) -> Path`).
- Sözleşme testi (`tests/contract/test_driver_contract.py`) her sürücüye uygulanır.
