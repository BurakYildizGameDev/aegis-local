# 0036 — Docker imajı ve örnek GitHub Actions iş akışı

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-14 |
| **Faz** | A-Faz 16 (A16.3) |
| **İlgili** | TDD-1 §22, TDD-2 §3.3, §6.2; ADR 0035 |

## Karar

- **Tek imaj, kaynaktan derlenir** (`docker/Dockerfile`): Python 3.12, SDK araçları, emülatör, `android-34;google_apis;x86_64`
  ve `uv.lock`'taki sürümlerle aegis. Yayımlanmaz: Android SDK lisansı yeniden dağıtıma izin vermez.
- **Emülatörü giriş betiği değil araç yönetir.** Yol haritası "giriş betiği emülatörü başlatıp beklesin" diyordu; `aegis run`
  bunu zaten yapıyor (`avd_name`, açılış beklemesi, kapatma). İmaj yalnızca ortam değişkeniyle AVD adını ve başsız kipi
  verir. Böylece tek bir açılış yolu var ve `run.json`'daki `emulator_owned` doğru kalır.
- Giriş betiğinin işi üç şey: KVM yoksa açıklayıp 4 ile çıkmak, `docker stop`'u Ctrl+C'ye çevirmek (rapor yazılsın), raporları
  bağlanan klasörün sahibine vermek.
- cmdline-tools 12.0'a sabitlendi ve özeti doğrulanır; yeni sürümlerde `sdkmanager` kullanımdan kalktı.
- **Örnek iş akışı aynı imajı kullanır**, ikinci bir kurulum yolu tarif etmez. Komutu `scripts/ci/docker.sh` her cihaz turunda
  gerçek emülatörde çalıştırır: çıkış kodu, dört rapor dosyası, dosya sahipliği, `docker stop`.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| `pip install` + emülatör kuran bir iş akışı | CI'da ayrı bir kurulum yolu; `uv.lock`'taki güvenlik düzeltmesi (tornado) oraya taşınmaz |
| Hazır imaj yayımlamak | SDK lisansı |
| `-read-only` emülatör (TDD-1 §22) | Kapsayıcı zaten her seferinde temiz başlar; salt okunur kip anlık görüntüleri kapatır |

## Sonuçlar

- İmaj her CI çalışmasında yeniden derlenir (sistem imajı indirilir).
- Yalnızca x86_64 Linux + KVM.
