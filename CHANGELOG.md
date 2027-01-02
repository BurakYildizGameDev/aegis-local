# Değişiklik günlüğü

Biçim [Keep a Changelog](https://keepachangelog.com/tr/1.1.0/) ve
[Semantic Versioning](https://semver.org/lang/tr/) izler. Sürüm notu şablonu: Doküman 3, Ek B.

## [Unreleased]

### Düzeltildi
- APK'daki bozuk bir native kütüphane statik analizi durdurmaz; okunamayan dosya raporda sınırlama olarak yazar.
- Kod analizi hatayla durduğunda rapor bunu zaman aşımı diye yazmaz.
- Dizini bozuk APK, `--model` dosyası bozuk uzak ajan ve okunamayan iOS oturum yanıtı anlaşılır hata verir; önceden araç çöküyordu.
- Farklı imzalı eski uygulama kaldırılamazsa neden doğru yazılır; zaten açık olan ayarı açın denmez.
- `--device` ve `--avd`, Android dışındaki platformlarda sessizce yok sayılmaz, reddedilir.
- Windows: Electron paketinin başlığındaki aşırı uzun sayı analizi durdurmaz; .NET'te boş yöntem başvurusu yanlış yönteme bağlanmaz.
- Android: dokununca takvim ya da saat açan, elle yazılamayan alana metin yazılmaz; kullanıcının göremeyeceği çökmeler
  bildirilmez (ADR 0104).
- Android: koşu sonunda uygulama durdurulamasa da cihaz ayarları geri yüklenir; önceden temizliğin kalanı atlanıyordu.
- `adb` yanıt vermezse `aegis doctor` çökmez, sorunu yazar. iOS: kaldırılamayan uygulama simülatör seçimini kilitlemez.
- `aegis replay --config`, koşunun açtığı AVD'yi yine açar; cihaz yoksa "yeniden üretilmedi" yerine engeli yazar (çıkış 4).
- Emülatör açılamazsa neden ekrana yazılır: bulunamayan AVD, eksik sistem kütüphanesi.
- Kurulum belgesi sıfırdan izlenebilir; Windows betiği Android Studio'nun Java'sını kullanır, yoksa kurulum komutunu yazar.
- `aegis replay`, adımı olmayan bulguya (ör. erişilebilirlik) "0/5 yeniden üretildi" demez, nedenini yazar. `--config`'siz
  tekrar artık boşuna "yapılandırma farklı" uyarısı vermez.
- Android: yalnız sayı kabul eden alana harf konmaz; metin klavye yolundan girer, neyin yazılacağına Android karar verir (ADR 0105).

## [1.6.0] - 2027-01-02

Android'de daha çok ekran gezilir, form kaybı ve erişilebilirlik sorunları da bulunur, tarama hazır GitHub eylemiyle çalışır.

### Eklendi
- Android: aracın başlattığı emülatör koşu sırasında kapanırsa nedeni ve çözümü yazılır; çizim yolu `platform.android.emulator_gpu` ile seçilir (ADR 0087).
- Android: arka planda kapatılan uygulama geri açılınca formda yazılan metin kaybolduysa bildirilir (`STAB-STATE-001`, ADR 0092).
- Android: stres fazı sistem temasını ve yazı boyutunu değiştirip geri alır; çökme, donma ve kaybolan form metni bildirilir (`stress.setting_change_probability`, ADR 0093).
- Android statik analizi, 16 KB bellek sayfasını desteklemeyen 64 bit native kütüphaneleri bildirir (`STATIC-AND-NATIVE-002`).
- Android: ekran okuyucunun adını okuyamadığı düğmeler uygulama başına tek bulguda bildirilir (`UX-A11Y-001`, ADR 0094).
- Android: iki kenarı da 48 dp'den küçük dokunma alanları uygulama başına tek bulguda bildirilir (`UX-A11Y-002`, ADR 0097).
- iOS statik analizi eksik gizlilik bildirimini, eski SDK'yı ve çok eski en düşük iOS sürümünü bildirir (`STATIC-IOS-015…017`, ADR 0095).
- Android: soğuk açılışların ortancası 5 saniye ya da üstündeyse bildirilir (`PERF-START-001`, ADR 0096).
- Android: keşif her pencerede ses tuşlarını, açık menülerde yön tuşlarını da dener (ADR 0099).
- Hazır GitHub eylemi: `uses: BurakYildizGameDev/aegis-local@v1.6.0` ile APK'yı emülatörde gezer, özeti işin sayfasına yazar (ADR 0100).
- Android ve iOS bulguları OWASP MASWE 1.0 zayıflık numarasını taşır; HTML, JSON ve SARIF çıktılarında görünür (ADR 0101).
- Android statik analizi, başka uygulamanın değiştirebileceği hedefsiz `PendingIntent`'i bildirir (`STATIC-AND-CODE-013`, ADR 0102).

### Değişti
- Koşu boyunca uygulamanın tek ekranı görüldüyse rapor bunu sınırlama olarak yazar.
- HTML raporda bulgular teknik tablolardan önce gelir, koyu temada bağlantılar okunur, kod parçaları ayırt edilir.

### Düzeltildi
- `aegis replay` ve `aegis minimize`, daha önceki bir başlatmada kaydedilen ayara ya da dosyaya bağlı hataları ve açılışta görülen çökmeleri de yeniden üretir (ADR 0103).
- Herkese açık dosya modu (`STATIC-AND-CODE-009`) ve her adı kabul eden `HostnameVerifier` (`STATIC-AND-CODE-002`) gerçek APK'larda da bulunur; önceden yalnız testlerde çalışıyordu (ADR 0102).
- `aegis static`, Windows ve iOS paketlerinin koşusunu olay günlüğüne Android diye yazmaz.
- Uygulamanın ACRA ile kendi yakaladığı, sistemin kaydetmediği çökme de çökme olarak bildirilir (ADR 0099).
- Stres fazı, çökme anına denk gelen düğmeyi "uygulamadan çıkarıyor" sayıp arkasındaki ekranlardan vazgeçmez; süreç ölümü her formu bir kez denemeden aynı forma dönmez.
- Kaybolan form metni, "Kaydet" gibi bir düğmesi olmayan ya da düğmesinin adı bulunmayan ekranlarda da aranır (ADR 0092).
- Bellekte kalan ekran görülünce kanıt başka dokunuştan önce toplanır; uygulama hemen ardından çökerse sızıntı artık kaybolmaz (ADR 0084).
- Keşif, basılı tutulabilen öğeleri de dener: menü, seçim ve düzenleme ekranları açılır (ADR 0085).
- Keşif önce hiç görülmemiş öğeye dokunur; tanıdık menü düğmeleri, uzun listelerin kalan satırları ve yinelenen ekran döndürmeleri sona kalır (ADR 0083).
- Rapordaki yeniden oynatma komutu koşunun tam yolunu, dolayısıyla bilgisayardaki kullanıcı adını yazmaz.
- Ekranını kendi çizen ve dokunulabilir öğe bildirmeyen uygulamalara da dokunulur; önceden yalnız döndürülüp basılı tutuluyordu (ADR 0090).
- Ağ kaosu önce hiç denenmemiş uç noktaları bozar; bilinen açılış çökmesini yineleyerek kısa fazı tüketmez (ADR 0089).
- Geri tuşu aynı kimlikli başka bir sayfa açtıysa `UX-STUCK-001` bildirilmez ve uygulama boşuna yeniden başlatılmaz.
- Çökme başlığı, çökmenin uygulama kodundaki yerini de yazar (`Sınıf.metot`); aynı istisnanın ayrı çökmeleri listede ayırt edilir.
- Zamanında öne çıkmayan servisin çökmesi raporda `android.app.StackTrace` yerine gerçek istisna adıyla ve servisi başlatan kodla yazılır.
- Kendi çökme ekranını açan uygulamanın çökmesi artık düşük şiddetli "hata metni" değil, çökme (`STAB-CRASH-004`) olarak bildirilir (ADR 0091).
- Bozuk sunucu yanıtından gelen çökme, araç uygulamayı tam o anda yeniden başlatsa da "açılışta çökme" sayılmaz; tek belirsiz çökme sonrakilerin nedenini gizlemez (ADR 0088).
- "Bellek sürekli artıyor" bulgusu artışın Java mı yerel bellek mi olduğunu ve aynı sürede bellekte biriken kapatılmış ekranları yazar.
- Oyun iki ölçümün arasında donarsa da `UX-FREEZE-001` bildirilir (ADR 0072).
- Ağ kaosu fazı, bir süre ulaşamadığı düğmeyi ekranda yeniden görünce kullanır; faz istek göndermeden bitmez (ADR 0072).
- Keşif takılınca uygulamanın dışarıdan açılabilen, henüz gezilmemiş sayfalarından sürer (ADR 0081).
- Android 13+ fotoğraf seçicisinden fotoğraf seçilir, Bluetooth açma sorusu yanıtlanır (ADR 0079).
- Kısa koşuda stres senaryoları arama kutusundan önce veri kaydeden formda denenir.
- Android: sürecin zaten aldığı bellek bildirimi yeniden gönderilmez; bildirim düşerse raporda gerçek neden yazar.
- Manifest'te kapalı bileşenler "dışa açık" diye bildirilmez ve başlatılmaz; adresi kaynak dosyasında duran veri sağlayıcılar sorgulanır.
- Aracın panodan yapıştırdığı metni klavyenin loglaması uygulamanın bulgusu sayılmaz; bir donma iki kez bildirilmez.
- Cihaz kilitlenirse koşu normal bitmiş görünmez: çıkış kodu 2 olur, rapora not düşülür (ADR 0077).
- Android: ekranın altına uzanan listeyi kaydırmak uygulamayı kapatıp ana ekrana dönmez (ADR 0075).

## [1.5.1] - 2026-12-28

Araç uygulama dışında daha az zaman harcar ve daha az yanlış uyarı verir.

### Düzeltildi
- Windows: araç Flutter uygulamalarında metin yazarken uygulamayı çökertebilen bir sorgu yapmaz. Flutter'ın bilinen
  erişilebilirlik hatasından gelmiş olabilecek çökme "olası" sayılır ve raporda nedeni yazar (ADR 0069).
- Araç, kendisini aynı ekranda iki kez uygulama dışına çıkaran düğmeye başka seçenek varken basmaz (ADR 0070).
- Uygulamanın çökünce açtığı kendi hata ekranı ayrıca `UX-ERRDLG-001` diye bildirilmez; çökme zaten raporda.
- Sonradan duran ya da yeni açılan süreçte de hemen görülen bellek artışı `PERF-MEM-001` üretmez. Bu uyarı artık koşu
  sonunda verilir.

### Kaldırıldı
- Hiçbir yerden çağrılmayan iç işlevler ve boş yer tutucu dosyalar silindi.
- Hiçbir özelliği olmayan `llm` kurulum eki kaldırıldı (yalnız `httpx` kuruyordu). `lxml` artık doğrudan istenmez;
  androguard ve uiautomator2 onu zaten kurar. Ayar dosyasındaki `llm` bölümü duruyor, eski ayarlar geçerlidir.

## [1.5.0] - 2026-12-27

Araç takılıp kaldığı uygulamalarda ilerler: açılmayan uygulama, VPN izin penceresi, çıkışı olmayan ekran ve Windows'ta
Flutter arayüzü.

### Eklendi
- Windows: Flutter uygulamalarında keşif. Ekran açılışta boş sanılmaz, metin alanlarına klavyeyle yazılır, düz yazı ya da
  görüntü olarak bildirilen düğmeler denenir (ADR 0068). Bazı açılışlarda ekranın yalnız bir kısmı okunabilir; Flutter'da
  metin uzunluğu kuralı (`INP-LEN-001`) çalışmaz.

### Düzeltildi
- Araç, çıkışı olmayan bir ekranda (ör. geri tuşuyla kapanmayan diyalog) koşunun kalanını geçirmez; uygulamayı yeniden
  başlatıp keşfe devam eder (ADR 0065).
- Süreci ölen uygulama "başlat" ile geri gelmiyorsa araç aynı komutu tekrarlamaz; uygulamayı durdurup baştan açar (ADR 0066).
- Android: uygulamanın açtığı VPN izin penceresi "İptal" ile kapatılır, keşif uygulamada sürer (ADR 0067). İzin hiçbir zaman
  verilmez.
- Koşunun son eyleminde oluşan ve loga biraz geç düşen çökme artık kaçırılmaz.
- Planlandığı gibi biten yeniden oynatma "koşu erken bitti" diye raporlanmaz; JUnit'te hata sayılmaz.
- Android: ekranı okuyan UiAutomator'ın kendi log satırları (`uidumper`, `ByMatcher`) uygulamanın sızıntısı sayılmaz (`PRIV-LOG-003`).
- Android: asıl süreci yaşayan uygulamanın kısa ömürlü yan süreci kapanınca ya da Android'in kendisi yeniden başlayınca
  "uygulama süreci sonlandı" denmez (`STAB-DEATH-001`); sistemin yeniden başladığı raporda yazar.
- Android 16'da (API 36) oyunların donması ve siyah ekranda kalması da bulunur: oyun yüzeyinin adı değiştiği için kareler
  ölçülemiyordu.
- Öğeleri okunamayan ekranda "geri" uygulamayı kapatıyorsa araç onu tekrar tekrar kapatıp açmaz (ADR 0068).
- iOS: depolama taraması ve ana ekrana dönüş hızlandı (ADR 0052).
- Android: başarısız bellek uyarısı eyleminin kaydı çağrı yığınını değil hatanın nedenini gösterir.

## [1.4.0] - 2026-12-26

Yeni bir reklam kuralı, daha dürüst bir rapor ve daha az yanlış uyarı. Görülmemiş 47 uygulamalık kör turda koşu sırasında
çıkan uyarıların %9'u yanlıştı (22'de 2); ikisi de bu sürümde düzeltildi.

### Eklendi
- Android: internet izni olmayan uygulama ödüllü reklam ya da reklam izleme sunuyorsa bulunur (`UX-ADS-001`, ADR 0063). Gizlilik
  metninde reklam gösterdiğini söylemesi de bulunur.
- Rapor, araç çok az eylem yapabildiyse bunu yazar: böyle bir koşuda hata çıkmaması uygulamanın sağlam olduğunu göstermez.

### Düzeltildi
- Android'in kendisi de donduysa uygulamanın donması artık "kesin" değil "olası" sayılır; rapor nedenini yazar.
- Uzun koşuda araç, "geri" uygulamayı kapattığı hâlde ana ekranda tekrar tekrar geri basmaz (ADR 0064).
- Android: kendini bilerek yeniden başlatan uygulama "süreç öldü" diye bildirilmez.
- Nedenini açıkça yazan hata iletisi genel hata metni sayılmaz.
- Windows: yeniden başlatılan uygulamanın son log satırları başka programın sanılmaz; oraya yazılan parola artık
  "bilgi" değil yüksek önemli bulgu olur.

## [1.3.1] - 2026-12-26

Düzeltme sürümü: Windows'ta kaçan bir çökme, yatay oyunlarda ekran dışına düşen dokunmalar ve iki küçük dayanıklılık
hatası. Oyunlarda iki parmakla dokunma ölçüldü, yararı görülmediği için eklenmedi (ADR 0062).

### Düzeltildi
- Olay kaydının diske işlenmesi bir kez reddedilirse koşu artık düşmez; kayıt sürer, işleme sonra yeniden denenir.
- Windows: kendini yeniden başlatan ya da başlatıcıyla açılan uygulama pencere açamadan çökerse bu çökme de bulunur.
- Android ve iOS: yatay oyunlarda kör dokunmalar artık bütün ekrana dağılır; önceden sağ yarıya hiç dokunulmuyor, bir kısmı
  ekranın dışına düşüyordu.
- `aegis agent serve --port-file`: port dosyası artık yazılırken boş görünmez.

## [1.3.0] - 2026-12-25

Oyunlar, iOS ve Windows'ta ağ. Görülmemiş uygulamalarla yapılan son iki turda uyarıların %15'i ve %7'si yanlıştı (bilgi
düzeyi hariç); ilkinde bulunanlar bu sürümde düzeltildi. Sınırlar: araç oyunu oynamaz, yalnız dokunur; iOS'ta gerçek
iPhone ve ağ yakalama yoktur; `network.read_only` proxy ayarını yok sayan uygulamaların trafiğini durduramaz.

### Eklendi
- `network.read_only`: internete yalnız okuma istekleri çıkar; aracın bastığı düğmeler gerçek sunucuda kayıt oluşturmaz.
- Oyunlarda siyah ya da tek renk kalan ekran bulunur (`UX-BLANK-001`, ADR 0057).
- Android: sürekli çizen oyunun görüntüsü donarsa bulunur (`UX-FREEZE-001`, ADR 0058).
- Android: arka planda kapatılınca kayıt dosyası boş, bozuk ya da kayıp kalan uygulama bulunur (`STAB-SAVE-001`, ADR 0060).
  Hata ayıklanabilir uygulama ya da root'lu emülatör gerekir.
- Android emülatöründe sistemin dosya seçicisi geçilir: dosya kaydedilir, açılır ya da klasör verilir, her ikinci açılışta
  iptal denenir. Fiziksel cihazda seçim yapılmaz (ADR 0054).
- Birden çok APK taşıyan paketler (`.apks`, `.xapk`, `.apkm`) ve bundletool ile `.aab` doğrudan test edilebilir; cihaza uyan
  parçalar seçilir (ADR 0053).
- Android 11, 12, 13, 15 ve 16 (API 30, 31, 33, 35, 36) da GitHub'daki emülatörlerde deneniyor.
- Araç zorla kapatılınca makinede kalan MSI/MSIX uygulamasını `aegis doctor` bulur, `aegis doctor --restore` kaldırır.
- **W-Faz 13**: Windows'ta ağ yakalama ve ağ kaosu (`aegis run --platform windows … --enable-proxy`). Proxy yalnız test
  edilen uygulamaya verilir; sistem proxy'si, kayıt defteri ve sertifika deposu değişmez, yönetici hakkı gerekmez
  (ADR 0050).
- **iOS statik analizi** (Faz 19a, ADR 0051): `aegis static --artifact uygulama.ipa` ya da `.app` klasörü. Ağ güvenliği
  istisnaları, hata ayıklama izni, derleme korumaları, izin açıklamaları, veri koruması ve gömülü sırlar denetlenir.
  Mac gerekmez.
- **iOS simülatör sürücüsü** (Faz 19b, ADR 0052): `aegis run --platform ios --artifact Uygulama.app`. Çökme, bellek hatası,
  donma ve parola sızıntısı aranır. macOS ve Xcode gerekir; gerçek iPhone ve ağ yakalama desteklenmez. Keşif yavaştır:
  GitHub'ın Mac'inde saniyede 0,1–0,5 eylem (hedef 1).

### Düzeltildi
- Windows: kendini yeniden başlatan (ör. "Çıkış yap" sonrası) ya da işi başka sürece devreden uygulamanın çökmesi artık
  bulunur. Araç ilk sürecin çıkış kodunu okuduğu için bu çökmeleri "temiz çıkış" sayıyordu.
- Android: Activity sızıntısı (`PERF-MEM-002`) bellek dökümüyle doğrulanır ve bulguda ekranı tutan sınıf yazar. Android'in
  kendisinin tuttuğu ya da toplanmayı bekleyen ekranlar bildirilmez (ADR 0061).
- Android: uygulamanın şart koştuğu donanım (ör. NFC) cihazda yoksa açılış çökmesi `possible` olur ve nedeni yazılır.
- `PERF-MEM-001` geri yığınında biriken açık ekranlardan gelen artışı bildirmez.
- Activity sızıntısı belirtisi varken araç süreci öldürecekse önce ekranı neyin tuttuğuna bakar; kanıt süreçle gitmez.
- 49 uygulamalık kör turun yanlış uyarıları giderildi: Android'in izin değişince ya da kendi sağlayıcısı ölünce kapattığı
  süreç, uygulamanın kendi kayıt ekranı, yardım sayfasındaki soru başlığı, yalnız Android'in tuttuğu ekranlardan ya da
  artıp duran bellekten gelen artış.
- Ağ kaosu yanıttaki listeleri ve nesneleri tek değerli alanlardan önce bozar; kısa koşuda eksik içerik daha sık denenir.
- Cihaz koşu sırasında koparsa ve eşik üstü bulgu yoksa çıkış kodu 0 değil 2'dir; rapor koşunun yarıda kaldığını açıkça yazar.
- Bellek artışı (`PERF-MEM-001`) yalnız sürekliyse bildirilir; bir kez sıçrayıp duran bellek sızıntı sayılmaz.
- Aracın uydurduğu bağlantıya "bu sayfa yok" diyen ekran `UX-ERRDLG-001` sayılmaz.
- Android: internet izni olmayan uygulamaya, cihazdaki başka süreçlerin ağ trafiği ve sertifika reddi yazılmaz.
- Android: ayrıntılı donma kaydı geç gelirse ANR bulgusunda ekran adı kısa kayıttan alınır.
- Android: yalnızca ARM için derlenmiş uygulama x86 emülatörde çeviriyle çalışıyorsa raporda belirtilir; yerel çökmeleri,
  ANR'leri ve ölümleri "olası" sayılır. Kendini sürekli kapatan uygulama da raporun sınırlamalarına yazılır.
- Android: kendi sürecini sonlandırarak kapanan uygulama (ör. geri tuşuyla çıkılan Godot oyunu) ve yerel çökmenin dökümü
  alınırken görünen kısa ömürlü kopya artık `STAB-DEATH-001` bulgusu üretmez.
- Android: Godot oyunlarında düğmeler ekran görüntüsünden aranır; motorun gizli metin alanı ekranı form gibi gösteriyordu.
- Android: sürükleme yavaş cihazda da istenen sürede yapılır (0,3 sn'lik sürükleme 1,5-1,9 sn sürüyordu).
- Donan oyun, takılma kurtarması onu yeniden başlatmadan önce doğrulanır; `UX-FREEZE-001` önceden bu yüzden hiç çıkmıyordu.
- Forma giden yol bir oyun ekranından geçiyorsa artık yarıda bırakılmaz; araç menüden aynı oyuna tekrar tekrar girmez.
- Android: yavaş cihazda ayrıntısı geç yazılan tek bir donma iki kez sayılmaz.
- Yetkilendirme testi: kapsam dışı bir adresin çerezi (ör. Android'in bağlantı denetimi) yüzünden rapor ikinci kullanıcıyı
  yok sayabiliyor, giriş süresinin tamamı boşuna bekleniyordu.
- Android: boş dosya listesi, dosya seçicideki "tamamla" sırasını harcamaz. "Yeni kasa" gibi kayıt ekranları hep iptale
  düşebiliyordu.
- Android 13 ve sonrasında oyunların üstünde açık kalan "tam ekrandasınız" sistem penceresi koşu boyunca gösterilmez.
- Oyunlarda ve özel çizimli ekranlarda araç düğmeleri, menü satırlarını ve tahta karelerini görüntüden bulup önce onlara
  dokunur; tahtadaki her hamle yeni ekran sayılmaz (ADR 0056).
- Fuzz: formların ilk denemeleri bitince kalan değerler 8'erlik dilimlerle denenir, aralarda keşif sürer. Önceden tek bir
  arama kutusu fuzz süresinin tamamını alabiliyordu.
- Fuzz: "parola tekrarı" ve "e-posta tekrarı" alanına eşinin değeri yazılır. İki alana hep farklı değer gidiyor, kayıt
  ve kasa oluşturma formları "parolalar uyuşmuyor" hatasını geçemiyordu.
- Android: ekran ağacı ve ön plandaki uygulama aynı anda okunur. İkisi tutmuyorsa ekran bir kez daha okunur.
- Android 12 ve sonrasında hızlı dokunma yaklaşık 0,3 yerine 0,1 saniye aralıkla yapılır;
  art arda "geri" de cihazın içinde atılır. Yarış hataları daha dar zamanlamayla sınanır.
- Android: koşu sırasında simgesini değiştiren uygulama (ör. "hesap makinesi olarak gizle") yeniden açılabilir. Eski
  başlatıcı bulunamadığı için koşu erken bitiyordu.
- Cihaz donup uygulama hiç geri gelmiyorsa kurtarma denemeleri arasında 1–6 saniye beklenir; koşu birkaç saniyede pes etmez.
- Ağ kaosu: her uç noktanın ilk isteği kesin başarısız olur (sunucu hatası), geciken yanıt beklenir ve ulaşılamayan
  düğme ötekilerin sırasını almaz. Kısa koşularda bu durum çoğu zaman hiç denenmiyordu.
- Android: koşu sırasında cihaz bağlantısı koparsa "uygulama süreci beklenmedik biçimde sonlandı" bulgusu üretilmez.
- Bileşen fazı, öğe çizmeyen bir ekranı beklerken süre bütçesini aşmaz (30 saniyelik faz 30,9 saniye sürebiliyordu).
- Android: bellek sızıntısı şüphesi doğan ekran keşifte iki kez daha açılıp kapatılır. Sızıntılı ekran bir kez
  açıldığında kanıt yetersiz kalıyor, hata kaçabiliyordu.
- Süreç ölümü senaryosu, metin yazdığı form bu arada kapandıysa forma dönüp baştan kurulur; geri yükleme çökmesi
  kaçabiliyordu.
- Fuzz süresi formlar arasında paylaşılır: her form 8 denemeden sonra sırayı daha az denenmiş forma verir. Önceden
  ana ekrana dönen tek bir form bütün süreyi alabiliyordu.
- Android: aracın ekranı okurken yazdığı günlük satırları artık "girdi başka sürecin logunda" bulgusu üretmez.
- Android'de süre, uygulamadan çıkıp dönmekle daha az harcanır: stres aşaması dosya seçici gibi dış ekran açan düğmeyi
  iki denemeden sonra bırakır, ana ekrandan doğrudan uygulamaya dönülür.
- Android'de kaydırma yavaş cihazda da yaklaşık 0,3 saniye sürer (GitHub'daki emülatörde 2,1 saniyeydi); içeriği aynı
  ekranın görüntüsü yeniden çekilmez.
- Keşif, "geri"yi yok sayan tanıtım sihirbazında takılmıyor: ilerleten düğme seçilir. Markor'da 10 dakikalık koşuların
  neredeyse tamamı ilk açılıştaki sihirbazda geçiyordu.
- Android'de yanıt vermeyen bir dokunuş koşuyu 5 dakika durdurmaz: 30 saniye sonra cihazdaki sunucu yeniden başlatılır.
  Sistem penceresini kapatan dokunuşun da `adb` yedeği var.
- Sürenin son eylemi uygulamayı çökertirse çökme doğru nedenle raporlanır; sonraki aşama uygulamayı yeniden açtığı için
  "başlatma sırasında" yazabiliyordu.
- Android'de son görevlerden dönen uygulamanın yeniden başladığı nadiren fark edilmiyordu.
- Uzun koşularda form denemeleri bitip süre kalırsa kitaplığın kalan değerleri de denenir. 2 saatlik bir koşuda denemeler
  40 dakikalık aşamanın 6. dakikasında bitiyor, kitaplığın yarısına yakını hiç denenmiyordu.
- Keşif iki ekran arasında kilitlenmiyor: denenmemiş öğesi olan ekran, orada bir şey denenmeden kapatılmaz. 2 saatlik bir
  Android koşusunun 44 dakikası, 5 dakikalık Windows koşularının çoğunda keşfin son 15–30 saniyesi böyle geçiyordu.
- Uygulama açılırken ekranını çizmeden eylem yapılmaz (en çok 3 sn beklenir). Süreç ölümünden sonra erken basılan "geri",
  geri yükleme çökmesini gizleyebiliyordu.
- Form alanına en uzun metin en geç ikinci denemede yazılır; kısa koşularda sırası gelmeden süre bitebiliyordu.
- Bellek sızıntısı bulgusu sızıntılı ekranı gösterir; ölçülen raporların yarısından çoğunda ana ekran yazıyordu ve ad
  koşudan koşuya değişebiliyordu. Sürecin ilk ölçümünden önce başlayan sızıntı da sayılır.
- Sık yeniden başlayan uygulamada, aynı ekranın iki ayrı süreçte gösterdiği bellek sızıntısı da bulunur.
- Aynı kod noktasından farklı mesajla gelen çökmeler raporda birlikte listelenir; önceden yalnız ilki görünüyordu.
- Koşu sonunda uygulama, kayıt defteri geri yüklendikten sonra kaldırılır; ters sıra uygulamanın dosya türü ve bağlantı
  kayıtlarını geri getirebiliyordu.
- Form denemeleri erken bırakılmıyor: ana ekranın içeriği değişse de formu açan düğme tanınır, ekran kapandığı için
  gönderilemeyen metin bir kez daha denenir. Android kabul koşularında not formuna gönderilen farklı deneme 30'dan 55'e çıktı.
- Ağ kaosu aşaması, açılışta istek göndermeyen uygulamayı yeniden açıp durmaz; istek gönderen düğmeye bir pencereden
  dönemezse uygulamayı baştan açıp yine dener. Önceden süre boş açılışlarla geçebiliyordu.
- Yeni açılan uygulamanın ekranı ilk anda geç okunursa giriş adımı 20 saniyeye kadar yeniden dener; önceden koşu biterdi.

## [1.2.0] - 2026-12-23

Windows kurucuları ve ajan paketi (Doküman 5, W-Faz 11). MSI ve MSIX dosyaları tek kullanımlık makinede kurulup test
edilir, sonra kaldırılır; test makinesine Python kurmadan açılan ajan paketi gelir. Kabul: 15 hatanın tespiti üç
makinede ve üç tohumla %100; Android'de altı tohumla %88–100. Sınırlar: Windows Sandbox ve `setup.exe` kurucuları
desteklenmez; araç zorla kapatılırsa kurduğu uygulama makinede kalır.

### Eklendi
- **W-Faz 11**:
  - Windows ajan paketi (`aegis-agent-win-x64.zip`, `-arm64.zip`): test makinesine Python kurmadan `baslat.cmd` ile
    açılır. `scripts/build_agent_win.py` üretir.
  - `--allow-install`: MSI ve MSIX kurucuları sessizce kurulur, test edilir ve koşudan sonra kaldırılır (ADR 0049).
    Yalnız tek kullanımlık makineler içindir; uygulama zaten kuruluysa araç ona dokunmaz.
  - Statik analiz LZX ile sıkıştırılmış MSI'ların içindeki dosyaları da inceler; önceden atlanıyordu.
  - Uygulama kısayoldan (`.lnk`) ya da `launch: shell` ile App Paths'teki adından başlatılabilir.

### Düzeltildi
- Uzak ajan: uygulama klasörü artık bağlantı üzerinden gönderilir ve `--share-dir` içinden de kullanılabilir. Önceden
  belgede yazdığı hâlde ikisi de hata veriyordu. Adında boşluk ya da Türkçe harf olan dosyalar da artık gönderilir.

### Değişti
- **W-Faz 11**:
  - Metin yazıldıktan sonra başka bir pencere öne geçerse form denemesi bir kez yinelenir; önceden metin hiç
    gönderilmeden atlanıyordu.
  - Gönder düğmesi tahminse uzun metinler düğmeler arasında paylaştırılır; önceden hepsi aynı düğmeye gidebiliyordu.
  - `PERF-HANDLE-001`: yeni ekranla aynı aralığa denk gelen GDI/USER artışı, aynı büyüklükte yinelendiyse sızıntıya
    sayılır.

## [1.1.0] - 2026-12-23

Windows masaüstü uygulamaları desteği (Doküman 5, W-Faz 0–10). `aegis run --platform windows` uygulamayı UI Automation
ve gerçek fare/klavye girdisiyle kullanır; çökme, donma, sızıntı ve gizlilik sorunlarını raporlar. Kabul: bilerek
yerleştirilen 15 hatanın tespiti üç makinede (Windows Server 2025, Server 2022, Windows 11 ARM64), son dört turda ve her
turda üç tohumla %80–100. Sınırlar: koşu gerçek masaüstünü kullanır (`--allow-unisolated`), ağ yakalama ve Sandbox
desteği yoktur, x64 Windows 11 istemcisi otomatik test edilmez. Başlangıç: `docs/kullanim/12-windows.md`.

### Eklendi
- **W-Faz 10 — Windows kabulü**:
  - Düzeltildi: keşif, sekmeleri ayrı pencere adı taşıyan bir diyaloğu ana pencere sanabiliyordu (Notepad++ "Bul").
  - Keşif payı ana pencereden açılan dal başınadır; çok sekmeli diyalog her sekme için ayrı pay almaz. Belge adı ya
    da "değişti" yıldızı değişen ana pencere yeni pencere sayılmaz.
  - Düzeltildi: gönder düğmesi alanın sağındaysa ve adı tanınmıyorsa fuzz metinleri yazılıyor ama gönderilmiyordu.
    Gönder düğmesi tahminse formun diğer düğmeleri de sırayla denenir.
  - Basınca uygulamayı donduran düğme denenmiş sayılıyor. Önceden ekran okunamadığı için sayılmıyor, araç her
    yeniden başlatmada aynı düğmeye basıyordu (kabul koşularında sürenin üçte ikisine kadar).
  - Düzeltildi (güvenlik): ekranın altına taşan bir düğmeye tıklama görev çubuğuna düşebiliyor, Arama ya da Dosya
    Gezgini açılabiliyordu. Ekran dışındaki noktaya artık tıklanmaz; hedef pencere ekrana sığdırılır.
  - `aegis replay` ve `aegis minimize` Windows koşularında çalışır. Gerçek masaüstünü kullandıkları için `run` gibi
    `--allow-unisolated` isterler. Önceden Windows koşusu Android sanılıyor ve komut hata veriyordu.
  - `aegis doctor` Windows sürümünün destek düzeyini yazar ve koşuyu bozabilecek koşullarda uyarır: kilitli ekran,
    uzak masaüstü, bekleyen yeniden başlatma, S modu, Smart App Control, AppLocker/WDAC, denetimli klasör erişimi.
  - Belgeler: Windows hızlı başlangıç, destek tablosu, bilinen sınırlar, uzak ajan kurulumu ve örnek GitHub Actions iş
    akışı (`docs/ornekler/github-actions-windows.yml`).
  - Windows kabul matrisi: 3 tohum × 3 makine (`win-kabul.yml`, `scripts/win_matrix.py`).
- **W-Faz 9b — Keşif kapsamı, belirsiz kurallar ve Java Access Bridge** (ADR 0048):
  - Keşif önce yeni pencere açabilecek öğeleri dener, formlar sonra gelir (`explore.navigation_first`). Aynı
    pencerede art arda 40 aksiyondan sonra başka pencereye geçilir (`explore.max_actions_per_window`). Uygulamayı
    kapattığı görülen BACK o ekranda yeniden seçilmez.
  - Satır içi fuzz bütçesi pencere adı başına da sınırlıdır.
  - Windows statik analizi 3–4 kat hızlandı; çıktı aynıdır.
  - Windows telemetrisi UI iş parçacığının CPU'sunu ayrı ölçer (`main_thread_cpu_percent`).
  - ANR bulgusu takılmanın süresini, düzelip düzelmediğini ve öncesindeki aksiyonu yazar. Tema, DPI ya da boyut
    değişikliğinden sonra kendiliğinden düzelen takılma `POSSIBLE` güvenle raporlanır.
  - Swing/AWT ekranları Java Access Bridge ile okunur (`platform.windows.java_access_bridge`). Köprü yalnız
    uygulamanın Java çalışma zamanı onu taşıyorsa ve yalnız başlatılan süreç için açılır.
  - İki diyalog arasında dönüp duran keşif, ana pencerede denenmemiş aday varsa oraya geri döner.
  - `PERF-HANDLE-001` tek seferlik artışı, iş parçacığı patlamasını ve yeni alt süreçlerin tutamaçlarını sızıntı
    saymaz.
  - Düzeltildi: uygulamanın açtığı başka bir program (Paint), uygulama kapanınca hedef sayılabiliyor ve araç onun
    içinde aksiyon yapabiliyordu.
  - Düzeltildi: kapatılınca penceresini gizleyen uygulamada gizli pencere hedef ekran sayılıyor, tıklamalar boşa
    gidiyor ve `UX-STUCK-001` yanlış çıkıyordu. Gizli pencere artık hedef değildir, örtülen pencere üste alınır,
    gönderilmeyen aksiyon donukluk kanıtı sayılmaz.
  - Düzeltildi: uygulama bir emojiyi ortadan bölüp geri verince (JabRef) koşu motor hatasıyla bitiyordu.
  - Windows'ta uygulama penceresi için bekleme süresi 15 sn'den 30 sn'ye çıktı (soğuk JVM).
- **W-Faz 9 — Windows uygulama türleri, kör mod ve gerçek uygulama turu** (ADR 0047):
  - Kör mod Windows'ta gerçekten çalışır. Hedef pencerede çerçeve (başlık çubuğu, sistem düğmeleri, kaydırma
    çubukları) dışında etkileşimli öğe yoksa ekran ağaçsız sayılır. Koordinat ızgarası hedef pencerenin içine
    kurulur (`ScreenState.viewport`). Noktadaki en üst pencere hedefe ait değilse fare eylemi gönderilmez
    (`OUTSIDE_TARGET`).
  - Ağaç kalitesi ölçülür. `screen_observed` olayına `actionable_count` ve `named_actionable_count` eklendi. Rapor
    ve tur özeti hedef ekran sayısını, kör ekran sayısını, ekran başına öğe medyanını ve adlı öğe oranını verir.
  - Uygulama türü statik olarak tanınır (`DynamicHints.ui_frameworks`): Electron, CEF, WebView2, WPF, WinForms,
    Avalonia, WinUI, Qt, Flutter, JavaFX, Swing. `platform.windows.chromium_accessibility` web içeriği ağacı boş
    kalırsa uygulamayı `--force-renderer-accessibility` ile bir kez yeniden başlatır.
  - .NET fuzz sözlüğü: IL'de dizge karşılaştırmasına giren sabitler `input_constants`'a girer (`dotnet_il`).
  - Adı olmayan giriş denetimine (ComboBox, Edit, Spinner, Slider) solundaki ya da üstündeki etiket ipucu olarak
    verilir (`label_inferred`). Aksiyon politikası ipucunu da okur, bu yüzden `avoid` kalıpları etiketli
    denetimlere de uyar.
  - Gerçek uygulama turu (`win-gercek.yml`): her uygulama türünden bir açık kaynak uygulama, toplam 10, sürüm ve
    SHA-256 sabit. Tur PR'a `gercek-tur` ya da `gercek-tur:<uygulama>` etiketi eklenerek başlatılır. Aracın 17
    dakikada bitmediği koşuda yığın dökümü alınır.
  - Turdan çıkan düzeltmeler:
    - Uygulamanın açtığı tarayıcı hedef sayılmaz.
    - Süreç kimliği pid ile birlikte oluşturulma zamanıdır. Çıkan uygulamanın pid'ini devralan süreç ve
      bayat ppid'i ona denk gelen eski süreç hedef sayılmaz, öldürülmez. Dışlanan süreç
      `pid_identity_excluded` teknik kaydıyla yazılır. Sık yeniden açılan bir uygulamada araç yönetici
      koşucuda yabancı bir süreci hedef sayabiliyordu.
    - Electron betik taramasındaki üstel geri izleme giderildi. Windows statik analizi `static.timeout_s`
      sınırına uyar.
    - Java, Qt, Flutter ve Chromium çalışma zamanı ikilileri incelenmez. Ana exe dışındaki ikililerin
      sertleştirme, imza ve içe aktarma bulguları kural başına tek bulguda toplanır.
    - Pencere öne alma eşzamansızdır ve süreyle sınırlıdır; donmuş pencereye dokunulmaz.
    - Klasör seçiciler dosya diyaloğu sayılır.
    - .NET barındırıcı hata kodları uygulamanın reddi sayılır, ölüm sayılmaz.
    - 0xC000041D ve benzeri kodlar native çökme olarak sınıflanır.
    - Kapat düğmesinden ya da pencereyi kapatan BACK'ten sonra uygulamanın kendi koduyla çıkması ölüm
      sayılmaz.
    - Yeni ekranlar keşfedilirken nesne sayısındaki artış sızıntı sayılmaz.
    - Betik kodunda genel gizli değer yalnız dizge sabitiyse bildirilir.
    - Aracın denediği argümanı adıyla anan hata mesajı genel hata sayılmaz.
    - Ağaçsız ekranda donukluk kararı verilmez.
    - İmzalı MSIX paketindeki ikili imzasız sayılmaz.
- **W-Faz 8 — Windows saldırı yüzeyi ve stres** (ADR 0046):
  - Bileşen fazı Windows'ta uygulamayı bozuk komut satırı argümanları, bozuk protokol adresleri ve bozuk örnek
    dosyalarla yeniden başlatır (`platform.windows.surface`). Giriş noktaları statik ipuçlarından, kayıt
    defterinden (`HKCU`/`HKLM\Software\Classes`, yalnız okunur) ve ayarlardan gelir; `argv_deny` tehlikeli
    bayrakları dışarıda tutar. Çökme `CMP-CRASH-001` olarak, girdiyle birlikte raporlanır.
  - Yeni Windows stres senaryoları: `resize`, `dpi_change`, `theme_toggle` (guard'lı, geri alınır),
    `second_instance`, `paste`; bellek baskısı iş nesnesi sınırıyla, `kill_background` süreç öldürmeyle yapılır.
  - Fuzzer formun ilk vakasından sonra onay kutularını ve anahtarları varsayılanın tersine çevirip öyle bırakır
    (`fuzz.toggle_options`, Android'de de geçerli): seçenek açıkken çalışan kod yolları da denenir.
  - `scripts/win_registry_snapshot.py`: kabul için kayıt defteri anlık görüntüsü ve karşılaştırma.
- **W-Faz 7 — Windows statik analiz** (ADR 0045):
  - `aegis static` Windows girdilerini kabul eder (taşınabilir klasör, `.exe`, `.dll`, `.msi`, `.msix`/`.appx`,
    bundle'lar; Electron klasöründeki `app.asar`); platform uzantıdan seçilir, `--platform` ile zorlanır. Analiz saf Python'dur (`pefile`,
    `dnfile`, `olefile`, `asn1crypto`; `--extra windows`) ve Linux'ta aynı sonucu verir.
  - Yeni kurallar `STATIC-WIN-001`…`006`, `008`…`016`: PE sertleştirmesi (ASLR, yüksek entropili ASLR, DEP, CFG,
    SafeSEH), imza yokluğu ve süresi geçmiş imza, .NET Debug derlemesi, tehlikeli içe aktarmalar,
    `requireAdministrator`, MSIX `runFullTrust` ve geniş yetkiler, Electron `nodeIntegration`/`contextIsolation`/
    `webSecurity`, MSI'da yükseltilmiş özel eylem.
  - ASCII/UTF-16LE dizgeler, .NET `#US` yığını, tek dosya .NET paketlerinin içi, ASAR betikleri, MSI tabloları ve
    MSZIP CAB içeriği `STATIC-SECRET-*` tarayıcısından geçer. Çalışma zamanı ikilileri (Microsoft, VC++, .NET,
    Chromium) ve .NET apphost'u sertleştirme kurallarına girmez.
  - `aegis run --platform windows` artık STATIC fazını çalıştırır; MSIX protokolleri ve dosya türleri
    (`file_types`, yeni ipucu alanı) W8 için ipucuna yazılır.
  - Bilinen sınır: LZX sıkıştırmalı CAB (WiX varsayılanı) açılmaz, eksik analiz olarak bildirilir (W9).
- **W-Faz 6 — Windows telemetri, sızıntı ve gizlilik** (ADR 0044):
  - Telemetriye süreç ailesi toplamı olarak `handles`, `gdi_objects`, `user_objects` (`GetGuiResources`) eklendi;
    yeni `PERF-HANDLE-001` (orta) kalıcı artışı bildirir: son 3 ölçümün en düşüğü tabandan GDI/USER için ≥ 100,
    çekirdek tutamacı için ≥ 1000 yüksekse; sürecin ilk 10 sn'si taban sayılmaz. `PERF-MEM-001` Windows'ta Private
    Bytes ile çalışır.
  - Depolama gizlilik taraması (`PRIV-STORE-001/002` artık Windows'ta da açık): `platform.windows.privacy_scan_paths`
    (AppData Roaming/Local/LocalLow, ProgramData), taşınabilir kopya ve `%TEMP%` (bu ikisinde yalnızca koşu sırasında
    değişen dosyalar) UTF-8 ve UTF-16LE olarak; `platform.windows.privacy_registry_keys` altındaki HKCU değerleri
    (`REG_SZ`, `REG_EXPAND_SZ`, `REG_MULTI_SZ`, `REG_BINARY`) salt okunur. Bulgu başlığında "kayıt defteri" görünür.
    Sınırlar: dosya 20 MB, tarama 200 MB, 5000 dosya; sembolik bağlantı/junction izlenmez; çökme dökümleri taranmaz.
  - Log gizliliği (`PRIV-LOG-001/002/003`): `OutputDebugString` (oturumdaki DBWIN arabelleği; başka bir hata ayıklama
    izleyicisi çalışıyorsa açılmaz ve `dbwin_unavailable` bildirilir) ve Windows Event Log `Application` kanalı
    canary için taranır. Bulgu başlığı kanalı söyler; hedefin hata ayıklama satırları kanıt log penceresine girer.
  - Şema: `StoreKind` += `registry`; iki yeni ayar.
  - NTSTATUS/çıkış kodu çözümleme (`EXIT_INFO` → `CRASH_MANAGED` / `CRASH_NATIVE` / `PROCESS_DIED`), `CRASH_EVENTS` ve
    `EXIT_REASON` yetenekleri; `EventLogReader` ile `Application` kanalında artımlı 1000 (`Application Error`),
    1026 (`.NET Runtime` yığın izi) ve 1002 (`Application Hang`) ayrıştırması (UTF-16, Türkçe metin kayıpsız).
  - UIA zaman aşımından bağımsız `IsHungAppWindow` + en çok 250 ms bekleyen `SendMessageTimeoutW(WM_NULL)` donma
    tespiti (`ANR`, 5 sn yanıtsızlıkta tek olay).
  - Windows çökmeleri derlemeler ve gezinme yolları arasında kararlı tekilleşir: .NET'te kök istisna + uygulamanın
    mesaj dağıtım sınırı üstündeki frame'leri, native'de `NTSTATUS|modül` (ofsetsiz). Android parmak izleri
    değişmedi (`FINGERPRINT_VERSION` 2).
  - Yarıda kalan koşu: Aegis çöker ya da kapatılırsa sonraki `aegis run` kayıt defteri ayarları geri yüklenene dek
    başlamaz; `aegis doctor --platform windows` bunları listeler, `aegis doctor --restore <koşu>` geri yükler,
    `--check-clean` doğrular.
  - Guard'lı kayıt defteri yönetimi (`windows_state_guard.json`): WER diyaloğunu bastırmak için `HKCU` `DontShowUI=1`
    (teardown'da geri yüklenir) ve yalnızca yönetici yetkisinde `HKLM\...\LocalDumps\<exe>` (`run_dir/dumps`,
    standart kullanıcıda `wer_local_dumps_disabled` teknik bildirimi).
  - Hedef `.exe` gömülü manifestinde `requireAdministrator` için salt okunur UAC `preflight` uyarısı ve `launch_plan`
    ile başlatma öncesi `RESET_CLEAR_DATA`/`RESET_REINSTALL` yetenek bildirimi.
- **W-Faz 4 — Windows sürücüsü** (ADR 0042): Windows masaüstü uygulamaları keşfedilip fuzz edilebilir.
  - `aegis run --platform windows --artifact <klasör | .exe | paket klasörü> [--app-id <.exe | AUMID>]
    --allow-unisolated`: UI Automation ağacı (kısmi ağaç ve atlanan alt öğe sayısı bildirimi dahil), gerçek
    tıklama/klavye, Türkçe metin girişi, ekran görüntüsü, BACK, küçült/geri yükle, RESTART, CLEAR_DATA
    (`--allow-clear-data` ya da taşınabilir kopya), REINSTALL.
  - Paketli (UWP/WinUI) uygulamalarda AUMID ile başlatma (`ActivateApplication`), süreç ailesi takibi ve Windows
    11 üzerinde çok katmanlı ön plan etkinleştirme yedekleri (`launch` sırasında yeniden deneme ve
    `activate_failed` teknik bildirimi).
  - Girdi yalnızca hedef uygulamanın penceresine gider; ön planda başka bir pencere varsa BACK onu kapatmaz, hedefi
    öne getirir. Kurucular (.msi, .msix) ana sistemde çalıştırılmaz (W-K1/W11); taşınabilir kopyalama 2 GB sınırını
    ve sembolik bağlantı/junction içeren klasörleri reddeder.
  - Tanı ve ön kontrol: `aegis doctor` Windows üzerinde eksik `comtypes` (UIA) bağımlılığı için kurulum ipucu verir;
    preflight RDP oturumunda uyarı ve kilitli ekranda engelleyici üretir.
  - `aegis agent serve --driver windows --allow-unisolated` ile uzak ajan olarak
    ([uzak ajan belgesi](docs/kullanim/11-uzak-ajan.md)).
  - Ağ yakalama henüz yok:
    [Windows belgesi](docs/kullanim/12-windows.md).
- **W-Faz 1 — uzak ajan** (ADR 0040): sürücü ayrı bir süreçte ya da makinede çalışabilir.
  - `aegis agent serve --driver android|fake --token-file …`: cihazın bağlı olduğu makinede sürücüyü TCP üzerinden
    sunar. Token'lı el sıkışma, tek istemci, çağrı başına üst süre, ileti ve yükleme boyutu sınırı.
  - `aegis run --driver-endpoint host:port --token-file …`: motor uzak sürücüyle koşar; APK bağlantı üzerinden ya da
    paylaşılan klasörden (`--share-dir`) gider, cihaz seçimi ve emülatör ajanın makinesinde yapılır.
  - Kopan bağlantıda yalnızca okuma çağrıları tekrarlanır; ajan kapanırsa koşu raporla biter.
  - Bağlantı şifrelenmez: [uzak ajan belgesi](docs/kullanim/11-uzak-ajan.md) SSH tünelini anlatır.

## [1.0.1] - 2026-12-15

Gerçek uygulamalarda yanlış pozitif düzeltmeleri (Doküman 4, A-Faz 17). v1.0.0 F-Droid'den 10, sonra 50 açık kaynak
uygulamada denendi; görülen yanlış pozitiflerin kaynakları düzeltildi. Ardından daha önce görülmemiş 50 uygulamada,
düzeltme yapılmadan ölçülen yanlış pozitif oranı %4,9 (ilk geniş turda %17). Ayrıntılar: `docs/yapilanlar.md`, ADR 0038
ve 0039.

### Düzeltildi
- **A-Faz 17 — gerçek uygulama turu** (ADR 0038): F-Droid'den 10 uygulamada görülen yanlış pozitifler.
  - Activity sızıntısı (PERF-MEM-002) yalnızca GC zorlanabildiğinde aranır; release APK'da root'lu emülatörde GC
    `su` ile zorlanır, değilse rapor sınırlama yazar.
  - Log'a hassas değer (CODE-012): sabit log mesajı, etiket, karşılaştırılan ipucu adı ve görünüm kimliği artık
    değer sayılmaz.
  - SQL birleştirme (CODE-011): sabit ve sayı birleştirme, kaçışlanmış değer bulgu değil.
  - Sistemin ayar bağlantısıyla açılan `SettingsActivity` hassas sayılmaz; özel anahtar kalıbı gövde ister;
    BouncyCastle ve Apache Commons varsayılan olarak analiz dışı.
  - "Tüm dosyalara erişim" izni kurulumda verilir: keşif artık izin ekranında takılmıyor.
  - Hata metni bulgusu ağ/TLS hatasıysa bunu açıklamasında söyler.
- **A-Faz 17 — geniş tur** (ADR 0039): F-Droid'den 50 uygulamada görülen yanlış pozitifler.
  - Uygulama başlatıcı gibi `MAIN` + `LAUNCHER` intent'iyle açılır. Önceden eylemsiz açılıyordu; intent'in
    eylemine bakan uygulamalar açılışta çöküyor ve sahte "çökme döngüsü" raporlanıyordu.
  - Activity sızıntısı (PERF-MEM-002) sürecin sonunda karar verir: kapatılan Activity'ler son ölçümlerde hâlâ
    bellekteyse. Bir süre tutulup sonra toplananlar artık bulgu değil. Bulgu koşu sırasında değil, süreç bitince ya
    da koşu sonunda görünür.
  - Bellek artışı (PERF-MEM-001) uygulama açıldıktan sonraki ilk 2 dakikayı saymaz ve en az 5 dakikalık artış ister.
  - Donuk ekran (UX-STUCK-001) UI ağacı olmayan ekranlarda (oyunlar) aranmaz.
  - Statik: widget ayar ekranları, medya servisleri, DocumentsProvider, yedekleme hizmeti anahtarı, veritabanı şema
    metotlarındaki SQL, kimlik bilgisi olmayan "token" adları ve yalnızca debug derlemede TLS hatasını yok sayan
    kod (Cordova) artık bulgu değil.
  - Uygulamanın kendi hata işleyicisi stack trace'i yuttuğunda çökme "unknown" yerine istisna adıyla raporlanır.
  - Başka bir uygulamanın (ör. başlatıcının) "yanıt vermiyor" diyaloğu hedefin ANR'si sayılmaz.
  - Donuk ekran (UX-STUCK-001) yalnızca koşu boyunca hiçbir aksiyona tepki vermemiş ekranda raporlanır: geri tuşunu
    yok sayan tanıtım ekranları ve keşfin etkisiz öğeleri denediği ekranlar artık bulgu değil.
  - Cordova'nın yalnızca debug derlemede TLS hatasını yok sayan kodu gerçek APK'larda da tanınıyor.
- **A-Faz 17 — körlemesine tur** (ADR 0039): daha önce görülmemiş 50 uygulamada görülen yanlış pozitifler.
  - Başlatıcı ekranı olmayan uygulama (yalnızca hızlı ayar kutucuğu, duvar kâğıdı) araç hatasıyla bitmez:
    `not_launchable` nedeni, statik bulgular ve "keşfedilemedi" sınırlamasıyla raporlanır.
  - Canlı duvar kâğıdı, ekran koruyucu, klavye ve erişilebilirlik ayar ekranları; hesap ve senkronizasyon
    servisleri artık bulgu değil.
  - Sistemin arka plandaki boş süreci kapatması süreç ölümü bulgusu değil.
  - Tarayıcının verilen adresi açması açık yönlendirme sayılmaz.
  - Noktasız adres (`http://aegis/`) yerel ağ adıdır: şifresiz HTTP bulgusu değil.
  - Uygulamanın log ekranındaki satırlar hata mesajı sayılmaz.

### Şema
- Yeni bitiş nedeni `not_launchable` (başlatıcı etkinliği olmayan uygulama).
- SCHEMA_VERSION: 1.0 (değişmedi) · FINGERPRINT_VERSION: 2 (değişmedi) · olay biçimi v1 · yapılandırma şeması 1.

### Tespit matrisi
- Android, T01–T18, 3 tohum (kriter: ≥ %85, 3 tohumun 2'si; negatif yok): %100, %100, %100 (49607125759). Kaçırılan:
  yok. Yanlış pozitif: yok.
- Gerçek uygulamalar: daha önce görülmemiş 50 F-Droid uygulamasında yanlış pozitif %4,9 (düzeltmeden önce ölçüldü),
  100 koşunun 98'i raporla bitti (kalan ikisi artık `not_launchable` ile biter).

## [1.0.0] - 2026-12-15

Android için ilk kararlı sürüm (Doküman 4, A-Faz 12–16 → v1.0). v0.2.0'ın üstüne: dışa açık bileşenlerin ve deep
link'lerin fuzz'ı, ağ trafiğinin yakalanması ve ağ bulguları, ağ kaosu, iki kullanıcıyla yetkilendirme (IDOR) testi,
CI çıktıları (JUnit, SARIF, bulgu bastırma, çıkış kodları) ve Docker imajı. Kurulumdan ilk rapora:
[5 dakikada demo](docs/kullanim/demo.md).

### Eklendi
- **Belgeler:** [5 dakikada demo](docs/kullanim/demo.md), genişletilmiş sorun giderme, yetkilendirme testinden önce
  yapılacaklar. Belgelerdeki bağlantılar ve komutlar artık testle denetlenir.
- **A-Faz 16.4 — sertleştirme** (ADR 0037)
  - `run.json`'da süreler ve aracın bellek kullanımı; yavaş işlemler koşu sonunda, önceki koşuya göre yavaşlayanlar
    `aegis diff`'te yazar.
  - `aegis doctor`: cihaz dili, dolu portlar, disk alanı; KVM için sorunun nedenine göre ipucu.
  - `docs/kullanim/ayarlar.md`: bütün ayarlar, koddan üretilir.
  - `network.raw_log_max_mb`: ham ağ kaydının bölünme sınırı.
- **Düzeltildi:** ham ağ kaydının bir parçası, son gelen büyük yanıt kadar sınırı aşabiliyordu.
- **Düzeltildi:** yetkilendirme testinde ikinci kullanıcı girişi, tek bir cihaz komutu yanıt vermeyince iptal oluyordu.
  Giriş bir kez daha deneniyor.
- **Kaldırıldı:** hiçbir etkisi olmayan `run.adaptive_settle`, `platform.android.snapshot_name` ve
  `platform.android.telemetry.meminfo_every_n_actions`. Ayar dosyanızda varsa silin.
- **A-Faz 16.3 — Docker ve örnek iş akışı** (ADR 0036)
  - `docker/Dockerfile`: emülatörüyle birlikte başsız çalışan imaj (x86_64 Linux + KVM). `docker stop` raporu yazdırır.
  - `docs/ornekler/github-actions.yml`: PR'da kısa koşu, rapor ve SARIF yüklemesi.
- **Düzeltildi:** emülatör açılırken Ctrl+C'ye basılınca aracın başlattığı emülatör açık kalıyordu.
- **A-Faz 16.2 — CI çıktıları** (ADR 0035)
  - `--format junit`: eşik üstündeki her bulgu başarısız bir test; denenmeyen alanlar "geçti" değil "atlandı" görünür.
    `--format` artık `aegis run` ve `aegis authz`'de de var.
  - `--suppressions suppressions.yaml`: bilinen bulgular gerekçesiyle (ve istenirse son tarihiyle) bastırılır. Raporda ayrı
    bölümde kalır, çıkış kodunu etkilemez; `aegis diff` onları "kapanan" saymaz.
- **Değişti:** beklenmeyen araç hatası 1 yerine 2 ile çıkar (1, "bulgu var" demek). Geçersiz `--format` 2 yerine 3 döner.
- **A-Faz 16.1 — Fuzz sözlüğü** (ADR 0034): uygulamanın kodundaki sabitler (metin karşılaştırmaları ve native
  kütüphanelerdeki metinler) formlarda girdi olarak denenir; yalnızca belirli bir kelimeyle tetiklenen hatalar da
  bulunabilir. `fuzz.max_dictionary_per_field` (0 = kapalı).
- **Düzeltme:** adı tanınmayan gönder düğmesi (ör. "Çalıştır") olan formlarda fuzz girdileri yazılıyor ama hiç
  gönderilmiyordu. Artık alanın altındaki en yakın düğmeye basılıyor.
- **Düzeltme:** stresten kalan tek bir çökme kaydı, yetkilendirme testinde ikinci kullanıcının girişini sessizce iptal
  ediyordu. Giriş bir kez daha deneniyor; yapılamazsa rapor nedenini yazıyor.
- **A-Faz 15 — Yetkilendirme testi ve kapsam koruması** (ADR 0008)
  - `authz.enabled: true`: koşunun sonunda yakalanan istekler ikinci bir kullanıcının kimliğiyle ve kimliksiz olarak
    **gerçek sunucuya** yeniden gönderilir. Varsayılan olarak kapalıdır; doldurulmuş `config/scope.yaml` gerektirir.
  - `AUTHZ-IDOR-001/002`: başka kullanıcının kaydına erişiliyor (kesin / olası). `AUTHZ-NOAUTH-001`: aynı veri kimlik
    bilgisi olmadan alınıyor. Raporda denenen uç noktaların tablosu var.
  - `aegis authz --run <koşu> [--dry-run]`: bitmiş bir koşunun kaydından, cihazsız.
  - İkinci kullanıcı `when: [authz_user_b]` akışıyla uygulamadan giriş yapar ya da kapsam dosyasındaki `sessions`
    bölümünde verilir.
  - Kapsam dışındaki adrese, izinsiz yöntemle ya da ayarlanan hızın üstünde istek gitmez; POST hiç yinelenmez.
  - AegisTarget 0.0.10: ikinci hesap, T17 ve T18.
- **A-Faz 14 — Ağ kaosu ve çevrimdışı oynatma** (ADR 0033)
  - `--enable-proxy-chaos`: koşunun son bölümünde sunucu yanıtları bilerek bozulur. Kurallar
    `payloads/chaos_rules.yaml` içinde; kendi dosyanız `--chaos-rules` ile verilir.
  - `NET-CHAOS-001`: bozuk yanıt uygulamayı çökertti. Bulgu bozulan alanı ve istisnayı, kanıt özgün ve bozulmuş
    yanıtı birlikte gösterir. `NET-CHAOS-002`: yüklenme göstergesi kapanmıyor.
  - Replay ve minimizasyon aynı uç noktayı aynı biçimde bozar.
  - `--offline-mock <flows.mitm>`: istekler önceki bir koşunun kaydından yanıtlanır, sunucu gerekmez.
  - AegisTarget'a T12 (eksik `items`) ve X13 (kapanmayan yüklenme göstergesi) eklendi.
  - Kaos bölümü kısa koşularda en az 60 sn sürer (`network.chaos.min_duration_s`).
- **Düzeltme:** yarıda kopan TLS bağlantısı sertifika reddi sayılmıyor (yanlış `NET-TLS-001`).
- **Düzeltme:** stres testi, hedef formun düğmesi ekrandayken dolambaçlı yola sapmıyor; formu daha sık buluyor.
- **A-Faz 13.4 — İleri yakalama** (ADR 0031, ADR 0032)
  - `network.ca_strategy: system_store_root`: root'lu emülatörde release build'in HTTPS'i de görülür. CA yalnızca hedef
    uygulamaya sistem CA'sı gibi gösterilir; sistem bölümüne yazılmaz, yeniden başlatma gerekmez.
  - `network.mode: wireguard` ve `aegis net wireguard`: proxy ayarını yok sayan uygulamaların trafiği WireGuard
    tüneliyle yakalanır. Tünele yalnızca hedef uygulama girer; tüneli araç açar ve kapatır.
  - İki yöntem de API 30, 34 ve 36 emülatörlerinde doğrulandı.
  - AegisTarget'a `direct` çeşidi eklendi: proxy ayarını yok sayar, backend'e `10.0.2.2` ile gider.
- **Düzeltme:** proxy açıkken emülatörde `10.0.2.2` adresine giden istekler zaman aşımına düşüyordu. Adres artık
  bilgisayara çevriliyor.
- **Düzeltme:** kapanmakta olan ekranın metin alanına yazılmaya çalışılınca 25 sn'ye kadar kaybediliyor, metin yeni
  ekranda başka bir yere yazılıyordu. Alan ekranda yoksa aksiyon artık hemen `ELEMENT_NOT_FOUND` döner.
- **Düzeltme:** stres testi, daha önce görülmemiş bir ekranda başladığında hedef formu eliyordu; aynı pencerenin bilinen
  hâllerinden giden yol da kullanılıyor.
- **Düzeltme:** yavaş cihazda giriş ekranı henüz çizilmemişken bakılınca giriş akışı (`only_if`) atlanıyordu.
- Cihaz testleri ve AegisTarget kabulü GitHub Actions'ta da koşuyor (`cihaz` etiketi ya da elle).
- **Kaldırıldı:** `network.ca_strategy: apex_inject`. Hiç çalışmamıştı ("henüz yok" hatası veriyordu); yerini
  `system_store_root` aldı.
- **A-Faz 13.3 — Ağ oracle'ları** (ADR 0030)
  - `NET-CLEAR-001/002`: şifresiz HTTP isteği; parola, token ya da oturum çerezi taşıyorsa kritik.
  - `NET-DUP-001`: düğmeye hızlı dokununca aynı istek birden çok kez gönderiliyor ve sunucu kabul ediyor.
  - `NET-5XX-001/002`: beklenmeyen girdiye sunucu hatası; hata yanıtında SQL hatası ya da stack trace.
  - `NET-REFL-001`: girdi HTML yanıtına kodlanmadan yazılıyor.
  - `PRIV-3P-001`: forma girilen değer üçüncü taraf bir adrese gidiyor. `config/scope.yaml` varsa
    `network.allowed_hosts` dışındaki adresler, yoksa bilinen analitik ve reklam adresleri sayılır.
  - Her istek onu tetikleyen aksiyona bağlanır; sunucuda değişiklik yapan düğmeler stres testinde öne alınır.
  - Ağ bulgularına isteğin maskeli özeti kanıt olarak eklenir; HTML raporda uç nokta tablosu var.
- **Düzeltme:** içeriği her gönderimde değişen formda (ör. arama sonuçları) fuzzer planı baştan başlatıyor ve fuzz
  süresinin tamamını o ekranda harcayabiliyordu. Plan ve stres sayacı artık ekrana değil forma bağlı.
- **Düzeltme:** her stres senaryosu önce sunucuya istek gönderen formda denenir; hedef ekrana o an ulaşılamıyorsa senaryo rastgele bir düğmede harcanmıyor, sıradaki hedefe
  gidiliyor.
- **Düzeltme:** uygulama her başlatmada doğal yönde açılır. Yatayda çöken uygulamayı Android yatay başlatıyordu; koşu,
  bir öncekinin nasıl bittiğine bağlı kalıyordu.
- AegisTarget 0.0.9: T06 (çift gönderim) ve arama ekranı (X11, X12) eklendi. Backend 0.1.2: `/search/page`.
- **A-Faz 13.2 — Cihazın proxy'ye bağlanması** (ADR 0029)
  - `aegis run --enable-proxy`: uygulamanın HTTP(S) trafiği koşu sırasında yakalanır. Cihaz ayarları guard ile yapılır
    ve geri alınır; proxy ölürse cihaz doğrudan ağa döner, koşu sürer.
  - `aegis cert export --format android-res|pem|der`: proxy CA'sını debug build'e eklemek için dosyaları üretir.
  - HTTPS yakalamanın çalışıp çalışmadığı koşu sırasında denetlenir; sonuç raporun başında ve sınırlamalarda yazar.
  - `NET-TLS-001`: uygulama proxy CA'sını reddediyor (güvenmiyor ya da sertifika sabitleme var). Google servislerinin ve
    öndeki başka uygulamanın retleri sayılmaz.
  - CA'yı reddeden adresler ilk retten sonra çözülmeden geçirilir: yakalama uygulamanın ağını kesmez.
  - `aegis replay` ve `aegis minimize` ağ yakalamalı koşuyu ağ yakalamayla oynatır.
- AegisTarget 0.0.8: backend'e bağlandı; T09 (düz HTTP giriş) ve X10 eklendi. Backend 0.1.1: `serve.py` ile HTTPS.
- **A-Faz 13.1 — Ağ yakalama çekirdeği** (ADR 0007; A13 dört PR'a bölündü)
  - `aegis net record [--port] [--duration] [--upstream-insecure]`: proxy'den geçen HTTP(S) trafiğini kaydeder.
    Çıktı: `network/flows.jsonl` (maskeli özet), `endpoint_map.json`, `openapi.json`, `sessions.json` (maskeli) ve
    `flows.mitm` (ham, **maskelenmez**; `network.record_offline_mock: false` ile kapanır).
  - mitmproxy ayrı süreçte çalışır. Süreç ölürse kayıt o ana kadar kalır ve raporda "Ağ yakalama kesildi" yazar;
    ana süreç ölürse proxy kendini kapatır.
  - Parola, token ve çerezler maskelenir; yakalanan bir token sonraki akışlarda nerede geçerse orada da.
  - `aegis doctor` ağ paketlerinin kurulu olup olmadığını gösterir.
- AegisTarget backend 0.1.0: `/login`, `/notes`, `/notes/{id}`, `/admin/stats`, `/search`, `/__reset` (T06, T09, T12,
  T17, T18'in sunucu tarafı).
- **A-Faz 12.3 — Servis, receiver ve provider** (ADR 0028)
  - Dışa açık servis ve receiver'lar bozuk extra'larla çağrılır (`CMP-CRASH-001`). Arka planda servis başlatma
    kısıtından doğan çökmeler bulgu sayılmaz, sınırlama olarak yazılır.
  - `CMP-PROV-001`: dışa açık provider izinsiz veri döndürüyor, SQL enjeksiyonuna açık ya da klasörü dışındaki
    dosyayı açıyor. Rapora veri değil, satır sayısı ve sütun adları yazılır.
  - Statik bileşen bulguları ile onları kanıtlayan dinamik bulgular birbirine bağlanır ("Aynı bileşen").
  - Raporda "Bileşen fazı" tablosu; `static.depth: full` provider yollarını (`UriMatcher`) koddan bulur.
- AegisTarget 0.0.7: X04–X09 ve `RefreshReceiver` (negatif kontrol) eklendi.
- **A-Faz 12.2 — Deep link fuzz'ı** (ADR 0027)
  - `COMPONENTS` fazı uygulamanın deep link'lerini de dener: intent-filter'lardan kurulan geçerli adres,
    13 segment ve 5 sorgu mutasyonu (`payloads/intent_extras.yaml` → `links`). Adres, gerçek bir bağlantı gibi
    örtük intent ile yalnızca hedef uygulamaya gönderilir.
  - `DL-REDIR-001`: parametredeki dış adres doğrulanmadan tarayıcıda ya da uygulama içi WebView'de açılıyor
    (CWE-601). Denemede hiçbir zaman çözülmeyen `.invalid` adresi kullanılır.
  - Aynı çökme hem arayüzden hem bileşen/deep link yolundan görülürse tek bulguda birleşir: kartta "Görüldüğü
    yol", şiddet ikisinin yükseği; `aegis diff` birleşen parmak izlerini de eşleştirir.
- AegisTarget 0.0.6: T11 doğrulandı; X02 ve X03 (açık yönlendirme) eklendi.
- **A-Faz 12.1 — Bileşen fuzzing: altyapı ve dışa açık Activity'ler** (ADR 0026; A12 üç PR'a bölündü)
  - `COMPONENTS` fazı: STATIC ipuçlarındaki dışa açık, izin korumasız Activity'ler keşiften önce doğrudan
    başlatılır (boş → intent-filter'a uyan → extra mutasyonları). Toplam sürenin en çok %10'u; kullanılmayan
    süre diğer fazlara dağıtılır.
  - `CMP-CRASH-001`: çökme, olay zamanından önceki bileşen başlatmasına bağlanır; bulguda girdi yazar, repro
    tek aksiyondur ve `aegis replay` ile tekrarlanır.
  - Tipli `IntentExtra` (string, int, long, float, bool, uri, dizi, null) ve `payloads/intent_extras.yaml`
    (12 anahtar, 24 mutasyon; `aegis payloads validate` denetler). Koddaki gerçek anahtarlar
    (`static.depth: full`) varsa onlar kullanılır.
  - Konsolda bileşen özeti; rapor sınırlamalarında denenmeyen bileşen türleri ve bütçeye sığmayan vakalar.
- AegisTarget: T10 (`ExportedDebugActivity`, `user_id` yoksa NPE) doğrulandı.

### Değişti
- `NET_CHAOS` fazı yalnızca `network.chaos.enabled` iken süre alır.
- Takılan salt okunur adb sorguları bir kez yinelenir; cihaz hatasıyla yarım kalan replay denemeleri yeniden
  üretme oranına katılmaz, ayrıca yazılır.
- Çökme başına ~2 sn kazanıldı: çökmesi raporlanmış sürecin ölüm kaydı artık bekletilmiyor (bütün fazlar).
- `OPEN_DEEP_LINK` artık `am start -W` beklemesi yapmaz; filtreye uymayan adres `DEEP_LINK_UNRESOLVED` döner.
- Replay, son adımdan sonra ekranı da gözler (ekrandan anlaşılan bulgular yeniden üretilebilir).
- `START_COMPONENT` aksiyonu tipli extra alır; Activity'ler her seferinde yeni örnek açar
  (`NEW_TASK | MULTIPLE_TASK`) ve `am` hataları kodla döner (`COMPONENT_DENIED`, `COMPONENT_NOT_FOUND`,
  `COMPONENT_BAD_INTENT`).

### Düzeltildi
- Çıktı bir dosyaya ya da boruya yönlendirildiğinde yerel kod sayfasında olmayan bir karakter (ör. Türkçe Windows'ta
  `→`) komutu artık yarıda kesmiyor.
- `aegis static` raporu tamamlanmış analize "Koşu erken bitti: static_complete" demiyor.

### Şema
- `report`: `Finding.origins`, `Finding.merged`, `Finding.linked`, `Report.components`.
- `config.network.upstream_insecure`: sunucu sertifikasını doğrulama (varsayılan `false`).
- `config.platform.android.components`: `extras_file`, `settle_ms`, `max_same_crash`.
- SCHEMA_VERSION: 1.0 (değişmedi) · FINGERPRINT_VERSION: 2 (değişmedi) · olay biçimi v1 · yapılandırma şeması 1.
  Kaldırılan üç ayar (yukarıda) eski ayar dosyalarında hata verir.

### Tespit matrisi
- Android, T01–T18, standard mod 15 dk + ağ kaosu + yetkilendirme, 3 tohum (kriter: ≥ %85, 3 tohumun 2'si; negatif
  yok): %100, %100, %100. Kaçırılan: yok. Yanlış pozitif: yok. Önceki turda tohum 3 %94'tü (T17: ikinci kullanıcının
  girişinde adb zaman aşımı); düzeltildi.
- 2 saatlik koşu (ağ kaosu açık): en yüksek bellek 280,9 MB (sınır 1 GB), son yarıda saatte 26,1 MB büyüme
  (sınır 30); kanıt kotası ve ham kayıt bölme devreye girdi, sınırlar aşılmadı.
- Bilinen sınır: keşif hızı 0,69–0,85 aksiyon/sn; TDD-2 §17 hedefi ≥ 1.

## [0.2.0] - 2026-12-12

Replay, minimizasyon ve koşu karşılaştırması (A-Faz 10) ile cihazsız APK statik analizi ve SARIF
çıktısı (A-Faz 11).

### Eklendi
- **A-Faz 11 — APK statik analizi** (ADR 0025)
  - `aegis static --artifact X [--depth manifest|full] [-f json,html,sarif] [--timeout] [--suggest-scope]`:
    cihazsız analiz. Çıktı sıradan bir koşu dizini (`mode: static`): rapor, HTML, SARIF, `aegis diff`.
  - Manifest kuralları `STATIC-AND-001`…`016` (TDD-2 §8.2 exported mantığı, tablo testli), NSC
    (`-NSC-001`…`004`/`-EXPIRED`), imza (`-SIG-001`/`-002`), native kütüphaneler.
  - `full` derinlikte kod kuralları `STATIC-AND-CODE-001`…`012`. DEX, xref grafiği kurmadan ayrı bir
    süreçte okunur; zaman sınırı dolunca o ana kadarki sonuçla devam edilir (kısmi sonuç + sınırlama).
  - Sır tarayıcı (`payloads/secret_patterns.yaml`, `STATIC-SECRET-*`): entropi, placeholder, test
    dizinleri, kütüphane tekrarı. Değer rapora maskeli yazılır.
  - `aegis run` (Android): kurulumdan önce STATIC fazı. Bulgular aynı rapora, ipuçları
    `static/hints.json`'a yazılır (dışa açık bileşenler + extra anahtarları, deep link desenleri, hostlar).
    `--no-static` ile kapanır.
  - Statik bulgularda `static_location` kanıtı (HTML "Konum (APK)", SARIF konumu); HTML'de
    "Statik analiz" bölümü.
  - SARIF 2.1.0 ilk sürüm (`aegis static -f sarif`, `aegis report -f sarif`).
  - Güvenli ZIP denetimi (üye sayısı, açılmış boyut, yol geçişi). Kapsam taslağı:
    `scope.suggested.yaml`.
  - AegisTarget 0.0.5: T13 `allowBackup`, T14 `ExportedDebugActivity`, T15 `strings.xml`'de sahte AWS
    anahtarı, izin korumasız `NotesProvider`. A12 için eklenenler: T10 (`user_id` extra'sı yoksa NPE), T11
    (`notes://open/abc` → NumberFormatException).
- **A-Faz 10 — Replay, minimizasyon ve diff** (ADR 0024)
  - `aegis replay <koşu> [--until F-xxxx] [--full] [--mode strict|tolerant] [--reset …] [--attempts N]
    [--config]`: kayıtlı aksiyonları orkestratörün `REPLAY` fazında yeniden oynatır.
    - Başlangıç: seçilen seviyede sıfırlama (varsayılan `clear_data`) + setup flow'lar.
    - Setup flow ve kurtarma aksiyonları oynatılmaz, yeniden tetiklenir.
    - Kısaltılmış uzun payload'lar `payload_id` + tohumdan yeniden üretilir; canary'ler aynı değerle izlenir.
    - Her adımda `screen_hash_before` karşılaştırılır; sapma `technical/replay_divergence`.
    - Hedef bulgunun parmak izi görülünce durur; rapora `report.replay` ve HTML "Replay" bölümü.
  - `aegis minimize <koşu> --finding F-xxxx [--max-attempts 30] [--time-budget]`: her denemesi bir replay
    olan ddmin. Önce kayıttaki ekran geçişlerinden adaylar (başlangıçtan son ekran girişine en kısa yol +
    sonrası) denenir. Sonuç özgün koşuya koşu sonrası `finding_minimized` olayı olarak eklenir; bulgu
    `repro.minimized`, HTML'de "Minimal adımlar".
  - `aegis diff <a> <b> [--json] [--fail-on-new]`: parmak iziyle yeni / kapanan / süren.
  - AegisTarget: `-PaegisFixT01=true` derlemesi T01'i düzeltir (`0.0.4-fixT01`, diff kabulü için).

### Düzeltildi (A11)
- Süreç ölümü senaryosunda son görevlerden geri yükleme yeni süreci PID ile tanıyor (dolu events tamponunda
  am_proc_start sayısı değişmediği için `process_started: false` görünüyordu).

### Değişti (A10)
- Kullanıcı belgeleri ve rapor kartı: replay komutu artık çalışıyor ("v1.0'da gelecek" notu kalktı).

### Şema (A11)
- `config.static.enabled`. `report.static` artık dolu (statik özet + ipuçları); statik bulgularda
  `repro: null`.

### Şema (A10)
- `report.replay` (isteğe bağlı). `phase_changed.to` artık `replay` olabilir; `finding_minimized` koşu
  bittikten sonra eklenebilen tek olay türü (`POST_RUN_KINDS`).

## [0.1.0] - 2026-12-11

İlk sürüm (Doküman 4, M2 → v0.1): bir APK'yı yerel Android emülatöründe keşfeder, fuzz'lar, stres
uygular ve bulguları kanıtlarıyla tek dosya HTML rapora yazar. Kurulumdan ilk rapora:
[docs/kullanim/](docs/kullanim/README.md).

### Eklendi
- **A-Faz 9 — Kanıt deposu ve HTML rapor** (ADR 0022)
  - `evidence/`:
    - içerik adresli kanıt deposu (sha256), ekran görüntüleri için halka tampon, `pin`, disk kotası;
    - ekran görüntüsü politikası (yeni ekran / her N aksiyon / bulgu anında; FLAG_SECURE notu);
    - maskelenmiş log tamponu ve `log_window:-Xs:+Ys`.
  - `engine/evidence_collector.py` oracle'ların kanıt isteklerini karşılar:
    - ekran görüntüsü, bulgudan önceki görüntülerle birlikte;
    - maskelenmiş UI ağacı;
    - olaydan sonra kesilen log penceresi;
    - ham çökme/ANR bloğu;
    - depolama alıntısı.

    Her bağlama yeni bir `evidence` olayıdır.
  - `BaseDriver.drain_log_lines`. Android'de hedef paketin süreçlerine ait `main/system` satırları
    toplanır.
  - `report.html`:
    - tek dosya, dış istek yok (CSP), autoescape;
    - yönetici özeti, sınırlamalar;
    - filtrelenebilir ve gruplanabilir bulgu kartları: kanıt galerisi, katlanır ham kayıt/log, aksiyon
      zinciri;
    - stres, keşif haritası ve bellek/CPU (SVG);
    - koyu/açık tema, yazdırma.

    `aegis run` artık bunu da yazar.
  - `aegis report <koşu dizini> [--format html,json]`: raporu olaylardan yeniden üretir.
  - Otomatik sınırlamalar: depolama okunamadı, UI ağacı okunamayan ekranlar, kanıt kotası aşıldı.
  - `scripts/detection_matrix.py`: raporları `expected_findings.yaml` ile karşılaştırır. Beklenen
    bulgulara `match` ayırıcısı eklendi.
  - Kullanıcı belgeleri (`docs/kullanim/`): kurulum, ilk koşu, raporu okumak, sık sorunlar.
- **A-Faz 8 — Stres Modu ve Süreç Ölümü Senaryosu** (ADR 0021)
  - `engine/stress.py`: stres fazında tohumlu senaryo seçimi:
    - rapid tap;
    - işlem sırasında döndürme (gönderim dokunuşundan 100–500 ms sonra);
    - arka plan → ön plan;
    - art arda BACK;
    - bellek baskısı;
    - süreç ölümü + son görevden geri yükleme.

    Etkin her senaryo önce bir kez denenir (tohumlu sıra), sonra ağırlıklı seçime geçilir; kısa
    koşuda süreç ölümü atlanmaz. Gönderim adaylı ekranlar önce seçilir ve gerekirse `path_to` ile oraya
    gidilir. Süreç ölümünde forma canary yazılır; geri yüklenen ekran ve alan karşılaştırılır.
  - Yeni aksiyon türü `SYSTEM` (`trim_memory`, `kill_background`) ve `MEMORY_PRESSURE`/`PROCESS_KILL`
    yetenekleri. `kill_background` hedef öndeyse `am kill`'i hiç çağırmaz (`TARGET_IN_FOREGROUND`).
    PID'ler önce araç kaynaklı ölüm olarak işaretlenir, bu yüzden STAB-DEATH-001 üretilmez.
  - Android sürücüsü:
    - `FOREGROUND via=recents`: son görevlerden dönüş; başarı `am_proc_start` ile doğrulanır, olmazsa
      başlatıcıya düşülür.
    - `TAP rotate_after_ms`: dokunuştan sonra döndürme, gecikme ölçülür.
    - `BACK count`/`interval_ms`: art arda BACK, aralıklar ölçülür.
    - `BACKGROUND duration_ms`.
  - Rapor: `report.stress`:
    - rapid tap aralığının hedefi ile gerçekleşen ortalama, p95 ve en büyük değeri;
    - dokunuştan döndürmeye gecikme;
    - süreç ölümü ve geri yükleme sonuçları.

    Rapid tap tekil dokunuşlara düştüyse ya da süreç ölümü çalışmadıysa bu `limitations`'a yazılır.
    CLI özeti aynı satırları gösterir.
  - Mod profilleri: varsayılan ve aggressive senaryo ağırlıkları.
  - Fake sürücü: `SYSTEM`, son görevden geri yükleme (`when.restore`), dokunuştan sonra döndürme
    (`when.rotate_after_tap`), art arda BACK; senaryo `stress.yaml`.
  - AegisTarget v5 (0.0.4): **T16**. Düzenleyici taslağı ViewModel'de `lateinit` tutuluyor; süreç
    ölümünden sonra geri yüklemede atanmamış olduğu için `UninitializedPropertyAccessException`.
- **A-Faz 7 — Fuzzing, Payload Kütüphanesi ve Canary** (ADR 0010)
  - `payloads/fuzz_payloads.yaml` (33 payload: sınır/uzunluk, Unicode, Türkçe İ/ı/ğ dönüşümleri, tip
    uyuşmazlığı, biçim dizesi, enjeksiyon, canary) ve `payloads/prompt_injection.yaml` (yalnızca sohbet
    alanlarında). `engine/payloads.py`: şema doğrulama, deterministik üreteçler (`repeat`, `unicode_mix`,
    `template`, `canary`; aynı `payload_id` + tohum → aynı bayt), alan tipine göre tohumlu seçim,
    `ui_injectable: false` süzgeci. `aegis payloads list|validate`.
  - `engine/field_inference.py`: parola bayrağı → giriş tipi → ipucu/kimlik/içerik açıklaması → yakın
    etiket (TR+EN anahtar kelimeler, kelime düzeyinde, Türkçe harf sadeleştirme) → `free_text`.
  - `engine/fuzzer.py`: alan × payload planı (tohumlu, alanlar arasında sırayla), vaka = girdi → diğer
    alanlara geçerli değer → gönderim düğmesi; bitmemiş forma `path_to` ile dönüş; keşifte satır içi
    fuzz (`inline_cases_per_screen`). Fuzz fazında aksiyonları fuzzer seçer, iş kalmazsa keşif.
  - `engine/canary.py` + `core/textsearch.py`: `AGC-<ad alanı>-<sıra>-<crc>` (parola: `Agc!…`), ad alanı
    tohumdan; `CanaryRegistry` (`CanaryLookup`), saf Python Aho-Corasick. Setup flow `secret: true`
    değerleri de izlenir (maske belirteciyle).
  - Depolama: `BaseDriver.scan_storage` + `storage_scan` olayı; Android `drivers/android/storage.py`
    (`run-as find/stat/cat`; prefs anahtarı, SQLite TEXT/BLOB + WAL, boyut sınırları, maskeli alıntı).
    Tarama her 120 sn, parola canary'li gönderimden sonra (en geç sonraki dokunuştan önce) ve koşu sonunda.
  - Logcat: izlenen değerler Aho-Corasick ile; hedef dışı süreç eşleşmesi `own=false` (PRIV-LOG-003);
    uiautomator2'nin kendi `UiObject2: Setting text to` logu elenir.
  - Oracle'lar: `canary_leak` (PRIV-LOG-001/002/003), `storage_plaintext` (PRIV-STORE-001/002),
    `input_length` (INP-LEN-001).
  - Sırlar (`${env:}` + flow `secret: true`) cihaz olaylarında ve depolama taramasında da maskelenir;
    olay günlüğünde 1000 karakteri aşan payload/`text_after` kısaltılır (`payload_len`,
    `text_after_length`).
  - Fake sürücü: `max_length`, `logs_inputs`, `stores_inputs` (+`encrypted`), gönderimde tetiklenen
    hata koşulu (`when.field`), `finish`, `debuggable`; senaryo `privacy.yaml`.
  - AegisTarget v4 (0.0.3): T07 (giriş denemesi `Log.d`'ye parolayla), T08 (parola düz
    `login_draft.xml`'e), negatif kontrol (`EncryptedSharedPreferences` `secure_prefs`).

- **A-Faz 6 — Keşif, Ekran Soyutlama, Kurtarma ve Setup Flow'lar**
  - `engine/screen_abstraction.py` (ADR 0020): ekran kimliği artık motorda. L0 (uygulama + pencere),
    L1 (+ etkileşimli öğelerin sınıf/kimlik çoklu kümesi, tekrar 3'te kesilir), L2 (+ normalize statik
    metinler; kullanıcı girdisi, parola ve kaydırılabilir liste içeriği hariç), L3 (+ işaretli/etkin
    durumları). Normalizasyon: canary → `<canary>`, e-posta → `<email>`, tarih/saat → `<dt>`, 24+
    karakterlik token → `<tok>`, rakam → `#`. `abstraction_level: auto`: bir L1 altında
    `refine_threshold`'dan fazla farklı L2 görülürse o ekran kalıcı olarak L2'ye inceltilir; karar
    `screen_observed.abstraction_level`'a yazılır.
  - `engine/screen_graph.py`: düğüm/kenar (aksiyon imzası: tür + kararlı locator, sınır yok)/deneme/
    hatalı aksiyon kayıtları, `path_to` (BFS, yalnızca tekrar oynatılabilir hedef içi kenarlar),
    `reachable`, `screen_graph.json` (koşu dizininde).
  - Stratejiler: `unvisited_first` (**varsayılan**; denenmemiş aksiyon → denenmemiş aksiyonu kalmış en
    yakın ekrana BFS yolu → en az denenen → en az ziyaret edilen ekran; çökme/ANR'ye karışmış aksiyonlar
    cezalı), `weighted_novelty` (yenilik/dış uygulama/hata/tehlike ağırlıkları), `coordinate_grid`
    (ağaçsız ekranlarda ızgara, üst %8 hariç; ekran kimliği 8×8 ortalama algısal hash). Tehlikeli
    desenler (`çıkış`, `hesabı sil`…) `dangerous_probability` ile seçilir ve ardından setup flow'lar
    yeniden çalışır; `avoid_patterns` hiç seçilmez. `allowed_foreign_apps` içinde en fazla
    `foreign_app_max_actions` aksiyon.
  - `engine/recovery.py`: kurtarma merdiveni — hedef dışı → BACK ×2 → FOREGROUND; süreç ölü → LAUNCH;
    içerik `stuck_after_actions` aksiyondur değişmiyorsa → BACK → RESTART; aynı başlatma çökmesi art
    arda `crash_loop_threshold` kez → CLEAR_DATA (+ setup flow) → SNAPSHOT/REINSTALL → koşuyu bitir;
    sürücü hatası (`DriverError`) → `reconnect()`. Her basamak `recovery` olayı.
  - `engine/setup_flows.py`: deklaratif akışlar (`tap`, `long_press`, `input_text`, `clear_text`, `back`,
    `wait`, `expect`), `when: [after_launch, after_clear_data, after_reinstall, after_snapshot]`,
    `only_if` (oturum hatırlanıyorsa atla), öğeyi `timeout_s` boyunca bekleme, `secret: true` ve
    `${env:}` değerleri olaylarda `***REDACTED:…***`. Başarısız akış koşuyu durdurmaz (rapor sınırlaması).
  - Oracle'lar: `ui_stuck.py` (UX-STUCK-001: içerik değişmiyor ve BACK de etkisiz; yakın zamanda
    ANR/çökme varsa üretmez), `error_dialog.py` (UX-ERRDLG-001: TR+EN genel hata metinleri, tek başına
    `null`/`undefined`/`NaN`, ekrana sızmış istisna adı), çökme döngüsü bulgusu (STAB-CRASH-003,
    "kalıcı bozuk durum").
  - `AndroidDriver`: CLEAR_DATA sonrası kurulumda okunan çalışma zamanı izinleri `pm grant` ile geri
    verilir (`dumpsys package` ayrıştırıcısı); SNAPSHOT (`aegis_<pkg>_<port>_<apkhash8>`, isteğe bağlı);
    `reconnect()`; `declared_screens` kısa adla (launcher ve kütüphane Activity'leri hariç).
  - Rapor: kapsam bölümü (ziyaret edilen/edilmeyen Activity'ler, seviye dağılımı, inceltilen ekran
    sayısı, grafik özeti); tek Activity'li uygulamada kapsam sınırlaması; başarısız setup flow ve
    kullanılamayan snapshot sınırlama olarak.
  - Fake sürücü: kalıcı bayraklar (`sets_flag`/`clears_flag`/`toggles_flag`, `start_if`), dış uygulama
    (`opens_app`), BACK'i engelleyen ekran (`back_blocked`), zorunlu giriş (`requires_input`), hata
    koşulu `when.flag`. Senaryolar: `login_gate.yaml`, `traps.yaml`, `deep.yaml`.
  - AegisTarget v3 (0.0.2): giriş zorunlu (yalnızca demo hesabı; oturum hatırlanır), Ayarlar'da
    "Deneysel senkron" açıkken "Şimdi senkronize et" → `IllegalStateException` (X01, giriş arkasında);
    `aegis_setup_flows.yaml`.
  - Kabul (aegis34, API 34, WHPX; 10 dk'lık koşular, seed 11/12/13, setup flow'lu): `unvisited_first`
    ortalama 13,3 ekran (14/15/11), `random_walk` 10 (10/10/10) → +%33; kenar sayısı 93 / 52. Gizli
    çökme X01 setup flow'lu 6 on dakikalık koşunun 6'sında bulundu; flow'suz koşular (seed 7 ve 11)
    giriş ekranını geçemedi ve bulamadı. Uygulama dışına 161 çıkışın hepsinden ≤ 3 aksiyonda dönüldü;
    art arda en fazla 1 yeniden başlatma, hiçbir koşu kilitlenmedi.
- **A-Faz 5 — Olaylar, Telemetri ve Kararlılık Oracle'ları**
  - `drivers/android/logcat.py`: `-v epoch` satır ve `am_*` ayrıştırıcıları (API 30'un 8 alanlı
    `am_crash`'i dahil); saatsiz `EventAssembler` — Java `FATAL EXCEPTION` / native tombstone /
    `ANR in` bloklarını toplar, `am_crash`/`am_anr` ile **tek olaya birleştirir** (pid + zaman penceresi;
    native'de süreç adı), hedef paket dışını (ör. boot'ta çöken systemui) eler; tombstone gelmezse libc
    "Fatal signal" yedeği; crash buffer kaçarsa `am_*` tek başına olay olur. `PidTracker` canlı PID
    kümesiyle çalışır (çökme sonrası otomatik yeniden başlatmada `pidof` iki PID döndürür) ve aracın
    kendi durdurduğu süreçleri işaretler. `LogcatHub`: üç okuyucu thread (`crash`, `events`,
    `main,system` — ikincisi thread içinde süzülür), kopmada üstel geri çekilme (0,5 → 8 sn) ve `-T`
    ile kaldığı yerden devam, `log_stream_restarted` bildirimi; tamponları 16 MB'a büyütür ve
    kapanışta özgün boyutlarına döndürür. `watch_strings` eşlemesi hedefin kendi PID'leriyle sınırlı.
  - `drivers/android/exit_info.py`: toleranslı `dumpsys activity exit-info` ayrıştırıcısı (API 34
    satır içi ve API 30 satır başına alan biçimleri, bilinmeyen alan/sebep), `enrich_process_death`:
    kaçan çökme/ANR'yi doğru türe çevirir, `LOW_MEMORY` → OOM, beklenen sebepleri düşürür.
  - `drivers/android/telemetry.py`: `parse_meminfo` (PSS/RSS, Java/Native heap, Activities, Views),
    `parse_proc_stat`, `CpuSampler` (süreç toplamı çekirdeğe normalize + ana thread tek çekirdeğe göre),
    thread ve (debuggable) fd sayısı.
  - `AndroidDriver`: `drain_events` (logcat + diyaloglar; süreç ölmüşse ya da çökme bloğu bekliyorsa
    tamamlanmasını en fazla 3,25 sn bekler, ölümleri exit-info ile zenginleştirir), `collect_telemetry`
    (bellek/CPU/thread/fd), cihaz saat ofseti (`date +%s%N` 3 örnek medyanı → `clock_offset_ms`;
    olay zamanları host saatine), yetenekler: `CRASH_EVENTS`, `MEMORY_METRICS`, `CPU_METRICS`,
    API 30+'da `EXIT_REASON`. Araç kaynaklı force-stop / `pm clear` / yeniden kurulum PID'leri önceden
    işaretlenir (STAB-DEATH-001 üretmez).
  - `BaseDriver.drain_notices()` (ADR 0018): sürücü teknik bildirimleri `technical` olayı olur; rapor
    `log_stream_restarted` ve `exit_info_unavailable`'ı sınırlama olarak (tekilleştirilmiş) yazar.
  - Oracle'lar: `anr.py` (STAB-ANR-001; diyalog yalnızca log olayı yoksa), `process_death.py`
    (STAB-DEATH-001, STAB-OOM-001), `memory_trend.py` (PERF-MEM-001 doğrusal regresyon + R²,
    PERF-MEM-002 aynı pencerede artan Activity sayısı), `cpu_hang.py` (PERF-CPU-001, ana thread CPU'su);
    `crash.py` stack'siz olaylarda (`am_crash`/exit-info) anahtarı istisna/sinyalden kurar.
  - Motor: korelasyon penceresi cihaz olayının kendi zamanına göre; yeniden başlatmadan önce bekleyen
    olaylar boşaltılır (gecikmeli çökme STAB-CRASH-003 sayılmaz).
  - AegisTarget v2: `HeavyActivity` (T02 ANR), `NativeActivity` + JNI `libaegisnative.so` (T04
    `abort()`), `LeakyActivity` (T05 statik liste); NDK 28.2 + CMake 3.22.1.
  - Fixture'lar (gerçek API 34 ve API 30 yakalamaları): `logcat/{java_crash, interleaved_two_pids,
    native_abort, anr_input, am_events, am_events_api30}`, `dumpsys_exit_info_api{30,34}`,
    `meminfo_api{30,34,34_leak}`, `proc_stat`; elle türetilmiş `java_crash_caused_by`, `native_segv`,
    `anr_broadcast`, `dumpsys_exit_info_api33`.
  - Kabul (aegis34 API 34 ve aegis30 API 30): T01–T05 hedefli tetiklemede doğru rule_id ile yakalandı;
    her çökme tek olay (crash buffer + `am_crash`); araç force-stop'ı olay üretmedi, `kill -9`
    STAB-DEATH-001 (exit-info: SIGNALED); koşu ortasında `adb kill-server` sonrası akışlar yeniden
    bağlandı ve sonraki çökme yakalandı.
- **A-Faz 4 — UI Ağacı, Girdi ve Android Sürücü Cephesi**
  - `drivers/android/ui.py`: saf `parse_screen`/`parse_hierarchy` (öznitelik ve tip eşleme tabloları,
    `structural_path`, kararlı `element_id`, görünmez/ekran dışı öğe ve çerçeve kabı süzme, boş alanın
    ipucunu metin sanmama, Compose test etiketleri), `tree_available` sezgisi (tek kanvas → Flutter/oyun),
    L1 ekran hash'i (tam soyutlama A6'da), `UiReader` (u2 → sıkıştırılmış → `uiautomator dump` yedeği,
    zaman aşımı bekçisi), ön plan tespiti (`app_current` + `dumpsys window` yedeği).
  - `drivers/android/input.py`: `LocatorResolver` (resource_id → content_desc → sınıf+metin → yapısal yol
    → sınırlar); her `ActionType` için birincil + yedek yol; metin girişi erişilebilirlik `ACTION_SET_TEXT`
    ile doğrudan alana yazılır (dokunmadan, klavye açılmaz; yatayda tam ekran IME sorunu yok), olmazsa
    parçalı `send_keys` (IME değişikliği önce guard'a); `text_after` geri okuma (uzunsa uzunluk + hash);
    RAPID_TAP gerçek aralıkları `achieved.intervals_ms`'e; döndürme öncesi döndürme ayarları guard'a.
  - `drivers/android/system_dialogs.py`: çökme / ANR / izin / belge seçici tanıma (EN + TR) ve tohumlu
    politika (%80 izin ver / %20 reddet; ANR'de bir kez bekle).
  - `drivers/android/driver.py`: `AndroidDriver` — dürüst yetenek bildirimi (çökme olayları ve
    bellek/CPU A5, ağ A13 henüz beyan edilmez), preflight (TDD-2 §6.13: adb, cihaz, API, APK uyumu,
    dil, uiautomator2), kurulum + guard + cihaz hazırlığı, diyalogları `get_screen` içinde kapatıp
    `system_dialog` olayı, FLAG_SECURE tespiti, telemetri (canlılık/PID/ön plan), idempotent teardown.
  - Guard: döndürme anahtarları test değerinde olsalar bile koşu başında kaydedilir; `track_setting`
    başka aracın yaptığı değişikliği önceden kaydeder.
  - `aegis run --platform android` (`--device`, `--avd`): gerekirse emülatörü başlatır
    (`run.json`'a `emulator_owned`), yalnızca kendi başlattığını kapatır.
  - AegisTarget v1: Login (View) → Main (Compose) → EditorFragment (View) → Settings; T01 ve T03.
  - Fixture'lar: gerçek emülatörden `ui_view_login`, `ui_compose_main`, `ui_view_editor`,
    `ui_permission_dialog`, `ui_crash_dialog`; elle `ui_anr_dialog`, `ui_flutter_empty`, `ui_webview`.
  - Sürücü sözleşme testleri Android parametresiyle (`-m device`).
  - Kabul (aegis34, API 34, WHPX): 120 sn'lik koşu 10 ekran hash'i, izin diyaloğu politikası olaya
    yazıldı, teardown sonrası `--check-clean` temiz ve ayarlar birebir aynı; ağaç okuma p95 0,20 sn,
    TAP+settle 0,48 sn; 10.000 karakter + emoji girdisi `text_after` ile doğrulandı.
- **A-Faz 3 — ADB Katmanı, Emülatör, Cihaz Hazırlığı (Guard) ve Kurulum**
  - `drivers/android/adb.py`: argüman listesiyle çalışan `AdbClient` (`run`/`shell`/`exec_out`/
    `popen_stream`); cihaz tarafındaki her argüman `shlex.quote` ile tırnaklanır; hatalar
    `DeviceUnavailable` / `DriverTimeout` / `InstallFailed(code)` olarak sınıflandırılır; `reconnect()`,
    `list_devices()`, `adb version` ayrıştırma.
  - `drivers/android/sdk.py`: SDK arama sırası `ANDROID_HOME` → `ANDROID_SDK_ROOT` → `C:ndroid-sdk` →
    `~/Android/Sdk` → `%LOCALAPPDATA%\Android\Sdk` → `PATH`.
  - `drivers/android/emulator.py`: `start_avd` (aynı AVD açıksa ona bağlanır, `owned=False`; boş port
    seçer; `-no-snapshot-save` ile AVD'nin açılış durumu kirlenmez), 4 koşullu `wait_boot`, snapshot
    kaydet/yükle/listele, yalnızca aracın başlattığı emülatörü kapatan `kill`, `-accel-check`.
  - `drivers/android/device_state.py`: `DeviceStateGuard` (girdi değişiklikten önce diske yazılır + fsync;
    ters sırayla geri yükleme, hata olsa da devam; `http_proxy` için `:0`; `is_clean`), `prepare_device`.
  - `drivers/android/install.py`: girdi tipi tespiti, androguard ile APK meta verisi (ABI'ler dâhil),
    `check_compat` (minSdk blocker, ABI uyarı, debuggable bilgi), `-t`/`-d` ile yeniden denemeli kurulum,
    farklı imzalı kurulu paket yalnızca `allow_uninstall_existing: true` ise kaldırılır; `verify_installed`
    (`pm path` + `versionCode`), `uninstall`.
  - `aegis devices`; `aegis doctor --platform android` (adb sürümü, hızlandırma, AVD'ler, cihaz durumu,
    API seviyesi, geri yüklenmemiş guard'lar — her biri için düzeltme ipucu), `--restore <run_dir>`,
    `--check-clean <run_dir>`.
  - Cihaz testleri (`-m device`): zararlı payload listesi gerçek cihaz kabuğunda literal kalıyor; guard
    ile ayar değiştir → geri yükle → temiz; çökme simülasyonu sonrası `aegis doctor --restore`;
    AegisTarget kurulumu + doğrulama.
- **A-Faz 2 — Motor İskeleti ve Fake Sürücü**
  - `drivers/fake`: YAML sahte uygulama modeli (ekranlar, geçişler, `tap`/`input`/`rapid_tap`/`rotate`/
    `background`/`visit_count_gt`/`launch` tetikleyicili enjekte hatalar, bellek eğrisi, sızıntı) ve
    deterministik `FakeDriver` (sanal saat, sıralı PID, modelden türetilen stack trace'ler).
  - `tests/fixtures/fake_apps/notes.yaml`: AegisTarget'ın sahte ikizi (T01, T02, T03, T05, T06 benzeri).
  - Motor: durum makinesi (izinsiz geçiş hata verir), faz planı + bütçe, orkestratör (tek thread döngü,
    oracle dağıtımı, yeniden başlatma/ön plana getirme kurtarması, Ctrl+C 1/2/3 davranışı, her koşulda
    teardown), bulgu yöneticisi (parmak izi → tekilleştirme → şiddet tablosu), `random_walk` stratejisi.
  - `oracles/crash.py`: STAB-CRASH-001/002/003.
  - `reporting`: `events.jsonl`'dan `report.json` + `findings.json` (sınırlamalar listesiyle).
  - `aegis run --platform fake` (`--duration`, `--seed`, `--mode`, `--config`, `--out`, `--strategy`,
    `--fail-on`); sürücü sözleşme testleri (`tests/contract`).
  - Kabul: 60 sn'lik koşu < 0,5 sn'de bitiyor ve döndürme çökmesini buluyor; aynı tohumla `events.jsonl`
    bayt bayt aynı; 10 tekrarlanan çökme → 1 bulgu, `occurrences=10`.
- **A-Faz 1 — Çekirdek Sözleşmeler**
  - `core/`: modeller (`ActionResult.achieved`), bulgular (+ `FindingCandidate`), ipuçları, canary
    modelleri, `report.json` şeması; olay günlüğü (`EVENT_KINDS`, katı yazıcı / hoşgörülü okuyucu);
    hata hiyerarşisi + çıkış kodları; `Clock`/`FakeClock`; tohum türetme (`RunContext.rng`).
  - Katmanlı yapılandırma (`default_profile` < profil < `--config` < `AEGIS_<BÖLÜM>__<ANAHTAR>` < CLI),
    `${env:VAR}` çözümleme (değerler maskelenecek sır olarak işaretlenir), `config_sha256`,
    alan yolunu gösteren hata mesajları; LLM adresi yalnızca loopback.
  - `ScopeGuard` (joker, IP/CIDR, port, yasak liste önceliği, boş yetki beyanında aktif test yok),
    `Redactor` (idempotent), parmak izi normalizasyonu (`FINGERPRINT_VERSION = 1`), koşu dizini,
    ad → sınıf kaydı, şiddet tablosu yükleyici.
  - Arayüzler: `BaseDriver` (+ `watch_strings`), `Oracle` / `OracleContext` / `CanaryLookup`,
    `ExplorationStrategy`.
  - `config/`: `default_profile.yaml`, `profiles/{quick,standard,aggressive}.yaml`,
    `severity_rules.yaml`, `scope.example.yaml` (pakete gömülü).
  - `aegis schema export [--check]` → `docs/schemas/{report,events,config}.schema.json`; CI şemaların
    güncel olduğunu ve şema değiştiğinde bir ADR'nin de değiştiğini denetler; `core` kapsamı ≥ %90 kapısı.
  - ADR 0006, 0013, 0015, 0016, 0017.
  - A0/A1 gözden geçirmesi düzeltmeleri: maskeleme var olan maskelere dokunmuyor (idempotentlik),
    `run.phase_ratios` ve `permission_dialog_policy` katmanlar arasında bütün olarak değişiyor,
    ortam değişkenleri YAML 1.1 ile yorumlanmıyor (`no`, `0123` metin kalır), skaler bölüm
    `ConfigError` veriyor, joker desende sondaki nokta, olay okuyucu akışlı ve satır numaralı hata
    veriyor, parmak izinde `Suppressed:` blokları yok sayılıyor; K3/K6 kırmızı çizgileri genişledi.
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

### Değişti (A9)
- Stres motorunun hedef ekrana giderken yaptığı gezinme adımları ekran grafiğine kenar olarak yazılıyor;
  yalnızca stres senaryosu aksiyonları hariç (keşif haritasında eksik geçişler).
- Raporda "Replay" komutunun v1.0'da geleceği belirtiliyor; v0.1'de tekrar üretmek için aynı tohumla
  koşulur.
- Android telemetrisi debuggable uygulamada her bellek örneğinden önce GC zorluyor
  (`run-as <paket> kill -10 <pid>`, `telemetry.gc_before_meminfo`, ADR 0023). PERF-MEM-002 GC'li örneklerde
  "düşmeden en az 2 artış" kuralını kullanıyor; toplanmamış Activity'lerin gürültüsü T05'i kaçırtıyordu.
  `telemetry.fd_metrics` artık gerçekten okunuyor.

### Düzeltildi (A9)
- Halka tampondan silinen ekran görüntüsü aynı içerikle yeniden yazılınca motor `list.remove` hatasıyla
  duruyordu (30 dk'lık kabul koşusu 9. dakikada kesildi).
- Çökmenin log penceresinde istisna satırı yoktu: `FATAL EXCEPTION` + stack yalnızca crash tamponunda.
  Artık crash akışı da kanıt bağlamına giriyor (cihaz testi `test_android_a9_device` bunu yakaladı).
- `scripts/detection_matrix.py` koşu dizinini de kabul ediyor (önceden `PermissionError`).
- Stres fazı etkin her senaryoyu önce bir kez deniyor; kısa koşuda süreç ölümü (%10) hiç seçilmeyebiliyordu
  (A8 dalında düzeltildi).

### Değişti (A8)
- Rapordaki "fuzz ve stres keşifle yürüdü" sınırlaması kaldırıldı (A7'den beri eskiydi); yalnızca bileşen
  fazı için kaldı.

### Düzeltildi (A7)
- Tehlikeli aksiyonlar (çıkış, hesabı sil) artık yol planında kullanılmıyor (A6 hatası): fake'te
  `unvisited_first` giriş ekranına "çıkış" üzerinden giden planı her setup flow'dan sonra yineliyordu
  (300 sn'de 230 çıkış).
- Setup flow'da `${env:}` olmadan düz yazılmış `secret: true` değerler de maskeleniyor.
- Oracle'lar `action_performed` olayında ilgili aksiyonu görebiliyor (aksiyon kaydı olaydan önce).

### Düzeltildi (A5 cihaz doğrulamasından)
- UI ağacı ekran boyutu dökümün `<hierarchy rotation>` değerine göre yönlendirilir: cihaz/uygulama
  yatayken sağdaki öğeler (ör. "Ayarlar", FAB) "ekran dışı" sanılıp atılıyordu.
- Klavye tespiti `mInputShown`'ı esas alır: API 30'da `mIsInputViewShown=true` klavye kapandıktan
  sonra da kalıyor, gereksiz BACK uygulamadan çıkarıyordu.

### Değişti (A6)
- Varsayılan keşif stratejisi `unvisited_first` (A2–A5'teki `random_walk` geri düşüşü kalktı).
- `explore.max_actions_per_screen` art arda sayılır (toplam değil).
- `platform.android.use_snapshot` varsayılanı **false** (ADR 0020: WHPX'te snapshot yükleme emülatörü
  çökertti / Android sistemini bozdu; her snapshot ~RAM boyutunda disk).
- `screen_observed` olayına `abstraction_level`, `visits`, `texts`; olay metin değişince de yazılır.
- `recovery` olayları oracle'lara verilir.

### Düzeltildi (A6)
- Activity kapsamı her zaman 0'dı: `declared_screens` tam adla, ziyaret edilen pencereler kısa adla
  (`.MainActivity`) karşılaştırılıyordu.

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
- A7–A9: olay türleri `storage_scan`, `evidence`; aksiyon türü `system`; yetenekler `memory_pressure`,
  `process_kill`; `report.stress`; yapılandırmada `privacy`, `stress`, `evidence` alanları (ADR 0010,
  0021, 0022). Hepsi isteğe bağlı alanlar: eski olay dosyalarından rapor üretilebilir. A9:
  `platform.android.telemetry.gc_before_meminfo`, `gc_settle_ms` (ADR 0023).
- A6: `config.schema.json` yeniden üretildi (`setup_flows`, yeni `explore` alanları; ADR 0020).
  `report.json` ve olay şemaları değişmedi (yeni alanlar `data` içinde).
- SCHEMA_VERSION: 1.0 · FINGERPRINT_VERSION: **2** (ADR 0019: APK'ya gömülü native frame'ler
  `base.apk!libx.so (offset …)` ve D8/R8 `$r8$lambda$<karma>` köprü frame'leri) · olay biçimi v1 ·
  yapılandırma şeması 1
- Statik kurallarda alt kimlikler: `STATIC-AND-004-SENSITIVE`, `STATIC-AND-NSC-004-EXPIRED` (ADR 0006).

### Tespit matrisi
- Android, v0.1 kümesi (T01, T02, T03, T04, T05, T07, T08, T16), aggressive mod 5 dk: seed 41 %88, seed 42
  %88, seed 43 %75 (kriter ≥ %85, 3 seed'in 2'si: sağlandı); 30 dk'lık koşu (seed 31) %88. Her koşuda kaçırılan
  T04 (native çökme yalnızca `boom` girdisiyle; hedefli cihaz testi buluyor); seed 43'te ayrıca T05 (sızıntılı
  ekrana tek ziyaret). Yanlış pozitif: yok (`secure_prefs` negatif kontrolü temiz). Sonraki fazlara kalanlar: T06, T09–T15, T17, T18 (ağ,
  bileşen, statik, yetkilendirme).
- A5: 5/18 hedefli tetiklemede (T01–T05, A5 cihaz testleri; API 34 ve API 30).
