# AegisLocal

Yerel-öncelikli güvenlik, stres ve kaos testi orkestratörü. Bir APK'yı yerel Android
emülatöründe kurar; statik analiz, ekran keşfi, girdi fuzzing'i, stres, ağ kaosu ve
yetkilendirme (IDOR) testlerini **tek bir olay zaman çizelgesinde** birleştirir ve her
bulguyu kanıt + tekrar üretme komutuyla raporlar.

**Ne bulur?**

- **Kararlılık:** çökme, native çökme, ANR, süreç ölümü, bellek artışı, Activity sızıntısı, takılan ekran.
- **Gizlilik:** loga ya da diske düz yazılan parola ve kullanıcı girdisi.
- **APK:** manifest ve ağ güvenliği hataları, gömülü sırlar, riskli kod kalıpları.
- **Dışa açık bileşenler:** bozuk intent, deep link ve provider sorgularıyla çökme, veri sızıntısı, açık yönlendirme.
- **Ağ:** şifresiz giden parola, çift istek, sunucu hataları; istenirse bozuk sunucu yanıtlarına dayanıklılık.
- **Yetkilendirme:** başka kullanıcının kaydını okuyabilme, kimliksiz erişim.

Her bulgunun kanıtı (ekran görüntüsü, stack trace, maskelenmiş log) ve tekrar üretme komutu vardır. Rapor neyin
**denenemediğini** de yazar. Android 11+ (API 30+) emülatörlerinde çalışır; API 34 önerilir.

Başlamak için: [5 dakikada demo](docs/kullanim/demo.md) · [Kullanım belgeleri](docs/kullanim/README.md) ·
[Bilinen sınırlamalar](docs/yapilanlar.md#bilinen-sınırlamalar)

## Hızlı başlangıç

```bash
uv run aegis doctor --platform android                  # adb, emülatör, hızlandırma, cihaz kontrolü
uv run aegis run --platform android --artifact app.apk --duration 120 --avd aegis34
uv run aegis run --platform android --artifact app.apk --duration 600 --config aegis_setup_flows.yaml  # girişli uygulama
uv run aegis doctor --check-clean reports/<koşu_dizini>  # cihaz ayarları koşu öncesiyle aynı mı?
uv run aegis run --platform fake --artifact tests/fixtures/fake_apps/notes.yaml --duration 60  # cihazsız deneme
uv run aegis run --platform android --artifact app-debug.apk --enable-proxy   # ağ yakalamalı koşu
uv run aegis net wireguard --app app-debug.apk           # proxy ayarını yok sayan uygulamalar için tünel
uv run aegis authz --run reports/<koşu_dizini> --dry-run  # yetkilendirme testinin planı (istek göndermez)
docker build -t aegis-local -f docker/Dockerfile .       # kurulumsuz: emülatörlü imaj (docs/kullanim/10-docker.md)
uv run aegis net record                                  # yalnızca ağ kaydı + OpenAPI (--extra network gerekir)
```

Her koşu `reports/<paket>_<zaman>/` altına `report.html`, `report.json`, `findings.json`, `events.jsonl`,
`run.json` ve `evidence/` yazar; `aegis report <koşu dizini>` raporu olaylardan yeniden üretir. `--fail-on high` (varsayılan) bu şiddette bulgu varsa çıkış kodunu 1 yapar (CI için).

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
uv sync --extra dev --extra android --extra network   # geliştirme ortamı
uv run aegis --version
uv run pytest -m "not device and not e2e and not windows"   # birim + entegrasyon testleri
uv run pytest -m device                 # gerçek emülatör testleri (AegisTarget derlenmiş olmalı)
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports                     # katman sınırları (.importlinter)
uv run pre-commit install               # commit öncesi kontroller
```

## Dokümanlar

| Doküman | İçerik |
|---|---|
| [docs/kullanim/](docs/kullanim/README.md) | Kullanım: kurulum, ilk koşu, raporu okumak, sık sorunlar |
| [docs/tdd/2_AegisLocal_TDD_Android.md](docs/tdd/2_AegisLocal_TDD_Android.md) | Android teknik tasarımı (bu sürümün dayanağı) |
| [docs/tdd/4_AegisLocal_Yol_Haritasi_Android.md](docs/tdd/4_AegisLocal_Yol_Haritasi_Android.md) | Android yol haritası: A-Faz 0–16 |
| [docs/tdd/5_AegisLocal_Yol_Haritasi_Windows.md](docs/tdd/5_AegisLocal_Yol_Haritasi_Windows.md) | Windows yol haritası ve destek matrisi: W-Faz 0–14 (geliştiriliyor) |
| [docs/tdd/1_AegisLocal_TDD_Tam_Proje.md](docs/tdd/1_AegisLocal_TDD_Tam_Proje.md) | Tam proje (Android + Windows + iOS) tasarımı |
| [docs/tdd/3_AegisLocal_Yol_Haritasi_Tam_Proje.md](docs/tdd/3_AegisLocal_Yol_Haritasi_Tam_Proje.md) | Tam proje yol haritası |
| [docs/yapilanlar.md](docs/yapilanlar.md) | Tamamlanan fazların özeti, cihazda öğrenilenler, sınırlamalar |
| [docs/sonraki-platformlar.md](docs/sonraki-platformlar.md) | Android'den sonra: Windows ve iOS kararları, GitHub Actions maliyeti |
| [CHANGELOG.md](CHANGELOG.md) | Ayrıntılı değişiklik günlüğü |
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
docs/             tdd · adr · schemas · yapilanlar.md · dev-setup-android.md
scripts/          setup-android-sdk.ps1
```
