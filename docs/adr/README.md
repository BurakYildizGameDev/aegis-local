# Mimari Karar Kayıtları (ADR)

Her ADR `NNNN-baslik.md` biçimindedir ve [0000-sablon.md](0000-sablon.md)'yi izler.
Çekirdek sözleşmeleri (TDD-2 §5) değiştiren her PR bir ADR içermelidir. `docs/schemas/` değişip
hiçbir ADR değişmezse CI başarısız olur (`scripts/check_schema_adr.py`).

| No | Karar | Durum | Faz |
|---|---|---|---|
| [0001](0001-python-pydantic-src-duzeni.md) | Python 3.12+, Pydantic v2 sözleşme modelleri, `src/` düzeni | Kabul edildi | A0 |
| [0002](0002-serilestirilebilir-surucu-arayuzu.md) | Sürücü arayüzü serileştirilebilir; RPC'ye hazır | Kabul edildi | A0 |
| [0003](0003-events-jsonl-tek-kaynak.md) | `events.jsonl` tek gerçek kaynağı; raporlar türetilir | Kabul edildi | A0 |
| [0004](0004-tek-thread-ana-dongu.md) | Ana döngü tek thread; arka plan yalnızca kuyruğa yazar | Kabul edildi | A0 |
| [0005](0005-yetenek-bayraklari.md) | Yetenek bayrakları; platform dalı yasak | Kabul edildi | A0 |
| [0006](0006-oracle-siddet-belirlemez.md) | Oracle şiddet belirlemez; şiddet tablosu yapılandırmada | Kabul edildi | A1 |
| [0007](0007-mitmproxy-ayri-surec.md) | mitmproxy ayrı süreçte (`spawn` + boru); akış kaydı, maskeleme, uç nokta haritası, OpenAPI; kaos eklentisi de aynı süreçte (ADR 0033) | Kabul edildi | A13 |
| [0008](0008-idor-gercek-backend-kapsam-dosyasi.md) | Yetkilendirme testi yalnızca gerçek backend'e ve kapsam dosyasıyla: tek HTTP kapısı, ikinci kullanıcı, canary ve benzerlik kararı | Kabul edildi | A15 |
| 0009 | Ekran soyutlama seviyeleri ve uyarlamalı inceltme | ADR 0020 ile karşılandı | A6 |
| [0010](0010-canary-gizlilik-oracle.md) | Canary tabanlı gizlilik oracle'ları, fuzzer ve depolama taraması | Kabul edildi | A7 |
| 0011 | Windows izolasyonu için ajan mimarisi | Kapsam dışı (tam proje Faz 15) | — |
| 0012 | LLM yalnızca loopback, karar yetkisi yok | Kapsam dışı (tam proje Faz 18) | — |
| [0011](0011-windows-ajan-mimarisi.md) | Windows: hedefle aynı oturumda ajan + JSON-RPC, izolasyon modları (`none`, `remote`, `sandbox`, `hyperv`), Sandbox `wsb` ile, UIA comtypes ile doğrudan | Kabul edildi | W0 |
| [0013](0013-parmak-izi-normalizasyonu.md) | Parmak izi normalizasyonu ve `FINGERPRINT_VERSION` | Kabul edildi | A1 |
| [0014](0014-android-ca-stratejisi.md) | Android CA stratejisi: debug-overrides birincil | Kabul edildi | A0 |
| [0015](0015-paylasilan-modeller-core.md) | Paylaşılan sözleşme modelleri core'da | Kabul edildi | A1 |
| [0016](0016-olay-turu-kaydi.md) | Olay türü kaydı (`EVENT_KINDS`) + `technical` olay türü | Kabul edildi | A1 |
| [0017](0017-watch-strings.md) | Canary eşlemesi için `BaseDriver.watch_strings` | Kabul edildi | A1 |
| [0018](0018-surucu-teknik-bildirimleri.md) | Sürücü teknik bildirimleri: `BaseDriver.drain_notices` | Kabul edildi | A5 |
| [0019](0019-parmak-izi-v2-apk-gomulu-native.md) | Parmak izi sürüm 2: APK'ya gömülü native frame'ler, D8/R8 lambda köprüleri | Kabul edildi | A5 |
| [0020](0020-ekran-soyutlama-kurtarma-setup-flow.md) | Ekran soyutlama motorda, kurtarma merdiveni, setup flow'lar, isteğe bağlı snapshot | Kabul edildi | A6 |
| [0021](0021-stres-modu-surec-olumu.md) | Stres modu, `SYSTEM` komutları ve süreç ölümü + son görevden geri yükleme | Kabul edildi | A8 |
| [0022](0022-kanit-deposu-html-rapor.md) | Kanıt deposu (`evidence` olayı), log penceresi ve tek dosya HTML rapor | Kabul edildi | A9 |
| [0023](0023-activity-sayimi-oncesi-gc.md) | Activity sızıntısı ölçümünden önce zorunlu GC (`run-as kill -10`) | Kabul edildi | A9 |
| [0024](0024-replay-minimizasyon-diff.md) | Replay fazı, ddmin minimizasyonu (ekran adaylarıyla), koşu sonrası `finding_minimized`, diff | Kabul edildi | A10 |
| [0025](0025-apk-statik-analizi.md) | APK statik analizi: core'da sonuç modelleri, `MethodIR` ile kod kuralları, ayrı süreçte zaman sınırı, konum kanıtı, `aegis static` | Kabul edildi | A11 |
| [0026](0026-bilesen-fuzz-fazi.md) | Bileşen fuzz fazı: tipli extra'lar, yeni örnek bayrağı, %10 bütçe, çökmeyi olay zamanıyla bağlama | Kabul edildi | A12 |
| [0027](0027-deep-link-fuzz-birlestirme.md) | Deep link fuzz'ı, açık yönlendirme kanıtı (`.invalid` host), aynı çökmenin yollar arası birleştirilmesi | Kabul edildi | A12 |
| [0028](0028-servis-receiver-provider.md) | Servis, receiver ve provider denemeleri; arka plan kısıtının ayıklanması; statik ↔ dinamik bulgu bağı | Kabul edildi | A12 |
| [0029](0029-cihazin-proxyye-baglanmasi.md) | Cihazın proxy'ye bağlanması: trafiğin sahibi, yakalamanın doğrulanması, reddeden adresin geçirilmesi, `release_network` | Kabul edildi | A13 |
| [0030](0030-ag-oraclelari-ui-ag-korelasyonu.md) | Ağ oracle'ları: maskeleme öncesi denetimler, akış–aksiyon korelasyonu, üçüncü taraf tanımı, stres önceliği | Kabul edildi | A13 |
| [0031](0031-sistem-ca-yalnizca-hedef-uygulamaya.md) | Release build'in HTTPS'i: CA yalnızca hedef uygulamanın süreçlerine sistem CA'sı gibi bağlanır; `apex_inject` kalkar | Kabul edildi | A13 |
| [0032](0032-wireguard-yakalama.md) | WireGuard tüneli: proxy ayarını yok sayan uygulamalar, tünelin yalnızca hedef uygulamayı kapsadığının doğrulanması, `10.0.2.2` | Kabul edildi | A13 |
| [0033](0033-ag-kaosu-ve-cevrimdisi-oynatma.md) | Ağ kaosu: uç nokta başına tohumlu kural sırası, çökmenin bozuk yanıta bağlanması, bozulmanın replay'de sabitlenmesi; kayıttan çevrimdışı oynatma | Kabul edildi | A14 |
| [0034](0034-fuzz-sozlugu.md) | Fuzz sözlüğü: uygulamanın DEX karşılaştırmalarındaki ve native kütüphanelerindeki sabitler girdi olarak denenir; adı tanınmayan gönder düğmesi | Kabul edildi | A16 |
| [0035](0035-junit-bastirma-cikis-kodlari.md) | CI çıktıları: JUnit (denenmeyen alan geçmiş sayılmaz), gerekçeli ve süreli bastırma, çıkış kodları | Kabul edildi | A16 |
| [0036](0036-docker-imaji.md) | Docker imajı kaynaktan derlenir, emülatörü araç yönetir; örnek GitHub Actions iş akışı | Kabul edildi | A16 |
| [0037](0037-sureler-bellek-ayar-referansi.md) | Süre ve bellek `run.json`'da, bütçe aşımı bilgidir; ayar referansı koddan üretilir, etkisiz üç ayar kaldırıldı | Kabul edildi | A16 |
| [0038](0038-gercek-uygulama-turu-duzeltmeleri.md) | Gerçek uygulama turunun düzeltmeleri: GC zorlanamıyorsa Activity sızıntısı aranmaz (root'lu emülatörde `su`), statik kurallarda sabit/karşılaştırma ayrımı, tüm dosyalara erişim izni | Kabul edildi | A17 |
| [0039](0039-genis-tur-duzeltmeleri.md) | Geniş turun düzeltmeleri: başlatıcı intent'i, Activity sızıntısı kararı süreç ömrünün sonunda (`finalize` bağlandı), bellek trendinde ısınma, ağaçsız ekranda donukluk yok | Kabul edildi | A17 |
| [0040](0040-surucu-rpc-protokolu.md) | Sürücü RPC protokolü: uzunluk önekli JSON-RPC 2.0, token'lı el sıkışma, tek istemci, sürücü hatalarının birebir eşlenmesi, dosyaların ayrı kanalda aktarımı | Kabul edildi | W1 |
| [0041](0041-windows-yapilandirma-ve-ortam.md) | Windows yapılandırması, build tabanlı sürüm algılama ve doctor ortam özeti; sürücü W4'e kadar açık hatayla durur | Kabul edildi | W2 |
| [0042](0042-windows-surucusu.md) | Windows sürücüsü: tek MTA iş parçacığında zaman sınırlı UIA okuma, hedef süreç kümesi ve pencere sahipliği, girdinin yalnızca hedef pencereye gitmesi, başlatma biçimleri, `--allow-unisolated` | Kabul edildi | W4 |
| [0043](0043-windows-cokme-donma.md) | Windows çökme, donma ve çıkış nedeni: `ntstatus`, Event Log 1000/1026/1002, `CRASH_EVENTS`/`EXIT_REASON`, `IsHungAppWindow`/`SendMessageTimeout` → `ANR`, guard'lı WER, UAC manifest uyarısı, .NET/native parmak izi, yarıda kalan koşu geri yükleme | Kabul edildi | W5 |
| [0044](0044-windows-telemetri-gizlilik.md) | Windows telemetri ve gizlilik: handle/GDI/USER sayaçları, `PERF-HANDLE-001`, AppData/TEMP/`HKCU` depolama taraması (`registry`), `OutputDebugString` ve Event Log canary kanalları | Kabul edildi | W6 |
| [0045](0045-windows-statik-analiz.md) | Windows statik analizi: `static/windows` (pefile, dnfile, olefile), kendi ikilisi/çalışma zamanı ayrımı, `STATIC-WIN-001…016`, MSIX/Electron/MSI, Linux'ta aynı sonuç, `DynamicHints.file_types` | Kabul edildi | W7 |
| [0046](0046-windows-saldiri-yuzeyi-stres.md) | Windows saldırı yüzeyi ve stres: argüman/URI/dosya fuzz'ı (`WinSurfaceFuzzer`, `EntryPoints`), deny listesi, kayıt guard'ı, `resize`/`dpi_change`/`theme_toggle`/`second_instance`/`paste`, iş nesnesi bellek sınırı | Kabul edildi | W8 |
| [0047](0047-windows-uygulama-turleri-gercek-tur.md) | Windows uygulama türleri, kör mod ve gerçek uygulama turu: K-4 listesi (10 uygulama, SHA sabit), `ScreenState.viewport` ile pencere içi ızgara, anlamlı ağaç, `ui_frameworks`, `chromium_accessibility`, ağaç kalitesi ölçümü, .NET IL sözlüğü | Kabul edildi | W9 |
| [0048](0048-kesif-kapsami-ve-java-access-bridge.md) | Keşif kapsamı, statik analiz hızı, belirsiz kurallar ve Java Access Bridge (W9b) | Kabul edildi | W9b |
| [0049](0049-windows-kurucular.md) | Windows kurucuları: `--allow-install`, MSI/MSIX kurma ve kaldırma, ajan paketi | Kabul edildi | W11 |
| [0050](0050-windows-ag-yakalama.md) | Windows ağ yakalama: proxy yalnız başlatılan uygulamanın ortamına verilir, makine ayarı değişmez | Kabul edildi | W13 |
| [0051](0051-ios-statik-analiz.md) | iOS statik analizi: `.ipa`/`.app`, bağımlılıksız Mach-O okuyucu, `STATIC-IOS-001…014`, macOS gerekmez | Kabul edildi | 19a |
| [0053](0053-parcali-paketler.md) | Parçalı Android paketleri: `.apks`/`.xapk`/`.apkm` açma, cihaza uyan parçaların seçimi, `.aab` için bundletool | Önerildi | A18 |
| [0054](0054-dosya-secici.md) | Android dosya seçicisinden geçme: kaydet, dosya aç, klasör ver; sırayla tamamlama ve iptal, fiziksel cihazda hep iptal | Önerildi | A22 |
| [0052](0052-ios-simulator-surucusu.md) | iOS simülatör sürücüsü: `simctl` + hazır WebDriverAgent, süreçten kapanma, hata çıktısı ve `.ips`, `sample` ile donma, `normalize_apple_stack` | Önerildi | 19b |
| [0055](0055-parola-tekrari.md) | "Parola tekrarı" alanı eşinin değerini alır; uymayan tekrar form başına bir kez denenir | Önerildi | 21m |
| [0056](0056-oyunlarda-gorsel-gezinme.md) | Oyunlarda görüntüyle gezinme: bölge bulma, yerleşime göre ekran kimliği, ızgaradan önce düğmeler | Önerildi | 22a |
| [0057](0057-bos-kalan-oyun-ekrani.md) | Boş kalan oyun ekranı (`UX-BLANK-001`): daha önce içerik göstermiş pencere tek renk kalırsa | Önerildi | 22b |
| [0058](0058-donmus-oyun-goruntusu.md) | Donmuş oyun görüntüsü (`UX-FREEZE-001`), kareler oyunun yüzeyinden sayılır; kare hızı kuralı yok | Önerildi | 22b |
| [0059](0059-oyun-hareketleri.md) | Oyunlarda sürükleme ve basılı tutma: denendi, görülen ekranı artırmadı, eklenmedi | Reddedildi | 22c |
| [0061](0061-sizintiyi-kim-tutuyor.md) | Activity sızıntısı bellek dökümüyle doğrulanır: ekranı uygulama mı, Android mi tutuyor | Önerildi | 22d |
| [0062](0062-iki-parmak.md) | Oyunlarda iki parmakla dokunma: denendi, sırayla basmaya üstünlüğü görülmedi, eklenmedi | Reddedildi | 22c |
| [0060](0060-kayit-dosyasi.md) | Arka planda kapatılınca bozulan kayıt dosyası (`STAB-SAVE-001`): önce, ölünce ve yeniden açılınca bakılır | Önerildi | 22b |
| [0063](0063-yavas-cihaz-ve-reklam-teklifi.md) | Cihazın kendisi donduysa uygulama donması `possible`; az eylemli koşu uyarısı; internetsiz uygulamada reklam teklifi (`UX-ADS-001`) | Önerildi | 23a |
| [0064](0064-geri-dongusu-ve-yanlis-uyarilar.md) | Uygulamayı kapatan BACK ekran sınırında yinelenmez; kendini yeniden başlatan uygulama ve nedenini yazan hata iletisi bildirilmez | Önerildi | 23d |
| [0065](0065-cikissiz-ekran.md) | Çıkışı olmayan ekranda uygulama yeniden başlatılır | Önerildi | 24a |
| [0066](0066-acilmayan-uygulama.md) | Açılmayan uygulama için aynı komut tekrarlanmaz | Önerildi | 24b |
| [0067](0067-vpn-izni.md) | VPN izni her zaman reddedilir | Önerildi | 24c |
| [0068](0068-windows-flutter-ve-kor-ekran.md) | Windows'ta Flutter ekranı beklenir, kör ekranda uygulama kapatılmaz | Önerildi | 24d |
| [0069](0069-flutter-erisilebilirlik-cokmesi.md) | Flutter'ın erişilebilirlik çökmesi tetiklenmez, kalanı "olası" sayılır | Önerildi | 25b |
| [0070](0070-besinci-kor-tur.md) | Uygulamadan çıkaran düğme bırakılır, çökme ekranı ve duran bellek bildirilmez | Önerildi | 25c |
| [0071](0071-form-ornek-dosya-ozel-izin.md) | Gönder düğmesi metin yazıldıktan sonra seçilir, emülatöre örnek dosyalar konur, üç özel izin baştan verilir | Önerildi | 26b |
| [0072](0072-kacan-donma-ve-ag-kaosu.md) | Ölçüm aralığına düşen donma bildirilir, elenen istek kaynağı ekranına gelinince kullanılır | Önerildi | 26c |
| [0073](0073-bos-ekranda-bekle.md) | Bomboş ekranda döndürmek yerine içerik beklenir | Önerildi | 26h |
| [0074](0074-yana-kaydirma.md) | Yana kayan sayfalar da kaydırılır | Önerildi | 26k |
| [0075](0075-ana-ekran-hareketi.md) | Kaydırma ana ekran hareketinin alanından başlamaz | Önerildi | 26o |
| [0077](0077-kilitlenen-cihaz.md) | Kilitlenen cihazda koşu yarıda kalmış sayılır | Önerildi | 26r |
| [0078](0078-emulator-cizim-ayari.md) | Uygulama turunda ölen emülatör diğer çizim yoluyla yeniden denenir | Önerildi | 26t |
| [0079](0079-fotograf-secici-bluetooth.md) | Fotoğraf seçiciden ve Bluetooth sorusundan geçilir | Önerildi | 26u |
| [0081](0081-takilan-kesif.md) | Takılan keşif, bileşen fazında açılan sayfalardan sürer | Önerildi | 26y |
| [0083](0083-once-yeni-oge.md) | Keşif önce hiç görülmemiş öğeyi dener | Önerildi | 28b |
| [0084](0084-sizinti-kaniti-hemen.md) | Sızıntı kanıtı başka aksiyondan önce toplanır | Önerildi | 28c |
| [0085](0085-basili-tutma.md) | Keşif dokunulabilen öğeyi basılı da tutar | Önerildi | 28d |
| [0087](0087-emulator-cizim-secimi.md) | Emülatörün çizim yolu ayarlanabilir, ölümü adıyla söylenir | Önerildi | 28g |
| [0094](0094-adsiz-dugme.md) | Adı olmayan düğmeler bildirilir (`UX-A11Y-001`) | Önerildi | 30 |
| [0097](0097-dokunma-alani.md) | Küçük dokunma alanları bildirilir (`UX-A11Y-002`) | Önerildi | 33 |
| [0098](0098-dis-olcum.md) | Araç, başkasının seçtiği bilinen çökmelerde Monkey ile karşılaştırılır | Önerildi | 35 |
| [0099](0099-donanim-tuslari-ve-acra.md) | Keşif donanım tuşlarını dener, ACRA'nın yakaladığı çökme günlükten okunur | Önerildi | 36 |
| [0100](0100-hazir-github-eylemi.md) | Başka projeler aracı hazır GitHub eylemiyle çalıştırır | Önerildi | 37 |
| [0101](0101-maswe-numaralari.md) | Bulgular OWASP MASWE numarası taşır | Önerildi | 38 |
| [0102](0102-pendingintent-ve-imza-boslugu.md) | Değiştirilebilir `PendingIntent` bildirilir; kod kuralları gerçek DEX imzasını tanır | Önerildi | 39 |
| [0103](0103-replay-kalici-durum.md) | Replay, hatanın bağlı olduğu kayıtlı veriyi de yeniden kurar | Önerildi | 40 |
| [0104](0104-yazilamayan-alan.md) | Elle yazmaya kapalı alana metin yazılmaz | Önerildi | 44 |
| [0105](0105-sayi-alani.md) | Sayı alanına yazı klavye yolundan girer | Önerildi | 45 |
| [0093](0093-ayar-degistir-geri-al.md) | Stres fazı sistem ayarını değiştirip geri alır | Önerildi | 29c |
| [0095](0095-ios-magaza-denetimi.md) | iOS paketinde gizlilik bildirimi, SDK ve en düşük sürüm denetlenir (`STATIC-IOS-015…017`) | Önerildi | 31 |
| [0096](0096-yavas-acilis.md) | Yavaş soğuk açılış bildirilir (`PERF-START-001`) | Önerildi | 32 |
| [0092](0092-form-metni-kaybi.md) | Süreç ölünce kaybolan form metni bildirilir (`STAB-STATE-001`) | Önerildi | 29b |
| [0090](0090-kendi-cizen-ekran.md) | Dokunulabilir öğe bildirmeyen ekrana ızgarayla dokunulur | Önerildi | 28m |
| [0089](0089-kaosta-denenmemis-uc-nokta.md) | Ağ kaosunda denenmemiş uç nokta önce gelir | Önerildi | 28k |
| [0091](0091-uygulamanin-yakaladigi-cokme.md) | Uygulamanın kendi yakaladığı çökme çökme sayılır | Önerildi | 28n |
| [0088](0088-kaos-cokmesinin-sureci.md) | Yeniden başlatmanın hemen ardındaki çökme eski sürecindir | Önerildi | 28j |
