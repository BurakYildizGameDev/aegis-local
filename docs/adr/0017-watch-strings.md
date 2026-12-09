# 0017 — Canary eşlemesi için `BaseDriver.watch_strings`

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-09 |
| **Faz** | A-Faz 1 |
| **İlgili** | TDD-2 §5 "Platform Sürücü Arayüzü", §6.7; TDD-1 §8.4; ADR 0002, ADR 0010 (A7) |

## Bağlam

Gizlilik oracle'ları (PRIV-LOG-*) girilen canary değerlerinin cihaz loglarında görünüp
görünmediğine bakar. Logcat saniyede binlerce satır üretir; tüm ham log satırlarını
`device_event` olarak sürücü arayüzünden geçirip motorda aramak hem pahalıdır hem de
`events.jsonl`'ı şişirir. Arama sürücünün log okuyucusunda yapılmalı, ama sürücü hangi
değerleri arayacağını bilmez.

## Karar

`BaseDriver`'a soyut **olmayan** bir metot eklenir:

```python
def watch_strings(self, values: tuple[str, ...]) -> None:
    """Cihaz loglarında aranacak dizeleri bildirir. Eşleşmeler DeviceEvent(LOG_MATCH)
    olarak drain_events() ile döner. Her çağrı listeyi tamamen değiştirir."""
```

- Varsayılan uygulama hiçbir şey yapmaz; log okuyamayan sürücüler değişmeden uyumlu kalır.
- Motor her yeni canary ürettiğinde tam listeyi gönderir (fark değil): sürücü durumsuz kalır ve
  replay'de aynı çağrı dizisi aynı sonucu verir.
- Argüman ve dönüş tipleri serileştirilebilir (ADR 0002).

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Tüm log satırlarını `drain_events()` ile motora taşımak | Bant genişliği ve günlük boyutu; RPC sürücülerde (ADR 0002) pahalı |
| `add_watch` / `remove_watch` | Durum senkronizasyonu ve replay karmaşıklığı |
| Soyut metot | Her sürücü (fake dahil) boş gövde yazmak zorunda kalır |

## Sonuçlar

- Android sürücüsü (A5, `logcat.py`) eşleşmeyi log okuyucu thread'inde yapar ve yalnızca
  eşleşen satırları kuyruğa yazar (ADR 0004).
- Canary'ler kısa ve benzersiz biçimli (`AGC-...`) olduğundan alt dize araması yeterlidir.
