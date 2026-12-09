# 0018 — Sürücü teknik bildirimleri: `BaseDriver.drain_notices`

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-09 |
| **Faz** | A-Faz 5 |
| **İlgili** | TDD-2 §6.7 (log akışı yeniden başlatma), §6.8; ADR 0002, ADR 0003, ADR 0017 |

## Bağlam

Android sürücüsünün log okuyucuları akış koparsa (adb yeniden bağlandı, `adb kill-server`)
üstel geri çekilmeyle yeniden başlar. Bu aralıkta olay kaçırılmış olabilir; TDD-2 §6.7 bunun
`technical` olayı (`name=log_stream_restarted`) olarak günlüğe yazılmasını ve raporda sınırlama
olarak görünmesini ister. Ama sürücü günlüğe yazamaz (yalnızca orkestratör yazar, ADR 0003/0004)
ve `drain_events()` yalnızca `DeviceEvent` döndürür. Bir akış kopması cihaz olayı değildir;
`DeviceEventType`'a "technical" eklemek oracle'ların gördüğü olay modelini kirletir.

## Karar

`BaseDriver`'a soyut **olmayan** bir metot eklenir:

```python
def drain_notices(self) -> list[dict[str, Any]]:
    """Son çağrıdan bu yana biriken teknik bildirimler ({"name": ..., ...}). BLOKLAMAZ."""
    return []
```

- Orkestratör `drain_events()` ile aynı noktalarda çağırır ve her bildirimi `technical` olayı
  olarak yazar. Bildirimler oracle'lara gitmez.
- Değerler JSON'a serileştirilebilir olmalıdır (ADR 0002); `name` alanı zorunludur.
- Rapor oluşturucu bilinen adları (`log_stream_restarted`, `exit_info_unavailable`) sınırlamaya
  çevirir.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| `DeviceEventType.TECHNICAL` | Oracle'ların gördüğü cihaz olayı modelini kirletir; şema değişikliği |
| Sürücünün `EventWriter`'a doğrudan yazması | Tek yazar kuralını (ADR 0003/0004) ve RPC uyumunu bozar |
| Bildirimleri `TelemetrySnapshot.metrics`'e gömmek | Örnekleme aralığına bağlı; olay zamanı kaybolur |

## Sonuçlar

- Mevcut sürücüler (fake) değişmeden uyumludur.
- Android sürücüsü akış yeniden başlatmalarını ve exit-info okunamamasını bu yolla bildirir.
