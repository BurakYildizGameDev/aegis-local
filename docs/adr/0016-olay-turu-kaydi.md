# 0016 — Olay türü kaydı (`EVENT_KINDS`) ve `technical` olay türü

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-09 |
| **Faz** | A-Faz 1 |
| **İlgili** | TDD-2 §5 "Olay Günlüğü Formatı", ADR 0003; `core/events.py`; `docs/schemas/events.schema.json` |

## Bağlam

`events.jsonl` raporların tek kaynağıdır (ADR 0003). Serbest metin `kind` alanı yazım hatasına
(`"device_evnet"`) ve sessizce kaybolan olaylara açıktır. Öte yandan eski bir `aegis report`
sürümü, yeni sürümün yazdığı günlüğü okuyabilmelidir. Ayrıca aracın kendi durumu (log akışı
yeniden başladı, UI dump başarısız, proxy öldü) hiçbir türe uymuyordu ve rapordaki
"sınırlamalar" bölümü için gerekliydi.

## Karar

- `EVENT_KINDS` kapalı bir kümedir: `run_started, phase_changed, screen_observed, action_planned,
  action_performed, telemetry, device_event, network_flow, static_finding, finding,
  finding_minimized, recovery, technical, llm_call, run_finished`.
- **Yazıcı katıdır:** `EventWriter.write` bilinmeyen türü `ValueError` ile reddeder. Yeni tür
  eklemek bu kümeye ekleme + ADR + şema güncellemesi demektir.
- **Okuyucu hoşgörülüdür (ileri uyumluluk):** `EventReader` bilinmeyen türü, bilinmeyen alanları
  ve `v` > 1 satırlarını uyarıyla atlar/okur; yalnızca yarım kalmış **son** satırı (araç kapanırken
  yazılıyordu) uyarıyla yok sayar. Ortadaki bozuk satır hatadır (`EventLogError`).
- `technical`: aracın kendi durumu; `data.name` ile ayrışır (`log_stream_restarted`,
  `ui_dump_failed`, `proxy_died`, `tls_failed_client`, ...). Raporun `limitations` bölümünü besler.
- `finding_minimized`: minimizer (A9) sonucu; orijinal `finding` olayını değiştirmez.
- Dosya yalnızca eklenir; her satırdan sonra `flush`, her 50 satırda `fsync` (yapılandırılabilir);
  yazıcı var olan dosyanın üzerine yazmaz.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| `kind` için `StrEnum` ve okuyucuda da katı doğrulama | Eski okuyucu yeni günlüğü hiç okuyamaz |
| Tür başına ayrı Pydantic modeli (ayrık birleşim) | `data` şemaları fazlara göre büyüyor; A1'de dondurmak erken |
| Aracın durumunu `recovery` içinde taşımak | Kurtarma aksiyonu değil; rapor ayrımı kaybolur |

## Sonuçlar

- `data` içeriği türe göre serbesttir; tür bazlı `data` şemaları ilgili fazlarda eklenir (eklemeli).
- `EVENT_FORMAT_VERSION = 1`; satır yapısını değiştiren değişiklik sürümü artırır.
