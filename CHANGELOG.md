# Değişiklik günlüğü

Biçim [Keep a Changelog](https://keepachangelog.com/tr/1.1.0/) ve
[Semantic Versioning](https://semver.org/lang/tr/) izler. Sürüm notu şablonu: Doküman 3, Ek B.

## [Unreleased]

### Eklendi
- **A-Faz 0 — Ortam, Depo ve Kararlar**
  - Python proje iskeleti (`src/aegis`, TDD-2 §4.1 paket yapısı), `aegis --version`.
  - Kalite kapıları: ruff, mypy `--strict`, pytest (+ timeout, coverage), import-linter
    (13 sözleşme: §5 katman sınırları, K8 HTTP istemcileri, K9 dış kütüphane adaptörleri),
    pre-commit, pip-audit.
  - `tests/unit/test_red_lines.py`: Doküman 4 Ek B kırmızı çizgilerinin otomatik denetimi.
  - CI: Ubuntu × Python 3.12/3.13 + Windows × 3.12.
  - ADR 0001–0005 ve 0014; ADR şablonu ve dizini.
  - `docs/dev-setup-android.md` ve `scripts/setup-android-sdk.ps1` (Windows SDK/AVD kurulumu).
  - AegisTarget (Android) ve backend (FastAPI) iskeletleri; `expected_findings.yaml` (T01–T18, `planned`).
  - `LICENSE` (MIT).
  - Kurulum betiği mevcut SDK'yı bulur, yalnızca eksik paketleri kurar ve diskte doğrular; yeni Android CLI
    (`android sdk`, `--no-metrics`) ve klasik sdkmanager ile çalışır; `-AcceptLicenses`.

### Değişti (cihaz doğrulamasından)
- AegisTarget `compileSdk` 36 → **37.2**: Compose BOM 2026.12.00 kütüphaneleri 37.1+ şart koşuyor
  (`checkDebugAarMetadata`). `targetSdk 34` ve `minSdk 26` değişmedi.
- Belgeler: cmdline-tools 17093898+ ile `sdkmanager` kullanımdan kalktı (Android CLI'ye yönlendiriyor,
  Windows'ta `;` içeren paket adlarını bölüyor ve yine 0 dönüyor; CLI metrikleri varsayılan açık).

### Değişti
- Tasarım dokümanları `docs/tdd/` altına taşındı ve **v2.1 araştırma revizyonu** uygulandı:
  Python ≥ 3.12, paylaşılan modeller `core`'da, `EVENT_KINDS` + `technical` olay türü,
  `ActionResult.achieved`, `BaseDriver.watch_strings`, uiautomator2 3.x farkları,
  opsiyonel `aegis36` AVD, Windows host notları.

### Şema
- SCHEMA_VERSION: henüz yok (A1'de 1.0), FINGERPRINT_VERSION: henüz yok (A1'de 1)

### Tespit matrisi
- Android: 0/18 (henüz hata enjekte edilmedi)
