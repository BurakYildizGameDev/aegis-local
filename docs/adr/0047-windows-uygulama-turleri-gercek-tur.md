# ADR 0047 — Windows uygulama türleri, kör mod ve gerçek uygulama turu

- **Durum:** Kabul edildi (2026-12-22)
- **Tarih:** 2026-12-20
- **Faz:** W9 (Doküman 5, W-Faz 9; §1.5, Ek B; K-4)

## Bağlam

Destek matrisindeki (Doküman 5 §1.5) "ekran okuma" seviyeleri, WinForms ve Hesap Makinesi dışında ölçülmemiş
varsayımlardır. Android v1.0'da doğrulamanın çoğu kendi test uygulamamıza karşı yapıldı; gerçek uygulama turu (A17)
ancak sürümden sonra geldi. W9 bunu Windows'ta v1.1.0'dan önce yapar.

Kodda gördüğümüz durum:

- Ağaçsız ekranlar için Android'den gelen `coordinate_grid` ve görüntü hash'i var; rapor "UI ağacı okunamadı"
  notunu yazıyor. Ama Windows'ta iki boşluk var: (1) pencere çerçevesi (başlık çubuğu, küçült/büyüt/kapat
  düğmeleri, sistem menüsü) etkileşimli öğe sayıldığı için boş bir oyun ya da tuval penceresi bile "ağaç var"
  görünür ve kör moda hiç geçilmez; (2) ızgara bütün ekrana kurulur (Android'de üst %8 durum çubuğu), Windows'ta
  ise hedef pencere ekranın bir parçasıdır: ızgara hücreleri masaüstüne, görev çubuğuna ya da başka uygulamalara
  denk gelir.
- Chromium 138+ UIA'yı kendisi sunar, ama web içeriği ağacı bazen yalnızca bir erişilebilirlik istemcisi
  algılanınca kurulur.
- Java: JavaFX UIA'yı kendisi sunar. Swing/AWT'nin erişilebilirliği **Java Access Bridge** üzerindendir; bu ayrı bir
  API'dir (`WindowsAccessBridge-64.dll`), UIA'ya köprülenmez. Matristeki "JAB açık olmalı" notu bir UIA istemcisi
  için yanlıştır: JAB açık olsa da UIA tek bir boş pencere görür.
- W8'den kalanlar: sürükle-bırak girdisi; .NET fuzz sözlüğü (W7'de `#US` dizgeleri okunuyor ama A16'daki gibi
  karşılaştırılan sabitler seçilmiyor).

## Karar

### 1. Gerçek uygulama listesi (K-4)

Ek B'deki adaylardan, her uygulama türünden biri; açık kaynak, GitHub sürümlerinden, **sürüm ve SHA-256 sabit**
(`scripts/ci/gercek_win/uygulamalar.yaml`; özet GitHub'ın sürüm dosyası özetidir). Yalnız taşınabilir paketler: araç
ana sisteme MSI/MSIX kurmaz (Doküman 5 §1.6).

| Tür | Uygulama | Sürüm | Paket |
|---|---|---|---|
| Win32 | Notepad++ | 8.9.9.1 | taşınabilir zip |
| WinForms | ShareX | 22.5.0 | taşınabilir zip |
| WPF | ScreenToGif | 2.43.2 | taşınabilir zip (kendi çalışma zamanıyla) |
| WinUI/UWP | Hesap Makinesi | sistem | kurulu, AUMID (`windows-11-arm`) |
| Electron | Joplin | 3.7.24 | taşınabilir exe, 7z ile açılır |
| Qt | KeePassXC | 2.8.0 | taşınabilir zip |
| JavaFX | JabRef | 6.0 | taşınabilir zip (kendi Java'sıyla) |
| Swing | muCommander | 1.6.2-1 | taşınabilir zip |
| Flutter | AppFlowy | 0.15.3 | zip |
| Avalonia | UVtools | 7.2.3 | zip (ilk turdaki PixiEditor 2.1.2.5 GPU'suz koşucuda başlatmada çöktü) |

Ek B'deki Files (WinUI 3) yalnız MSIX olarak dağıtılıyor; W11'de tek kullanımlık koşucuya kurularak
tura girdi (ADR 0049). jEdit'in
yerine GitHub'da taşınabilir paketi olan muCommander (Swing) seçildi.

### 2. Turun düzeni

- `win-gercek.yml`, yalnız elle başlatılır (`workflow_dispatch`, Android'deki `only: gercek` gibi); uygulama başına
  bir iş, 600 sn, tohum 1, `--fail-on none`.
- **Ağ kapalı:** Windows'ta ağ yakalama W13'tedir; başkalarının sunucularına fuzz yükü gitmesin diye koşucuda
  Windows Güvenlik Duvarı açılır ve uygulama klasöründeki her `.exe` için giden bağlantı engellenir. Bu yüzden
  Android'deki "çevrimiçi" biçim Windows'ta yoktur.
- **Başka uygulamaya dokunmama:** İlk turda (koşu `50672848995`, 2026-12-20) ShareX, ScreenToGif ve AppFlowy'de
  keşif bir bağlantıya tıkladı; uygulama Edge'i alt süreç olarak açtı ve sürücü alt süreçleri dosya yerine
  bakmadan hedef saydığı için Edge'i hedef uygulama sandı. Fuzz metni Microsoft'un gizlilik sayfasına, bir
  Microsoft oturum açma sayfasına, Discord ve Facebook sayfalarına yazıldı, bazılarında gönder düğmesine basıldı
  (giriş değerleri canary ve `example.com` adresleriydi; kişisel veri yoktu). Tur iptal edildi. Düzeltme:
  `process.target_pids` uygulama klasörü/paketi dışındaki alt süreci yalnız başlatıcı devrinde (kök çıkmışsa)
  hedef sayar; tarayıcılar, posta istemcileri ve Explorer klasör dışındaysa hiçbir zaman hedef değildir
  (`FOREIGN_IMAGES`). Ek olarak tur iş akışı koşucudaki tarayıcıların ağını kapatır ve özet, hedef sayılan bir
  tarayıcı/kabuk ekranı görürse turu başarısız sayar.
- Tur ayarı (`scripts/ci/gercek_win/tur.yaml`): yükleme, güncelleme, bağış, oturum açma, eşitleme, geri bildirim
  düğmeleri `avoid`; fuzz açık; uygulama verisi koşucuda kalır.
- Özet (`scripts/ci/gercek_win/ozet.py`): koşu raporla bitti mi, çıkış kodu, aksiyon hızı, ulaşılan pencereler,
  ağaç kalitesi (§4), kör ekran sayısı, kural kimliği ve sayısına göre bulgular. Başlıklar ve kanıtlar üçüncü
  taraf uygulamalar hakkındadır; yalnız koşu çıktısında kalır.

### 3. Kör mod (Windows)

- **Anlamlı ağaç:** Hedef pencerede çerçeve dışında (başlık çubuğu, `TitleBar` alt ağacı, küçült/büyüt/kapat,
  sistem menüsü, pencere kaydırma çubukları) en az bir etkileşimli öğe yoksa `tree_available=False`. Ekran kimliği
  o zaman görüntü hash'idir (mevcut yol).
- **`ScreenState.viewport`:** Hedef pencerenin ekran koordinatlarındaki dikdörtgeni. `coordinate_grid` ızgarayı
  bunun içine kurar (üst pay yok; Android'de `viewport=None` → bugünkü davranış). Sürücü, hedef pencerenin dışına
  düşen koordinatlı dokunuşu reddeder (`OUTSIDE_TARGET`): kör modda bile başka uygulamaya tıklanmaz.
- Rapor notu bugünkü "UI ağacı okunamadı" notudur. Swing için ayrıca "Java Swing arayüzü UIA ile okunamıyor (Java
  Access Bridge istemcisi yok)" sınırlaması yazılır (§5).

### 4. Ağaç kalitesi ölçümü

`screen_observed` olayına hedef ekranlarda `actionable_count` (tıklanabilir, düzenlenebilir, işaretlenebilir) ve
`named_actionable_count` (metni, açıklaması ya da ipucu olan) eklenir. Rapor ve tur özeti bunlardan şunları çıkarır:
hedef ekran sayısı, kör ekran sayısı, ekran başına etkileşimli öğe medyanı ve adlı öğe oranı. Destek matrisi bu
ölçümlerle güncellenir.

### 5. Çatı tanıma ve Chromium erişilebilirliği

- **Statik tanıma** (`DynamicHints.ui_frameworks`, makineden bağımsız): `resources/app.asar` ya da `electron.exe`
  sürüm bilgisi → `electron`; `libcef.dll` → `cef`; `WebView2Loader.dll` / `Microsoft.Web.WebView2.*.dll` →
  `webview2`; .NET derlemesinin başvuruları `PresentationFramework` → `wpf`, `System.Windows.Forms` → `winforms`,
  `Avalonia*` → `avalonia`, `Microsoft.WinUI` → `winui`; `Qt5Core.dll`/`Qt6Core.dll` → `qt`; `flutter_windows.dll`
  → `flutter`; `jvm.dll` ile `javafx*.jar`/`jfxrt`/`glass.dll` → `javafx`, yalnız `jvm.dll`/`awt.dll` → `swing`.
  Rapor "uygulama türü" satırında gösterir.
- **`platform.windows.chromium_accessibility`** (`auto` varsayılan): `always` → her başlatmaya
  `--force-renderer-accessibility` argümanı ve `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--force-renderer-accessibility`
  ortam değişkeni eklenir. `auto` → çatı `electron`/`cef`/`webview2` ise ya da ilk hedef ekranda
  `Chrome_RenderWidgetHostHWND` bulunup etkileşimli öğe sayısı 3'ün altındaysa uygulama **bir kez** bu argümanla
  yeniden başlatılır ve teknik olay `chromium_accessibility` yazılır; sonraki başlatmalar da argümanla yapılır.
  `never` → dokunulmaz.
- **Swing:** Java Access Bridge istemcisi bu fazın kapsamında değildir (ayrı bir okuma katmanı; W12'de isteğe
  bağlı). Swing kör modla koşar; matris seviyesi ölçüme göre yazılır.

### 6. .NET fuzz sözlüğü

W7'den gelen `#US` dizgeleri ham olarak sözlüğe girmez (gürültü, A16/ADR 0034). IL yöntem gövdelerinde bir
`ldstr` sabitinin birkaç komut içinde `String.Equals`, `op_Equality`, `StartsWith`, `EndsWith`, `Contains`,
`String.Compare` ya da `switch` dizge karşılaştırmasına girdiği yerler aranır; bu sabitler `input_constants`'a girer
(kaynak `dotnet_il`, sır kalıbına uyanlar çıkarılır, üst sınır Android'deki gibi). Yalnız uygulamanın kendi
derlemeleri taranır (W7'deki çalışma zamanı ayrımı).

### 7. Sürükle-bırak

Başka bir sürece OLE sürükle-bırak, ya Explorer penceresinden gerçek fare sürüklemesi (kırılgan, başka uygulamayı
sürmek) ya da hedefte bellek ayırarak `WM_DROPFILES` göndermek (süreçler arası bellek yazımı) ister. İkisi de bu
fazın riskine değmez; W12'de isteğe bağlı. Bozuk dosya girdisi W8'de dosya ilişkilendirmesiyle zaten deneniyor.

### 8. Kabul ölçütlerinin ölçümü

- "Koşu raporla bitiyor": her uygulamada `report.json` var, motor hatası yok.
- "İyi türlerde ekranların ≥ %60'ı": kapsam = ulaşılan farklı hedef pencere adı / `pencereler` referans listesi.
  Referans listesi ilk turdan sonra, ekran görüntüleri ve uygulamanın menüleri incelenerek yazılır; ölçülen oran
  listeden sonraki turdur. Tutmayan türün seviyesi matriste düşürülür.
- Yanlış pozitif triyajı: her bulgu koşu çıktısından elle incelenir; yol haritasına yalnız kural başına
  doğru/yanlış/belirsiz sayıları yazılır. Bilinen yanlış pozitifler düzeltilir ya da sınırlama olarak belgelenir.

## Sonuçlar

- Kör mod Windows'ta gerçekten çalışır hâle gelir ve başka uygulamaya tıklamaz.
- Matristeki seviyeler ölçüme dayanır; Swing için yanlış varsayım düzeltilir.
- Tur elle başlatılır; düzenli CI'a girmez (süre ve üçüncü taraf indirmeleri).
- Riskler: koşucu imajı değişince (Store paketleri, Java) sonuçlar oynayabilir; liste SHA ile sabit, makine imajı
  değildir.

### 9. İlk turdan sonraki düzeltmeler

İlk tur (koşu `50672848995`) güvenlik olayı yüzünden iptal edildi; çıktıları ikinci turdan önce şu düzeltmeleri
doğurdu:

- **Statik aşama takılması:** Electron betiklerindeki satır yorumu ayıklayıcısının düzenli ifadesi kapanmayan bir
  tırnakta üstel geri izliyordu (Joplin'de statik aşama 10 dakikada bitmedi); doğrusal biçime çevrildi. Windows
  statik analizi `static.timeout_s` sınırına da uyar.
- **Fare eylemi koruması:** Her fare eyleminden önce noktadaki en üst pencere (`WindowFromPoint`) ya da onun kökü
  hedef sürece ait değilse eylem gönderilmez (`OUTSIDE_TARGET`). Turda küçültülmüş pencerenin -32000 koordinatlı
  öğesine tıklandı ve tıklama masaüstü köşesine düştü.
- **Edit karakter sınırı:** UIA ValuePattern `WM_SETTEXT` ile yazar ve `EM_LIMITTEXT` sınırını aşar; değer yolu
  metni sınıra kırpar (`truncated_to_limit`); sınır, değerin yazılacağı UIA öğesinin kendi penceresinden okunur.
  Turdaki bir native çökme yalnız sınırdan uzun programatik metinle oluşuyordu (kullanıcının ulaşamayacağı girdi;
  ayrıntısı herkese açık belgeye yazılmaz, §2).
- **Koşucu:** bildirimler kapatılır (bir bildirim ön planı tutunca hedefe dönülemedi); AUMID'li uygulama koşudan
  önce bir kez açılıp kapatılır (Hesap Makinesi windows-11-arm'da açılmadı). PixiEditor GPU'suz sunucuda
  başlatmada çöktüğü için Avalonia türünde yerine UVtools girdi.
- **Gürültü:** Java (`runtime/`, `jre/`), Qt (eklenti klasörleri, `Qt*.dll`), Flutter ve Chromium ikilileri
  çalışma zamanı sayılır ve incelenmez; ana exe dışındaki ikililerin sertleştirme, imza ve tehlikeli içe aktarma
  bulguları kural başına tek bulguda toplanır; CLI bayrakları ve URI şemaları dizge artıklarından arındırılır;
  jlink imajındaki (`lib/modules`) JavaFX tanınır (JabRef `swing` sanılıyordu); sayaçlı çatı pencere kimlikleri
  (`JavaFX1491`) pencere adı yerine kullanılmaz.
- **İkinci turdan:** başlıktan gelen pencere adında sayılar `#` olur (başlıkta canlı değer gösteren uygulamada
  her ekran yeni pencere sayılıyordu); hedef pencereden taşan öğeye (uzun metinle genişleyen alan) görünür
  kısmının merkezinden tıklanır; `OUTSIDE_TARGET` ayrıntısı noktadaki pencerenin sürecini yazar; AUMID
  ısındırmasından sonra açık örnekler aracın kendi ölçütüyle kapatılır (`acik_ornek.py`).
- İlk tur geçerli bir ölçüm sayılmaz; §8'deki `pencereler` referans listeleri ikinci turdan sonra yazılır, kapsam
  üçüncü turda ölçülür.

### 10. Üçüncü–yedinci turlar: düzeltmeler, ölçüm ve bilinen sınırlar

Düzeltmeler (her biri bir turun çıktısından):

- **Pencere öne alma:** `ShowWindowAsync` ve `SWP_ASYNCWINDOWPOS` kullanılır. Yanıt vermeyen pencereye
  (`IsHungAppWindow`) dokunulmaz. Öne alma 5 saniyelik süreyle ayrı bir iş parçacığında yapılır; dönmezse
  `DriverTimeout` yükselir ve önceki çağrı bitmeden yenisi yapılmaz. Modal diyaloğu açık bir uygulamada eşzamanlı
  çağrı aracı kilitlemişti.
- **Klasör seçici:** `SHBrowseForFolder` ve IFileDialog klasör seçicisi dosya diyaloğu sayılır. Keşif sistemin klasör
  ağacında kalıyordu.
- **Çıkış kodları:**
  - .NET barındırıcı hataları (`0x80008080`–`0x800080AF`) uygulamanın reddi (`rejected`) sayılır, ölüm sayılmaz.
    Argüman fuzz'ı barındırıcının kendi bayraklarına denk geliyordu.
  - `0xC000041D`, `0xC0000417`, `0xC0000420` ve `0xC0000602` native çökmedir.
  - Kapat ya da çıkış düğmesinden ya da pencereyi kapatan BACK'ten sonraki 5 saniye içinde 0–0xFFFF koduyla
    çıkış uygulamanın kendi kararıdır (`app_closed_by_user`, `app_closed_by_back`).
- **Gürültü:**
  - .NET barındırıcı bayrakları (`--depsfile`, `--runtimeconfig` vb.) uygulama bayrağı sayılmaz.
  - `createdump.exe` çalışma zamanıdır.
  - `PERF-HANDLE-001` yeni ekranların keşfedildiği aralıklardaki artışı düşer.
  - `STATIC-SECRET-GENERIC` betik kodunda yalnız dizge sabitinde aranır.
  - Aracın denediği argümanı adıyla anan hata mesajı `UX-ERRDLG-001` sayılmaz.
  - Ağaçsız ekranda `UX-STUCK-001` kararı verilmez.
  - İmzalı MSIX paketindeki (`AppxSignature.p7x`) ikili `STATIC-WIN-006` sayılmaz.
- **Adsız denetim:** Bir WinForms uygulamasında adı olmayan dil kutusu keşifte değişti ve arayüz dili değişince
  keşif kendi menülerini tanıyamadı (kapsam %71'den %7'ye düştü). Adı olmayan ComboBox, Edit, Spinner ve Slider'a
  solundaki ya da hemen üstündeki etiket ipucu olarak verilir (`label_inferred`). Aksiyon politikası ipucunu da
  okur. Tur ayarı dil denetimlerinden kaçınır.
- **Süreç kimliği:** Bir uygulamanın takılmasını incelerken (aşağıda) `target_pids`'te gerçek bir hata bulundu.
  Uygulama BACK ile ana penceresini kapattığı için koşu boyunca yaklaşık 100 kez kapanıp yeniden açılıyor.
  `target_pids` iki durumda yabancı süreci hedef sayıyordu:
  - Kökün pid'i başka bir sürece verildiyse o süreç kök sayılıyordu.
  - Kök çıkınca devir kipi açılıyordu. Ebeveyni çoktan çıkmış uzun ömürlü bir sürecin bayat ppid'i ölü kökün
    pid'ine denk gelirse o süreç, alt süreçleriyle birlikte, devir sayılıyordu. Birim testi bunu koşucu
    ajanının süreç adlarıyla gösteriyor.

  Hedef sayılan süreç `kill()`, süreç ölümü stresi ve bellek baskısı iş nesnesi tarafından, yönetici koşucuda,
  kullanılabiliyordu. Süreç kimliği artık pid ile oluşturulma zamanıdır. Pid'i başka oluşturulma zamanıyla
  taşıyan süreç kök değildir. Alt süreç ebeveyninden sonra oluşmuş olmalıdır. Eski kuralın hedef sayacağı ama
  artık sayılmayan süreç, imaj adıyla `pid_identity_excluded` teknik olayına yazılır.
- **İş akışı:** Koşu adımının kendi süre sınırı vardır. Aracın stdin, stdout ve stderr'i dosyadır. 17 dakikada
  bitmeyen koşuda Python süreçlerinin yığını `py-spy` ile dökülür ve kalan süreçler listelenir. Koşucu ajanı
  düştüğünde bunların hiçbiri çalışmaz. `gercek-tur:<uygulama>*<n>` bir uygulamayı n paralel işte koşturur.

Ölçüm ve triyaj Doküman 5'teki W-Faz 9 sonucundadır. "İyi" türlerden Win32 ve WinForms kapsam ölçütünü tutturamadı
ve matriste düşürüldü (§8). WPF ve WinUI ölçütü tuttu. Yanlış pozitif oranı son turda %2'dir (45 bulgudan 1'i,
düzeltildi); 6 bulgu belirsiz kaldı.

Bilinen sınırlar:

- Girdiyi engelleyen bindirme (ör. rehberli tur katmanı) UIA ağacında engelleyici görünmezse keşif etkisiz
  aksiyonlar yapar ve `UX-STUCK-001` yanlış pozitif verebilir.
- Uygulamanın kalıcı bir ayarını değiştiren denetimler (arayüz dili gibi) sonraki keşfi bozabilir. Tur ayarı
  bunlardan kaçınır; kullanıcı kendi koşusunda `explore.avoid` ile ekler.
- Swing penceresi JVM açılırken birkaç saniye yanıt vermez. Yeniden başlatmalarda öne alma 3 saniyede
  başaramayabilir (`activate_failed` teknik olayı); koşu sürer.
- Kapsam aynı tohumla bile turdan tura oynar (zamanlama ve uygulamanın kendi durumu). Ölçüt bu yüzden tek tur
  yerine beş turla değerlendirildi.
- **Nedeni bulunamayan takılma:** AppFlowy'nin işi 21 Aralık'ta 20:22–22:42 UTC arasında başlayan dört koşunun
  üçünde bitmedi. Adım ne 17 dakikalık kendi sınırıyla ne adım sınırıyla bitti; iptal isteğine yanıt gelmedi ve
  günlük yüklenmedi, yani koşucu ajanı yanıt veremez hâle gelmişti. Aynı turlardaki diğer dokuz uygulamada bu
  görülmedi. Bu pencerenin öncesinde ve sonrasında başlayan 18 AppFlowy koşusunun hepsi raporla bitti. Bunlardan
  14'ü süreç kimliği düzeltmesinden sonraydı. Son beşinde eski ve yeni kuralın farkı (`pid_identity_excluded`)
  doğrudan ölçüldü, önceki altısında yalnız kökle ilgili durumlar ölçülüyordu; hiçbirinde dışlanan süreç
  çıkmadı. Yani takılmanın nedeni süreç kimliği hatası olarak gösterilemedi; neden bilinmiyor. Koşucu ajanı düşerse iş akışı
  kanıt toplayamaz ve iş yalnız 45 dakikalık sınırda iptal olur.
