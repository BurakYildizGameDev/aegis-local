# 4. Sık sorunlar

**`aegis doctor` "hızlandırma yok" diyor.**
- Windows'ta "Windows Hypervisor Platform" özelliğini açıp bilgisayarı yeniden başlatın.
- Linux'ta kullanıcınızı `kvm` grubuna ekleyin: `sudo usermod -aG kvm $USER`, sonra oturumu kapatıp açın. `/dev/kvm` hiç
  yoksa BIOS/UEFI'de sanallaştırmayı açın.

Hızlandırma olmadan emülatör kullanılamayacak kadar yavaştır.

**Koşu "preflight_blocked" ile hemen bitti.**
- Cihaz bulunamadı ya da birden çok cihaz bağlı. Doğru cihazı `--device emulator-5554` ile seçin ya da
  AegisLocal'ın emülatörü kendisi başlatması için `--avd aegis34` verin.
- Ayrıntı için `aegis doctor` çalıştırın.

**Koşu "not_launchable" ile bitti.**
- Uygulamanın başlatıcı simgesi yok: yalnızca hızlı ayar kutucuğu, duvar kâğıdı, klavye ya da widget olarak
  çalışıyor. AegisLocal onu kurar ve statik analizini yapar, ama açacak ekranı olmadığı için keşfedemez. Raporda
  yalnızca statik bulgular vardır; çökme, bellek, gizlilik ve ağ bulguları aranmamıştır.

**Uygulama giriş ekranında kalıyor, hiçbir ekran keşfedilmiyor.**
- Setup flow gerekiyor; bkz. [İlk koşu](02-ilk-kosu.md#giriş-gerektiren-uygulamalar).
- Akış başarısız olduysa raporun sınırlamalar bölümünde "Setup flow … başarısız oldu" yazar ve sebebi
  de belirtilir: öğe bulunamadı ya da beklenen ekran gelmedi.

**Ekran görüntüleri siyah.**
- Uygulama ekranı `FLAG_SECURE` ile koruyor olabilir (ödeme ve parola ekranlarında yaygın). Bu bir hata
  değildir; kanıt açıklamasında not edilir. Ekran içeriği UI ağacı kanıtında görülebilir.

**"Depolama okunamadı" sınırlaması.**
- APK `debuggable` değil, yani release derlemesi. Depolama incelemesi için debug derlemesiyle koşun.

**"Emülatör süreci koşu sırasında kapandı" uyarısı.**
- Bazı uygulamalar emülatörün çizim yolunu çökertir. Yapılandırmada çizim yolunu değiştirip yeniden koşun:

  ```yaml
  platform:
    android:
      emulator_gpu: swangle_indirect
  ```

- Bu yol başka uygulamalarda daha çok çöker; yalnız bu uyarıyı gördüğünüz uygulama için kullanın.
- Ayar, aracın `--avd` ile kendi başlattığı emülatörde geçerlidir. Emülatörü siz açıyorsanız `-gpu swangle_indirect` verin.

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

**Raporda HTTPS içeriği yok (`NET-TLS-001`).**
- Uygulama proxy'nin sertifikasına güvenmiyor. Debug derlemesine ekleyin:
  [HTTPS için CA](06-ag-kaydi.md#https-için-cayı-debug-builde-ekleyin).
- Sertifikayı ekledikten sonra uygulamayı yeniden derlediğinizden emin olun. Başka bir bilgisayarda (ya da Docker'da)
  üretilmiş sertifika işe yaramaz.

**"Akış yok": ağ açık ama hiç istek görünmüyor.**
- Uygulama cihazın proxy ayarını yok sayıyor olabilir (ör. Flutter):
  [WireGuard](06-ag-kaydi.md#proxy-ayarını-yok-sayan-uygulamalar-wireguard).

**Koşudan sonra emülatörde internet yok.**
- Koşu zorla kapatıldığında proxy ayarı kalmıştır: `aegis doctor --restore reports/<koşu dizini>`.

**Raporda yetkilendirme bölümü yok ya da sonuçlar "sonuçsuz".**
- Test varsayılan olarak kapalıdır: `authz.enabled: true` ve `--enable-proxy` gerekir. Kapsam dosyası eksikse koşu hiç
  başlamaz ve nedenini yazar.
- Açıkken başlamadıysa nedeni raporun sınırlamalarındadır, ör. ikinci kullanıcı giriş yapamadı.

**Koşu çok yavaş.**
- Koşu sonunda `yavaş:` satırları hedefin gerisindeki işlemleri gösterir; ayrıntı `run.json`'daki `timings` bölümündedir.
- Bilgisayar yük altındayken ya da hızlandırma kapalıyken ekran okuma saniyeler sürer. Sonuç yine geçerlidir, yalnızca aynı
  sürede daha az ekran denenir.

**İzin ve çökme pencereleri kapatılamıyor.**
- Cihaz dili İngilizce ya da Türkçe olmalı; `aegis doctor` bunu denetler.

**Disk doluyor.**
- Eski koşu dizinlerini silin. Koşu başına sınırlar: `evidence.max_mb` (500) ve `network.raw_log_max_mb` (200; en çok üç parça).

**Yapılandırma dosyam "Extra inputs are not permitted" diyor.**
- Anahtar yanlış yazılmış, yanlış bölümde ya da kaldırılmış. Geçerli anahtarlar: [ayarlar](ayarlar.md).
