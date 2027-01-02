# AegisLocal

Android, Windows ve iOS uygulamalarını kendi bilgisayarınızda otomatik deneyen test aracı. Uygulamayı açar, ekranlarını
gezer, alanlara beklenmedik girdiler yazar ve stres uygular. Bulduğu her hatayı kanıtı ve tekrar üretme komutuyla
raporlar. Hiçbir veriyi dışarı göndermez.

**Son sürüm:** v1.6.0 (Android ve Windows masaüstü; iOS'ta statik analiz ve simülatör).

1.6 ile gelenler:

- **Hazır GitHub eylemi:** birkaç satırla APK'yı emülatörde gezer, özeti işin sayfasına yazar ([CI kılavuzu](docs/kullanim/09-ci.md)).
- **Form kaybı (Android):** arka planda kapatılınca ya da tema ve yazı boyutu değişince silinen form metni bulunur.
- **Erişilebilirlik (Android):** ekran okuyucunun adını okuyamadığı düğmeler ve çok küçük dokunma alanları bildirilir.
- **Keşif (Android):** önce hiç denenmemiş öğeye dokunulur; basılı tutma, yana kaydırma ve ses tuşları da denenir.
- **Kendi çizen uygulamalar (Android):** dokunulabilir öğe bildirmeyen ekranlara da dokunulur.
- **Çökmeler (Android):** uygulamanın kendi yakaladığı çökme de bulunur; başlıkta koddaki yeri yazar.
- **Statik analiz:** Android'de 16 KB bellek sayfası ve değiştirilebilir `PendingIntent`, iOS'ta gizlilik bildirimi ve eski SDK.
- **Rapor:** bulgular önce gelir; Android ve iOS bulguları OWASP MASWE numarası taşır.

1.5.1 ile gelenler:

- **Keşif:** araç, kendisini tekrar tekrar uygulama dışına çıkaran düğmeyi bırakır.
- **Daha az yanlış uyarı:** uygulamanın kendi çökme ekranı ve sonradan duran bellek artışı bildirilmez.
- **Windows:** Flutter uygulamasını çökertebilen bir sorgu kaldırıldı.

1.5 ile gelenler:

- **Takılmayan keşif:** açılmayan uygulama baştan başlatılır, çıkışı olmayan ekrandan çıkılır, VPN izin penceresi
  "İptal" ile kapatılır.
- **Windows:** Flutter uygulamalarının ekranında gezilir ve alanlarına yazılır; ekran bazen eksik okunur.
- **Android 16:** oyunların donması ve siyah ekranda kalması bulunur.
- **Daha az yanlış uyarı:** kısa ömürlü yan sürecin kapanması ve Android'in kendi yeniden başlaması uygulama hatası sayılmaz.

1.4 ile gelenler:

- **Reklam kuralı (Android):** internet izni olmayan uygulama reklam izlemeyi teklif ediyor ya da gizlilik metninde reklam
  gösterdiğini söylüyorsa bulunur.
- **Rapor:** araç çok az eylem yapabildiyse rapor bunu yazar; donmada cihazın kendisi de donduysa bulgu "olası" sayılır.
- **Uzun koşu:** araç, "geri" uygulamayı kapattığı hâlde tekrar tekrar geri basmaz.
- **Windows:** yeniden başlatılan uygulamanın loga yazdığı parola başka programın sanılmaz.
- **Daha az yanlış uyarı:** kendini bilerek yeniden başlatan uygulama ve nedenini açıkça yazan hata iletisi bildirilmez.

1.3 ile gelenler:

- **Oyunlar:** düğmeler ekran görüntüsünden bulunur; siyah kalan ve donan ekran, bozulan kayıt dosyası yakalanır.
- **iOS:** statik analiz ve simülatör koşusu.
- **Windows:** ağ yakalama ve ağ kaosu.
- **Android:** parçalı paketler (`.apks`, `.xapk`, `.apkm`, `.aab`), sistemin dosya seçicisi, kanıtlı sızıntı bulguları.
- **Yalnız okuma kipi:** `network.read_only` açıkken aracın bastığı düğmeler gerçek sunucuda kayıt oluşturmaz.

[5 dakikada demo](docs/kullanim/demo.md) · [Kullanım belgeleri](docs/kullanim/README.md) ·
[Windows](docs/kullanim/12-windows.md) · [iOS](docs/kullanim/13-ios.md) · [Bilinen sınırlamalar](docs/yapilanlar.md#bilinen-sınırlamalar) ·
[Değişiklikler](CHANGELOG.md)

## Ne bulur?

| | Android | Windows |
|---|---|---|
| **Kararlılık** | Çökme, native çökme, donma (ANR), takılan ekran | Çökme (.NET ve native), donma, takılan ekran |
| **Kaynak sızıntısı** | Bellek, Activity | Bellek, tutamaç, GDI ve USER nesneleri |
| **Gizlilik** | Log'a ya da diske düz yazılan parola ve girdi | Dosyaya, kayıt defterine, hata ayıklama çıktısına ya da Event Log'a düz yazılan parola |
| **Statik analiz** | APK: manifest ve ağ güvenliği, gömülü sırlar, riskli kod | PE, .NET, MSIX, MSI, Electron: eksik korumalar, gömülü sırlar |
| **Dışarıdan gelen girdi** | Bozuk intent, deep link, provider sorgusu | Bozuk komut satırı, bağlantı (URI), dosya |
| **Ağ** | Şifresiz parola, çift istek, sunucu hatası, bozuk yanıta dayanıklılık | Aynısı, proxy ayarını ortamdan okuyan uygulamalarda; HTTPS çoğu zaman okunamaz |
| **Yetkilendirme** | Başkasının kaydını okuyabilme, kimliksiz erişim | Henüz yok |

iOS'ta çökme, bellek hatası, donma, bellek artışı, form hataları, günlüğe ya da dosyaya yazılan parola ve IPA kuralları
aranır; ağ yakalama yoktur.

Rapor neyin **denenemediğini** de yazar. Her hata her koşuda bulunmaz; temiz bir rapor "hata yok" demek değildir.

## Neyle çalışır?

- **Android:** Android 11–16 (API 30–36) emülatör; API 34 önerilir. API 32 denenmedi. Oyunlarda ve ekranını kendi çizen
  uygulamalarda düğmeler okunamaz; araç önce görüntüde bulduğu düğmelere dokunur, bulamazsa ekranı ızgaraya bölüp dener.
- **Windows:** Windows 11 25H2 ve 26H2, Windows Server 2022 ve 2025. Windows 10 22H2 en iyi çabayla. WPF, WinUI ve
  Win32 uygulamalarının ekranı iyi okunur; WinForms, Electron, Qt, Java ve Flutter kısmen. Oyunlarda ekran okunamaz, araç
  rastgele noktalara dokunarak dener. Tam liste: [destek tablosu](docs/kullanim/12-windows.md#neler-destekleniyor).
- **iOS:** IPA'yı çalıştırmadan incelemek her sistemde olur. Uygulamayı denemek için macOS, Xcode ve simülatör derlemesi
  (`.app`) gerekir. Gerçek iPhone desteklenmez ve keşif yavaştır.

## Hızlı başlangıç

[uv](https://docs.astral.sh/uv/) kurulu olmalı; Python 3.12'yi kendisi indirir. İlk kez kuruyorsanız
[kurulum belgesini](docs/kullanim/01-kurulum.md) izleyin.

```bash
git clone https://github.com/BurakYildizGameDev/aegis-local.git
cd aegis-local
```

### Android

Android SDK ve bir emülatör gerekir ([kurulum](docs/kullanim/01-kurulum.md)). Kurulumsuz seçenek:
[Docker imajı](docs/kullanim/10-docker.md).

```bash
uv sync --extra android --extra network
uv run aegis doctor --platform android
uv run aegis run --platform android --artifact app.apk --duration 300
```

Araç emülatörde sistemin dosya seçicisini de geçer: örnek dosya kaydeder, açar ya da iptal eder. Bunun için koşu boyunca
`Download` klasörüne dört küçük dosya (`aegis-ornek.*`) koyar. Bağlı gerçek telefonda
seçim yapmaz.

### Windows

> **Uyarı:** Araç gerçek masaüstünüzde fareyi ve klavyeyi kullanır, yalıtım yoktur. Koşu bitene kadar bilgisayara
> dokunmayın. Günlük bilgisayarınız yerine sanal makine ya da CI kullanmanız önerilir.

```powershell
uv sync --extra windows
uv run aegis doctor --platform windows
uv run aegis run --platform windows --artifact .\uygulama_klasoru --app-id Uygulama.exe --allow-unisolated --duration 300
```

MSI ya da MSIX dosyası da verilebilir; `--allow-install` ile kurulur, test edilir ve kaldırılır. Yalnız tek kullanımlık
makinede kullanın ([Kurucular](docs/kullanim/12-windows.md#kurucular)).

### iOS

```bash
uv run aegis static --artifact uygulama.ipa          # her sistemde
uv sync
uv run aegis doctor --platform ios                   # yalnız macOS
uv run aegis run --platform ios --artifact Uygulama.app --duration 600
```

### Sonuç

Her koşu `reports/<uygulama>_<zaman>/` klasörüne yazılır; `report.html` dosyasını tarayıcıda açın
([raporu okumak](docs/kullanim/03-raporu-okumak.md)).

## Sık kullanılan komutlar

Windows koşularında `replay` ve `minimize` de `--allow-unisolated` ister.

| Komut | Ne yapar |
|---|---|
| `aegis replay <koşu> --until F-0003 --attempts 3` | Bulguyu yeniden üretir, kaç denemede çıktığını yazar |
| `aegis minimize <koşu> --finding F-0003` | Hatayı üreten adımları kısaltır |
| `aegis diff <eski koşu> <yeni koşu>` | Yeni, kapanan ve süren bulgular |
| `aegis static --artifact <dosya>` | Uygulamayı çalıştırmadan inceler (APK, Windows uygulaması, IPA) |
| `aegis run … --config aegis_setup_flows.yaml` | Giriş gerektiren uygulama ([ilk koşu](docs/kullanim/02-ilk-kosu.md)) |
| `aegis run … --enable-proxy` | Android'de ağ trafiğini de yakalar ([ağ](docs/kullanim/06-ag-kaydi.md)) |
| `aegis authz --run <koşu> --dry-run` | Yetkilendirme testinin planı, istek göndermez ([yetkilendirme](docs/kullanim/08-yetkilendirme.md)) |
| `aegis agent serve …` | Uygulamayı başka bir makinede dener ([uzak ajan](docs/kullanim/11-uzak-ajan.md)) |
| `aegis doctor --restore <koşu>` | Yarıda kalan Windows koşusunun değiştirdiği ayarları geri yükler |

**CI:** `--fail-on high` (varsayılan) bu şiddette bulgu varsa çıkış kodunu 1 yapar. Örnek iş akışları:
[Android](docs/ornekler/github-actions.yml) · [Windows](docs/ornekler/github-actions-windows.yml) ·
[anlatım](docs/kullanim/09-ci.md).

## Üzerinde çalışılanlar

Geliştirme sürüyor. Bugünkü sınırlar ve iyileştirilecek yerler:

- **Yanlış uyarılar:** Hiç denenmemiş 49 uygulamalık son turda, koşu sırasında bulunan 20 uyarının en çok 1'i (%5) yanlıştı;
  önceki turda oran %10'du
  (bilgi düzeyi ve statik uyarılar hariç).
- **Oyunlar:** Araç oyunu oynamaz, yalnız dokunur. İki parmakla dokunma ölçüldü, sırayla dokunmaya üstünlüğü görülmediği
  için eklenmedi ([ADR 0062](docs/adr/0062-iki-parmak.md)).
- **iOS:** Gerçek iPhone ve ağ yakalama yok, keşif yavaş.
- **Windows:** WinForms, Electron, Qt, Java ve Flutter ekranları kısmen okunuyor; yetkilendirme testi yok.

- **Android cihazlar:** Geniş turlar emülatörde ve çoğunlukla açık kaynak uygulamalarla yapıldı; farklı marka gerçek
  telefonlarda denenmedi. Son 497 uygulama koşusunun 14'ü (%2,8) emülatör yanıt vermeyince yarıda kaldı.
- **Takılan keşif:** Az düğmeli uygulamalarda araç bir süre sonra aynı aksiyonları yineliyor.

## Etik kullanım

AegisLocal **kendi uygulamanı** veya yazılı test yetkin olan uygulamaları test etmek için
tasarlanmıştır. Aktif ağ testleri (IDOR, yeniden oynatma) yalnızca `scope.yaml` içinde açıkça
izin verilen hostlara ve doldurulmuş bir yetki beyanıyla çalışır. Sertifika sabitleme veya
root tespiti atlatma hedef değildir.

## Geliştirme ortamı

Gereksinimler: Python 3.12+ ([uv](https://docs.astral.sh/uv/) Python'ı kendisi indirebilir),
Android SDK + emülatör (bkz. [docs/dev-setup-android.md](docs/dev-setup-android.md)), JDK 17+
(yalnızca AegisTarget derlemek için). Windows hedef uygulamaları için .NET SDK 10, Visual Studio C/C++ derleme
araçları ve MSI paketi için WiX 5.

```bash
uv sync --extra dev --extra android --extra network   # geliştirme ortamı (Windows'ta ayrıca --extra windows)
uv run aegis --version
uv run pytest -m "not device and not e2e and not windows and not ios"   # birim + entegrasyon testleri
uv run pytest -m device                 # gerçek emülatör testleri (AegisTarget derlenmiş olmalı)
uv run pytest -m windows                # Windows UI otomasyonu: fareyi/klavyeyi kullanır, yalnızca GitHub
                                        # Windows makinelerinde çalıştırılır (win-driver.yml)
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
| [docs/tdd/4_AegisLocal_Yol_Haritasi_Android.md](docs/tdd/4_AegisLocal_Yol_Haritasi_Android.md) | Android yol haritası: A-Faz 0–17 tamamlandı; sonrası [yapılanlar](docs/yapilanlar.md) |
| [docs/tdd/5_AegisLocal_Yol_Haritasi_Windows.md](docs/tdd/5_AegisLocal_Yol_Haritasi_Windows.md) | Windows yol haritası ve destek matrisi: W-Faz 0–11 ve 13 tamamlandı (Sandbox ertelendi), 12 ve 14 sırada |
| [docs/tdd/1_AegisLocal_TDD_Tam_Proje.md](docs/tdd/1_AegisLocal_TDD_Tam_Proje.md) | Tam proje (Android, Windows, iOS) tasarımı |
| [docs/tdd/3_AegisLocal_Yol_Haritasi_Tam_Proje.md](docs/tdd/3_AegisLocal_Yol_Haritasi_Tam_Proje.md) | Tam proje yol haritası |
| [docs/yapilanlar.md](docs/yapilanlar.md) | Tamamlanan fazların özeti, cihazda öğrenilenler, sınırlamalar |
| [docs/sonraki-platformlar.md](docs/sonraki-platformlar.md) | Android'den sonra: Windows ve iOS kararları, GitHub Actions maliyeti |
| [CHANGELOG.md](CHANGELOG.md) | Ayrıntılı değişiklik günlüğü |
| [docs/adr/](docs/adr/) | Mimari karar kayıtları |

## Çalışma biçimi

Her yol haritası fazı tek bir PR'dır (`phase/aN-...` ya da `phase/wN-...` dalı → `main`). Faz tamamlanma
tanımı Android için Doküman 4 §0.4'te, Windows için Doküman 5 §0.4'tedir; kırmızı çizgiler
`tests/unit/test_red_lines.py` ve `.importlinter` ile, motorun platformdan bağımsızlığı
`scripts/check_platform_neutral.py` ile otomatik denetlenir. Windows UI testleri fareyi ve klavyeyi kullandığı için
yalnızca GitHub Windows makinelerinde koşar.

## Dizin yapısı

```text
src/aegis/        cli · core · engine · oracles · drivers · static · network · evidence · reporting · llm
tests/            unit · contract · integration · e2e · fixtures
test-targets/     bilerek hatalı hedef uygulamalar: android/AegisTarget · windows/AegisTargetWin (WinForms)
                  · windows/AegisTargetNative (C) · backend (FastAPI)
docs/             tdd · adr · schemas · kullanim · ornekler · yapilanlar.md · dev-setup-android.md
scripts/          setup-android-sdk.ps1 · win_acceptance.py · check_platform_neutral.py · config_reference.py
```
