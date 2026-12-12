# 4. Sık sorunlar

**`aegis doctor` "hızlandırma yok" diyor.**
- Windows'ta "Windows Hypervisor Platform" özelliğini açıp bilgisayarı yeniden başlatın.
- Linux'ta kullanıcınızı `kvm` grubuna ekleyin.

Hızlandırma olmadan emülatör kullanılamayacak kadar yavaştır.

**Koşu "preflight_blocked" ile hemen bitti.**
- Cihaz bulunamadı ya da birden çok cihaz bağlı. Doğru cihazı `--device emulator-5554` ile seçin ya da
  AegisLocal'ın emülatörü kendisi başlatması için `--avd aegis34` verin.
- Ayrıntı için `aegis doctor` çalıştırın.

**Uygulama giriş ekranında kalıyor, hiçbir ekran keşfedilmiyor.**
- Setup flow gerekiyor; bkz. [İlk koşu](02-ilk-kosu.md#giriş-gerektiren-uygulamalar).
- Akış başarısız olduysa raporun sınırlamalar bölümünde "Setup flow … başarısız oldu" yazar ve sebebi
  de belirtilir: öğe bulunamadı ya da beklenen ekran gelmedi.

**Ekran görüntüleri siyah.**
- Uygulama ekranı `FLAG_SECURE` ile koruyor olabilir (ödeme ve parola ekranlarında yaygın). Bu bir hata
  değildir; kanıt açıklamasında not edilir. Ekran içeriği UI ağacı kanıtında görülebilir.

**"Depolama okunamadı" sınırlaması.**
- APK `debuggable` değil, yani release derlemesi. Depolama incelemesi için debug derlemesiyle koşun.

**Emülatör zamanla yavaşlıyor.**
- Uzun süre açık kalan emülatörde dokunma gecikmesi artar. Uzun bir koşu serisinden sonra emülatörü
  kapatıp `-no-snapshot` ile yeniden başlatın.

**Koşu yarıda kesildi (elektrik, Ctrl+C), cihaz ayarları değişik kaldı.**
- AegisLocal değiştirdiği her ayarı koşu dizinindeki `device_state_guard.json`'a önceden yazar:

  ```bash
  uv run aegis doctor --check-clean reports/<koşu dizini>   # ayarlar özgün değerinde mi?
  uv run aegis doctor --restore reports/<koşu dizini>       # değilse geri yükle
  ```

- `aegis doctor`, yarım kalmış koşuları da `reports/` altında kendisi bulup uyarır.

**Windows'ta terminalde Türkçe karakterler bozuk görünüyor.**
- Rapor dosyaları her zaman UTF-8'dir; bozulma yalnızca konsol görünümündedir.
- Windows Terminal'de `chcp 65001` ya da `PYTHONIOENCODING=utf-8` ile düzelir.

**Hata bulundu ama tekrar üretemiyorum.**
- Raporda bulgunun **aksiyon zinciri** ve **tohumu** (seed) var. Aynı `--seed` ile koşmak aynı aksiyon
  sırasını üretir. Doğrudan bulguya kadar oynatmak için: `aegis replay <koşu> --until F-000N
  --attempts 5` (setup flow'da sır varsa `--config` ile). Replay raporu hangi adımda ekranın
  kayıttakinden saptığını gösterir.
- Zamanlamaya bağlı hatalar (yarış, döndürme) her seferinde tetiklenmeyebilir. Rapordaki stres
  zamanlamalarına bakın.
