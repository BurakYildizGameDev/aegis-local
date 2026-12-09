# AegisLocal

Yerel-öncelikli güvenlik, stres ve kaos testi orkestratörü. Bir APK'yı yerel Android
emülatöründe kurar; statik analiz, ekran keşfi, girdi fuzzing'i, stres, ağ kaosu ve
yetkilendirme (IDOR) testlerini **tek bir olay zaman çizelgesinde** birleştirir ve her
bulguyu kanıt + tekrar üretme komutuyla raporlar.

> **Durum:** geliştirme aşamasında (A-Faz 0). Henüz kullanılabilir bir test koşusu yok.

## Etik kullanım

AegisLocal **kendi uygulamanı** veya yazılı test yetkin olan uygulamaları test etmek için
tasarlanmıştır. Aktif ağ testleri (IDOR, yeniden oynatma) yalnızca `scope.yaml` içinde açıkça
izin verilen hostlara ve doldurulmuş bir yetki beyanıyla çalışır. Sertifika sabitleme veya
root tespiti atlatma hedef değildir. Hiçbir veri dışarı gönderilmez.

## Geliştirme ortamı

Gereksinimler: Python 3.12+ ([uv](https://docs.astral.sh/uv/) Python'ı kendisi indirebilir),
Android SDK + emülatör (bkz. [docs/dev-setup-android.md](docs/dev-setup-android.md)), JDK 17+
(yalnızca AegisTarget derlemek için).

```bash
uv sync --extra dev --extra android     # geliştirme ortamı
uv run aegis --version
uv run pytest                           # birim testleri
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports                     # katman sınırları (.importlinter)
uv run pre-commit install               # commit öncesi kontroller
```

## Dokümanlar

| Doküman | İçerik |
|---|---|
| [docs/tdd/2_AegisLocal_TDD_Android.md](docs/tdd/2_AegisLocal_TDD_Android.md) | Android teknik tasarımı (bu sürümün dayanağı) |
| [docs/tdd/4_AegisLocal_Yol_Haritasi_Android.md](docs/tdd/4_AegisLocal_Yol_Haritasi_Android.md) | Android yol haritası: A-Faz 0–16 |
| [docs/tdd/1_AegisLocal_TDD_Tam_Proje.md](docs/tdd/1_AegisLocal_TDD_Tam_Proje.md) | Tam proje (Android + Windows + iOS) tasarımı |
| [docs/tdd/3_AegisLocal_Yol_Haritasi_Tam_Proje.md](docs/tdd/3_AegisLocal_Yol_Haritasi_Tam_Proje.md) | Tam proje yol haritası |
| [docs/adr/](docs/adr/) | Mimari karar kayıtları |

## Çalışma biçimi

Her yol haritası fazı tek bir PR'dır (`phase/aN-...` dalı → `main`). Faz tamamlanma tanımı
Doküman 4 §0.4'tedir; kırmızı çizgiler (Ek B) `tests/unit/test_red_lines.py` ve
`.importlinter` ile otomatik denetlenir.

## Dizin yapısı

```text
src/aegis/        cli · core · engine · oracles · drivers · static · network · evidence · reporting · llm
tests/            unit · contract · integration · e2e · fixtures
test-targets/     android/AegisTarget (bilerek hatalı hedef uygulama) · backend (FastAPI)
docs/             tdd · adr · dev-setup-android.md
scripts/          setup-android-sdk.ps1
```
