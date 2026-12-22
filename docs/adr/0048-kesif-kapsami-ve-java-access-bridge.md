# ADR 0048 — Keşif kapsamı, statik analiz hızı, belirsiz kuralların inceltilmesi ve Java Access Bridge (W9b)

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-22
- **Faz:** W9b (Doküman 5, W-Faz 9b; W9'un iyileştirme fazı, W10'dan önce)

## Bağlam

W9 gerçek uygulama turu (ADR 0047) kabul edildi ama sonuçları zayıftı:

- Win32 ve WinForms "İyi" türleri kapsam ölçütünü (referans pencerelerin ≥ %60'ı) tutturamadı ve matriste
  "Kısmen"e düşürüldü (Notepad++ %55, ShareX %50).
- Son turdaki 45 bulgunun 6'sı belirsiz kaldı. Bunlardan ANR (2) ve CPU (2) GPU'suz koşucuda tetiklenmişti;
  bellek trendi (1) JVM yığınıydı.
- Swing (muCommander) tamamen kördü: ekranlar yalnız görüntü hash'iyle ayırt ediliyordu.
- Bazı AppFlowy koşuları takılıyor ve koşucu ajanı yanıt veremez hâle geliyordu; neden bilinmiyordu.

Tur kayıtlarından ölçülen nedenler:

1. **Bütçe tek diyalogda tükeniyordu.** Notepad++'ta keşif aksiyonlarının yarısından fazlası Bul/Değiştir
   diyaloğunun sekmelerine gidiyordu. ShareX'te ayarlar diyaloğu 170 aksiyon tuttu: açılır menüler ve sekmeler
   diyaloğu her aksiyonda yeni ekran kimliğine böldüğü için ekran başına sınır (`max_actions_per_screen`) hiç
   dolmuyordu. Menülerden açılan pencerelere (Tercihler, Kısayol eşleyici, Hakkında…) ulaşılmıyordu.
2. **Satır içi fuzz aynı diyaloğu tekrar tekrar fuzz'lıyordu.** Fuzz'ın yazdığı metin diyaloğu yeni ekran
   kimliklerine bölüyordu; kararlı kimliği olmayan alanlarda her parça ayrı form sayılıyordu. Notepad++'ta keşif
   aksiyonlarının %31'i (475'ten 149'u) satır içi fuzz'dı.
3. **Statik analiz bütçeyi yiyordu.** 600 sn'lik koşunun ShareX'te 188 sn'si statik fazdı.
4. **BACK uygulamayı kapatıyordu.** Tek pencereli uygulamada BACK pencereyi kapatıyor, uygulama yeniden
   başlıyordu: AppFlowy'de koşu başına 100–143 kez.
5. **Belirsiz kurallar yanlış ölçüyü okuyordu.**
   - CPU kuralı Windows'ta süreç toplamını kullanıyordu; JVM'in GC/JIT iş parçacıkları da bu toplamdaydı.
   - ANR olayı süreyi, takılmanın düzelip düzelmediğini ve onu neyin tetiklediğini taşımıyordu.

## Karar

### 1. Önce gezinme (`explore.navigation_first`, varsayılan açık)

`unvisited_first` adayları üç katmana ayırır:

- **0:** etiketi üç nokta ile biten öğeye dokunma. Masaüstü kuralı olarak bu öğe diyalog açar.
- **1:** diğer dokunmalar, kaydırma ve döndürme.
- **2:** metin girme ve işaretlenebilir öğeye dokunma.

Sıra şöyledir:

1. Bu ekrandaki denenmemiş gezinme adayları, en düşük katman önce.
2. Gezinme adayı kalmış, ulaşılabilen ekranlar.
3. Bu ekrandaki form adayları.
4. Form adayı kalmış ekranlar.

Formları fuzz fazı ayrıca dener. `false` eski sırayı aynı rastgele sayı tüketimiyle korur.

### 2. Pencere payı ve ana pencere (`explore.max_actions_per_window`, varsayılan 40)

- **Pencere başına sınır:** aynı adlı pencerede art arda 40 karardan sonra, başka bir pencerede denenmemiş aday
  varsa oraya en kısa bilinen yoldan gidilir. Yol bilinmiyorsa BACK (diyaloğu kapatır) denenir.
- **Ana pencereden uzaklık sınırı:** ana pencere, en az iki farklı pencereden dönülen ilk hedef penceredir. Onun
  dışında art arda 80 karardan sonra ana pencereye dönülür. Bu sınır, birbirini açan ve başlığı değişen
  diyaloglar için gerekli: ShareX'in kısayol ayarları her görev için "Task settings for …" adlı ayrı bir alt
  diyalog açıyor ve pencere başına sayaç hiç dolmuyordu.
- **Ana pencere neden ziyaret sayısıyla seçilmiyor:** ilk sürüm öyleydi. ShareX'te bir alt diyalog ile klasör
  seçici arasında kalan keşif, alt diyaloğu en çok ziyaret edilen pencere yaptı; sınır kendini kapattı ve 80
  aksiyon harcandı (kapsam %36).
- **Verimsiz gezinme:** ana pencere dışında art arda 12 karar yeni bir aday denemediyse ve ana pencerede
  denenmemiş aday varsa oraya varana kadar BACK yapılır. Pencereyi kapatmayan BACK hemen yinelenmez.
- **Tek pencereli uygulama:** hiçbir şey değişmez.

### 3. Uygulamayı kapatan BACK

Bir ekranda BACK daha önce hedef dışı bir ekrana geçirdiyse (uygulama kapandı), `unvisited_first` ve
`coordinate_grid` başka aday varken onu seçmez. Takılma kurtarması ve stres BACK'leri değişmedi.

### 4. Satır içi fuzz pencere başına

`inline_cases_per_screen` aynı adlı pencerede toplam satır içi vaka sayısını da sınırlar.

### 5. Statik analiz hızı

Çıktı eski kodla bayt bayt aynıdır (ShareX ve ScreenToGif üzerinde karşılaştırıldı).

- Her .NET derlemesi bir kez ayrıştırılır (`dotnet.load`). Önceden `analyze_dotnet`, `assembly_refs` ve
  `il.extract` aynı derlemeyi ayrı ayrı ayrıştırıyordu.
- pefile `close()` çağrılmaz. Bellekten açılan nesnede yalnızca `gc.collect()` çalıştırıyordu, ikili başına
  ~40 ms.
- Çalışma zamanı ikililerinden dizge çıkarılmaz; adı çalışma zamanı desenine uyan ikili hiç ayrıştırılmaz.

Yerel ölçüm:

| Uygulama | Önce | Sonra |
|---|---|---|
| ShareX | 111 sn | 29 sn |
| ScreenToGif | 66 sn | 23 sn |

Koşucuda ShareX'in statik fazı 188 sn'den 56 sn'ye indi.

### 6. UI iş parçacığı CPU'su (PERF-CPU-001)

Windows telemetrisi, hedef pencerenin sahibi olan iş parçacığının CPU'sunu da verir
(`metrics.main_thread_cpu_percent`, tek çekirdeğe göre). İş parçacığı `GetWindowThreadProcessId` ile, süre
psutil `threads()` ile alınır. Oracle bu ölçüyü zaten tercih ediyordu (Android). Sınır: Swing'de pencereleri AWT
iş parçacığı sahiplenir; EDT'deki meşgul döngü bu ölçüye girmez.

### 7. ANR: süre, düzelme, tetikleyici (STAB-ANR-001)

- **Bildirim zamanı:** eşiği geçen takılma hemen bildirilmez. Şu durumlardan birinde ölçülen süreyle bildirilir:
  - düzelince: `recovered=true`;
  - 20 sn dolunca: `recovered=false`;
  - süreç takılıyken ölünce ya da yeniden başlatılınca: `recovered=null`.

  Olayın zamanı eşiğin dolduğu andır. `IsHungAppWindow` doğruysa pencere en az 5 sn mesaj işlememiştir;
  başlangıç buna göre geri alınır.
- **Tetikleyici:** olay, takılmanın başından önceki son aksiyonu taşır (`after_action`, `after_stress`,
  `after_command`, `since_action_s`).
- **Güven düzeyi:** tema, DPI, boyut değişikliği ya da arka plandan dönüşten en çok 10 sn sonra başlayıp
  kendiliğinden düzelen takılma `POSSIBLE` güvenle, başlığında bağlamıyla raporlanır. Bulgu silinmez: bu fazın
  ilk turunda KeePassXC iki tema değişikliğinden sonra ANR verdi, sonraki turda aynı tetikleyiciden sonra
  `Qt6Widgets.dll` içinde çöktü (0xC000041D).
- **Bilinen sınırlar:**
  - Ekran görüntüsü kanıtı takılma anında değil, olay bildirilirken alınır.
  - Koşunun son 20 sn'sinde başlayıp düzelmeyen takılma raporlanmayabilir.

### 8. Java Access Bridge (Swing/AWT)

- **Ne zaman açılır:** `platform.windows.java_access_bridge: auto` (varsayılan) iken pencere sınıfı `SunAwt*` ve
  UIA ağacı etkileşimsizse. Java dizini, sürecin yüklediği `jvm.dll`'den bulunur; `java.exe` görüntü yolu ancak
  DLL görülemezse kullanılır, çünkü PATH'teki `java.exe` yalnızca bir yönlendirici olabilir.
- **Güvenlik koşulu:** o çalışma zamanının `release` dosyasında `jdk.accessibility` modülü ve `bin` altında
  `WindowsAccessBridge-64.dll` ile `javaaccessbridge.dll` varsa uygulama bir kez, yalnız kendi ortamında
  `JAVA_TOOL_OPTIONS=-Djavax.accessibility.assistive_technologies=com.sun.java.accessibility.AccessBridge`
  ile yeniden başlatılır. Modül yoksa köprü açılmaz, çünkü AWT başlarken `AWTError` ile uygulama çökebilir.
- **Kullanıcı ayarı değişmez:** `~/.accessibility.properties` ve `jabswitch` kullanılmaz.
- **İstemci:** DLL koşu klasörüne kopyalanıp oradan yüklenir. Uygulamanın kopyasındaki dosya yüklenseydi
  kilitlenir, REINSTALL ve kapanış kopyayı silemezdi. Çağrılar tek bir özel iş parçacığında, mesaj döngüsüyle
  yapılır; kapanışta DLL bırakılır.
- **Okuma sınırları:** görünmeyen düğümün altına inilmez, düğüm başına en çok 500 çocuk okunur, süre sınırı
  UIA'nınkiyle aynıdır. Alınan her Java nesnesi serbest bırakılır; aksi hâlde hedef JVM'de bellek sızıntısı
  oluşur ve bellek kuralları yanlış bulgu üretirdi.
- **Girdi:** değişmedi. Girdi koordinat tabanlıdır; metin, UIA değer yolu yoksa klavyeyle girilir.
- **Bilinen sınırlar:**
  - Java 8 ve 32 bit JVM desteklenmez; bu uygulamalar kör modda kalır.
  - `JAVA_TOOL_OPTIONS` hedefin başlattığı alt süreçlere de geçer. Alt süreç `jdk.accessibility` modülü
    olmayan başka bir Java ile pencere açarsa çökebilir. Böyle bir durumda ayar `never` yapılmalıdır.

### 9. Süreç kimliği: W9'daki koşucu takılmasının açıklaması

Bu fazın ilk turunda AppFlowy yeniden başlarken aldığı pid, oturum süreçlerinin bayat ebeveyn pid'iyle çakıştı:
csrss, winlogon, dwm, fontdrvhost. W9'da eklenen kimlik denetimi (ADR 0047 §10, oluşturulma zamanı) bunları
hedef dışı bıraktı ve `pid_identity_excluded` olarak yazdı. Bu, o kanıt kaydının ilk kez tetiklendiği koşudur.

Denetimden önceki kod bu süreçleri hedefin çocuğu sayıyordu. Yeniden başlatma ve kapanışta hedef ağacını
sonlandırırken kritik bir sistem sürecini (csrss) de sonlandırmış olabilirdi; bu da makineyi durdurur. W9'da
gözlenen belirtiler bununla uyuşuyor:

- koşucu ajanı birden yanıt vermez oluyordu;
- günlük kalmıyordu;
- iptal isteği yanıtsız kalıyordu;
- takılmalar belirli bir zaman aralığında yoğunlaşıyordu (pid yeniden kullanımı makinenin yaşına bağlı).

Doğrudan kanıt yok: o koşulardan günlük kalmadı. Ama nedenin en güçlü adayı budur ve düzeltme yerindedir.

### 10. Tutamaç artışı ve iş parçacığı patlaması (PERF-HANDLE-001)

Swing metin alanları doldurulabilir olunca muCommander yazılan metinde birden yüzlerce iş parçacığı açtı (60 →
314) ve tutamaç sayısı 963'ten 6000'e çıkıp orada kaldı: JVM biten iş parçacıklarının tutamaçlarını saklar. Sayı
yüzlerce ekran okuması boyunca sabit kaldı, yani artış köprüden gelmiyor. Kural bunu sızıntı saydı.

- İş parçacığı sayısı sürecin en düşüğünün 100 üstündeyken artan çekirdek tutamacı seriden düşülür.
- Patlama sürerken karar verilmez. Süreç sonunda en az üç örnektir sürüyorsa ham seriye bakılır; bitmeyen iş
  parçacığı sızıntısı böylece raporlanır.
- Artışın tekrarlanması aranır: en büyük tek aralık artışı düşülür, kalan eşiği geçmelidir. Bir kez büyüyüp sabit
  kalan havuz artık bulgu değildir; bir kerelik büyük bir sızıntı da raporlanmaz (bilinçli sınır).
- Seri süreç ailesinin toplamıdır. Taban, son ölçümlerden az süreçli örneklerden alınmaz: Joplin'de 6 → 13 süreç
  tutamaç sayısını 2818'den 5311'e çıkardı.
- Kayıtlı 182 tur koşusunda eski kural 13 bulgu veriyordu, yenisi 0.
- Süreç sayısı kuralı GDI ve USER serilerine de uygulanır: Joplin'de 7 → 14 süreç USER nesnesini 83'ten 186'ya
  çıkardı. Bu serilerin eşikleri ve öteki kuralları değişmedi.

### 11. Başlatıcı devri: uygulamanın açtığı başka program hedef değildir

Joplin bir resmi Paint'te açtı, sonra kapandı. Devir kuralı (ADR 0047 §2: kök çıktıysa klasör dışı alt süreç
hedeftir) Paint'i devralan süreç saydı ve araç Paint'te 456 aksiyon yaptı. Önceki bir turda da olmuştu; tur özeti
yalnız tarayıcı ve kabuk adlarına baktığı için görülmedi. Notepad++'ta aynı açık `splwow64.exe`'yi hedef yaptı.

- Uygulamanın kendi klasöründen bir süreç yaşıyorsa devir yoktur.
- Bu başlatmada uygulamanın kendi penceresi görüldüyse devir yoktur: pencere açan uygulama başlatıcı değildir.
- Devralan sürecin alt süreçleri yalnız onun klasöründense hedeftir.
- Tur özeti artık listedeki `exe` ve `surecler` dışındaki her hedef süreci hata sayar.
- **Bilinen sınır:** önce açılış ekranı gösterip işi başka klasördeki bir exe'ye devreden başlatıcı
  desteklenmez; asıl exe hedef verilmelidir.

### 12. Gizlenen ya da örtülen pencere ve gönderilmeyen aksiyon (UX-STUCK-001)

Joplin'de sahiplik denetimi bir koşuda 755 aksiyonun 138'ini reddetti: noktada Paint ya da tarayıcı vardı. Red
doğruydu, ama aksiyonlar boşa gitti ve ekran "donuk" sayıldı (kayıtlı beş bulgunun dördünde serideki sekiz
aksiyonun en az yedisi hiç gönderilmemişti). İlk teşhis "pencere örtülü" idi ve hedefi üste almak redleri
azaltmadı. Kayıtlarda red dizilerinin neredeyse hepsi pencereyi kapatan BACK'in hemen ardından başlıyor: Joplin
kapatılınca penceresini gizleyip bir süre yaşıyor, araç da gizli pencereyi hedef ekran sayıyordu.

- Ön plandaki hedef pencere gizliyse ve hedefin başka görünür penceresi yoksa 0,6 sn beklenir; durum sürerse
  ekranda hedef yoktur (`target_window_hidden`). Başka görünür pencere varsa gizli pencere açılmakta olan bir
  diyalogdur ve hedef sayılır. Bu ayrım olmadan araç Notepad++'ta açılan Yazdır diyaloğunu BACK ile kapatıp
  aynı düğmeyi yineledi (kapsam dört koşuda %45–55). Kurtarma uygulamayı geri getirir ve keşif o ekranda BACK'in uygulamayı kapattığını
  öğrenir (§3).
- Nokta ön plandaki hedef pencerenin içindeyse ve başka uygulama onu örtüyorsa hedef pencere bir kez üste alınır
  (odak ve konum değişmez), sonra sahiplik yeniden denetlenir. Örten pencereye dokunulmaz.
- Gönderilmeyen aksiyonlar kurtarmayı yine tetikler, ama seride biri bile varsa `UX-STUCK-001` kararı verilmez
  (`recovery.undelivered`).

## Sonuçlar

Son ölçüm turu `51117573631`'dir (208b014, on uygulama, 600'er saniye).

- **Sağlamlık:** On uygulamanın onu da raporla ve motor hatasız bitti. Beklenen süreçler dışında hiçbir program
  hedef sayılmadı. Fazın son turlarında çıkan üç araç hatası düzeltildi:
  - açılmakta olan diyaloğun BACK ile kapatılması (§12);
  - uygulamanın geri verdiği yarım emojinin olay günlüğünü düşürmesi (JabRef);
  - 15 sn'lik pencere bekleme süresinin soğuk JVM'e yetmemesi (muCommander; süre 30 sn oldu).
- **Kapsam** (88c66e9'dan, yani son davranış değişikliğinden sonraki bütün koşular):

  | Tür | W9 (3.–7. tur) | W9b |
  |---|---|---|
  | Win32 (Notepad++) | %45–60 | altı koşuda %60–75 (beşi tam %60) |
  | WinForms (ShareX) | %7–71 | altı koşuda %14–64 |
  | WPF (ScreenToGif) | %70 | %70–80 |
  | WinUI (Hesap Makinesi) | %100 | bütün turlarda %100 |

- **Matris:** Win32 "Kısmen"den "İyi"ye çıkar: altı koşunun hepsi ölçütü tutar, ama beşi tam sınırdadır. WinForms "Kısmen" kalır. Swing "Sınırlı"dan "Kısmen"e çıkar.
- **Swing (muCommander):** kör ekran 9/9'dan koşu başına 1–2'ye indi, görülen pencere 8'den 25–43'e çıktı.
- **Joplin:** gönderilmeyen aksiyon koşu başına 74–104'ten en çok 8'e indi.
- **Triyaj (son tur, 42 bulgu):** 40 doğru, 2 belirsiz, 0 yanlış.
  - Doğru: 35 statik bulgu (tek tek bakılan tur `51104369934` ile aynı parmak izleri); düz metin saklanan girdi
    (ScreenToGif × 2, muCommander); KeePassXC'nin tema değişiminde çökmesi (çıkış kodu ve olay günlüğü doğruluyor);
    JabRef'in 6,6 sn yanıt vermemesi.
  - Belirsiz: JabRef'te iki `UX-STUCK-001`. Uygulama uzun metin girişinden sonra gerçekten yanıt vermiyordu, ama araç
    4–5 sn sonra yeniden başlattığı için donmanın kalıcı olup olmadığı görülmedi.
  - Önceki bir turda bir yanlış pozitif vardı: JabRef'in tanıtım katmanında `UX-STUCK-001`.
- **Android:** ortak strateji, fuzz ve ANR değişiklikleriyle bütün cihaz işleri geçti (`51092976449`, 95108ef).
  Sonradan ortak koda giren üç değişikliğin ikisini Android tetiklemez: `undelivered` sayacının hata kodlarını ve
  tutamaç serilerini yalnız Windows sürücüsü üretir. Üçüncüsü olay yazıcısının hata yoludur (yarım vekil karakter).
- **Kalan sınırlar:**
  - Ana pencere kuralı (§2) yanılabilir. Keşif ana pencereye hiç dönmeden bir alt pencereye iki farklı diyalogdan
    dönerse o alt pencere "ana" sayılır. ShareX'te altı koşunun birinde böyle oldu ve kapsam %14'te kaldı.
    Düzeltme Android'le ortak stratejiyi değiştirdiği için W10'a bırakıldı.
    **Düzeltme (W10):** kayıtlı 97 koşuyla yapılan ölçüm sorunun çok daha yaygın olduğunu gösterdi. Kural Notepad++
    koşularının 14'ünde de "Bul" diyaloğunu, UVtools'un 8 koşusunun 7'sinde ve ScreenToGif'in 8 koşusunun 5'inde bir
    alt pencereyi seçmişti. Yeni kural: ana pencere, başka pencereden geri dönülen ilk penceredir; onu açan üst
    pencereye sonradan dönülürse o olur. Aynı kayıtlarda yalnız bir ShareX koşusunda yanlış pencerede kalıyor.
  - Bul/Değiştir gibi sekmeleri ayrı pencere adı taşıyan diyaloglar pencere payını her sekme için ayrı alır.
  - JVM'de `PERF-MEM-001`: yığın çöp toplamadan önce büyür; Private Bytes artışı tek başına sızıntı demek değildir.
