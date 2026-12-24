# 0039 — Geniş turun düzeltmeleri: başlatıcı intent'i, süreç ömrü sonunda sızıntı kararı, ağaçsız ekranda donukluk

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-15 |
| **Faz** | A-Faz 17 (gerçek uygulama turu → v1.0.1) |
| **İlgili** | Doküman 4 A-Faz 17; ADR 0038 (ilk 10 uygulamanın düzeltmeleri), ADR 0023 (GC'li Activity sayımı) |

## Bağlam

ADR 0038'in düzeltmelerinden sonra (tur 2: yanlış pozitif %12) araç, F-Droid'den seçilen 50 yeni uygulamada
koşuldu (GitHub Actions run 49449872554, 100 koşu: her uygulama çevrimdışı ve çevrimiçi). Seçim ölçütleri
`scripts/ci/gercek/genis.yaml`'ın başında. Sağlamlık (100/100 koşu raporla bitti) ve etik ölçütleri geçti.
Bilgi düzeyi dışındaki bulgular elle incelendi: örnek bazında 402 gerçek, 84 yanlış, 66 belirsiz (yanlış pozitif
%17); tekil bulgu (uygulama + kural + konum) bazında %23. Ölçüt ≤ %10. Yanlışların kaynağı:

| Kural | Yanlış | Neden |
|---|---|---|
| PERF-MEM-001 | 35 | Eşik, açılıştan sonraki ilk dakikadaki 12 örnekte aşılıyordu: önbellekler dolarken PSS doğal olarak artar |
| PERF-MEM-002 | 12 | Pencere başına "düşmeden en az 2 artış": gecikmeli mesajın birkaç saniye tuttuğu Activity sayıldı |
| STAB-CRASH-003 / -001 | 8 | Uygulama `am start -n` ile **eylemsiz** başlatılıyordu; `getIntent().getAction()` null, iki uygulama açılışta çöktü (kapsam sıfır) |
| UX-STUCK-001 | 6 | UI ağacı olmayan oyun ekranları: ızgara dokunuşları küçük düğmeleri ıskalıyor, 8×8 algısal hash oyun içi değişikliği görmüyor, oyun BACK'i kendisi işliyor |
| STATIC-AND-004-SENSITIVE | 6 | Widget ayar ekranları (`APPWIDGET_CONFIGURE`): başlatıcı açar, dışa açık olmak zorunda |
| STATIC-AND-CODE-012 | 5 | "token" adlı ama kimlik bilgisi olmayan değerler: sözlükte arama terimi, `MediaSession.Token` |
| STATIC-AND-005 | 4 | Medya servisleri (`MediaBrowserService`, `MediaLibraryService`): sistem arayüzü ve Android Auto bağlanır |
| STATIC-AND-CODE-011 | 3 | `SQLiteOpenHelper.onCreate/onUpgrade/onDowngrade`'de sabitlerden kurulan DDL |
| STATIC-AND-008 | 2 | `MANAGE_DOCUMENTS` korumalı DocumentsProvider: `grantUriPermissions` platformun şartı |
| STATIC-SECRET-GENERIC | 2 | Android Yedekleme Hizmeti anahtarı (`backup_api_key`): manifest'te herkese açık dağıtılır |
| STATIC-AND-CODE-005 | 1 | Cordova `proceed()`'u yalnızca uygulama debuggable ise çağırıyor |

Ayrıca 17 uygulamada tutulan Activity sayısı koşu boyunca kalıcı olarak arttı (ör. 1 → 77, 0 → 31): bunlar
LeakCanary'nin tanımıyla (kapatılmış, GC'den sonra hâlâ erişilebilir) sızıntıdır ve gerçek sayıldı. Uygulamaların
kendi kodundaki çökmeler (15), dışa açık bileşen çökmeleri (11), log'a yazılan kullanıcı girdisi (11) ve manifest
bulguları da gerçek. Belirsiz kalanlar: güvenlik dışı amaçla MD5/SHA-1 (CODE-007), başka metotta kaçışlanıp
kaçışlanmadığı görülemeyen SQL birleştirmeleri, eklentiler için bilerek açılmış provider'lar, oyunda ANR ve kayıtsız
süreç ölümü (ikisi de emülatörün yavaş olduğu koşularda).

## Karar

1. **Başlatıcı intent'i.** `launch` ve `FOREGROUND` geri dönüşü `am start -a android.intent.action.MAIN -c
   android.intent.category.LAUNCHER -n <bileşen>` gönderir; bileşen yine açıkça seçilir.
2. **PERF-MEM-002 süreç ömrünün sonunda.** Tutulan sayı = GC'li canlı Activity − görev yığını kaydı (ADR 0038).
   Seri süreç başına tutulur; karar süreç değişince ya da koşu biterken verilir: son 2 ölçümün en düşüğü, sürecin
   en düşük değerinden en az 2 yüksekse sızıntı. Ara sıçrama (sonra toplanan) bulgu değildir. Başlık, tutulan
   sayının en çok hangi ekrandan sonra arttığını söyler. 1, 2 ve 3 ölçüm denendi; 50 uygulamada 2 ve 3 aynı
   sonucu verdi, 1 iki geçici sıçramayı bulgu saydı.
3. **Oracle'ların `finalize`'ı çağrılıyor.** Arayüzde vardı ama orkestratör hiç çağırmıyordu. Artık TEARDOWN'a
   geçişte, cihaz bağlantısı kapanmadan çağrılır; bulgu o geçiş olayına bağlanır. Bir oracle'ın hatası
   `oracle_finalize_failed` teknik olayı olur, raporu engellemez.
4. **PERF-MEM-001 ısınmayı saymaz.** Sürecin ilk 120 sn'si pencereye girmez ve pencere en az 300 sn kapsamalıdır
   (ayar değil sabit: eşik ayarları değişmedi). 50 uygulamada bulgu 47 koşudan 12'ye indi; kalan 12'nin 11'inde aynı
   koşuda Activity sızıntısı da var.
5. **UX-STUCK-001 ağaçsız ekranda karar vermez** (ekran kimliği `img:`). Rapor, ağaçsız ekran sınırlamasında
   bunu da yazar.
6. **Statik kurallar:** `APPWIDGET_CONFIGURE` sistem giriş eylemlerine eklendi; yalnızca medya servis eylemleriyle
   açılan servis STATIC-AND-005 değil; `_BENIGN_TOKEN` (arama, sayfa, iptal, medya oturumu… belirteçleri) CODE-012'de
   hassas ad sayılmaz, `session_token` sayılır; `SQLiteOpenHelper` şema metotlarında CODE-011 yok;
   `MANAGE_DOCUMENTS` korumalı provider'da STATIC-AND-008 yok; `backup_api_key` sır taramasına girmez;
   `onReceivedSslError` `ApplicationInfo.flags`'e bakıyorsa (debuggable kapısı) CODE-005 yok.
7. **Çökme başlığı:** crash buffer'da yalnızca "FATAL EXCEPTION" ve "Process:" satırları kaldıysa (kendi hata
   işleyicisi olan uygulama), istisna sınıfı ve mesajı eşleşen `am_crash` kaydından alınır. Önceden bulgu
   "Uygulama çöktü: unknown" başlığıyla çıkıyordu.
8. **Başka uygulamanın sistem diyaloğu** (3. tur). Sürücü APK'dan uygulama adını okur; çökme ya da ANR diyaloğunun
   metni bu adı içermiyorsa ("Pixel Launcher isn't responding") olay `other_app` ile işaretlenir ve STAB-ANR-001
   üretmez. Diyalog yine kapatılır. Ad okunamazsa diyalog hedefe ait sayılır (eski davranış).
9. **Yalnızca BACK'ten oluşan donukluk** (3. tur, Markor). Tanıtım sihirbazı BACK'i bilerek yok sayıyor; sayfalar
   aynı ekran kimliğini taşıdığı için strateji art arda BACK seçip UX-STUCK-001 üretiyordu. Etkisiz seri yalnızca
   BACK'ten oluşuyorsa ve ekranda dokunulabilir öğe varsa karar verilmez. Kurtarma olayına `other_actions` ve
   `clickable` eklendi; bu alanlar olmayan eski kayıtlarda kural eskisi gibi çalışır.
10. **Tepki vermiş ekran donuk sayılmaz** (4. tur ve geniş tur tekrarı). Keşif, bir ekranda etkisi bilinen
    aksiyonu (Markor'da "İleri") tekrar seçmeyip etkisiz öğeleri denediğinde ekran donuk görünüyordu; 9. karar
    yalnızca BACK serisini kapsıyordu. Koşu içinde aynı ekran kimliğinde bir aksiyon içeriği değiştirdiyse kurtarma
    olayı `responsive` taşır ve UX-STUCK-001 üretilmez. Dört turun kayıtları üzerinde simüle edildi: 10 bulgudan 9'u
    düşüyor (Markor 3, belirsiz saydıklarım 6); hiç tepki vermeyen ekran (Waistline) ve AegisTarget'ın kiosk ekranı
    bulunmaya devam ediyor. Bedeli: önce çalışıp sonra UI ağacı değişmeden donan ekran bulunmaz.
11. **Körlemesine tur** (49579162499). Önceki listelerde olmayan 50 uygulama, koşudan önce incelenmeden seçildi;
    yanlış pozitif oranı düzeltme yapılmadan ölçüldü (%4,9, tekil %5,6). Ardından yanlışların kaynakları düzeltildi:
    - Sistemin ayar ekranı olarak açtığı etkinlik (servisin meta-data XML'indeki `settingsActivity`: canlı duvar
      kâğıdı, ekran koruyucu, klavye, erişilebilirlik) hassas sayılmaz. Üç gerçek APK'da `aegis static` ile
      doğrulandı.
    - `android.accounts.AccountAuthenticator` ve `android.content.SyncAdapter` servisleri medya servisleri gibi
      sistemin bağlandığı servis sayılır (STATIC-AND-005 yok).
    - Sistemin boş ya da önbellekteki süreci budaması (`am_kill` sebebi ya da exit-info açıklaması "too many
      empty", "empty #N") süreç ölümü değildir.
    - DL-REDIR-001'in web görünümü kanalı, yönlendirme host'unu metinde bir adresin host'u olarak arar. Tarayıcılar
      verilen adresi açar ve hata sayfası onu yazar; host orada yalnızca kodlanmış sorgu parametresinin içindeydi.
    - Noktasız host adı (`http://aegis/`) yerel ağ adı sayılır: keşfin tarayıcıya yazdığı sözcük bulguya dönüşmüyor.
    - Zaman damgası ve düzey taşıyan metin (uygulamanın log ekranı) hata mesajı sayılmaz.
    - Başlatıcı etkinliği olmayan uygulama (yalnızca hızlı ayar kutucuğu) motor hatasıyla değil `not_launchable`
      nedeniyle biter; rapor "keşfedilemedi, yalnızca statik bulgular" sınırlamasını yazar, çıkış kodu bulgulara
      göredir.

    Simülasyon (statik kurallar hariç, onlar APK ister): körlemesine turdaki dinamik yanlışların hepsi düşüyor;
    1–4. turlarda ve iki geniş turda gerçek sayılmış bulgu düşmüyor. Geniş tur tekrarında keşfin yazdığı adresten
    gelen bir NET-CLEAR-001 (`http://aegis/status`) da düşüyor.

## Sonuçlar

- Activity sızıntısı bulgusu artık koşu ilerlerken değil, süreç bittiğinde ya da koşu sonunda görünür. Konsolda
  canlı görülmez; raporda vardır. Süreç sızıntıdan hemen sonra ölürse (2 ölçüm geçmeden) bulgu çıkmaz.
- AegisTarget T05 yeni kuralla sürüm matrisinde (49552078004, T01–T18, 3 tohum) üç tohumda da bulundu; oranlar
  %94, %100, %100, negatif yok. Eski AegisTarget koşularıyla simülasyon yapılamadı: onlarda görev yığını kaydı
  (`activity_records`) yoktu.
- Kalıcı sızıntıların gerçek olduğu yığın dökümüyle doğrulanmadı. Sayı kapatılmış ve GC'den sonra erişilebilir
  Activity'yi gösterdiği için tanım gereği sızıntıdır, ama hangi referansın tuttuğunu söylemez. Yığın dökümü
  (`am dumpheap`) ve referans yolu sonraki bir iyileştirme.
- Düzeltmelerden sonraki yanlış pozitif oranı yeni bir turla ölçülür (Doküman 4 A-Faz 17). %0 tahmini, yanlışların
  hepsinin düzeltilen kaynaklardan geldiği varsayımına dayanır; yeni tur yeni yanlışlar gösterebilir.
- Tekrar turunda (49552065159) CODE-005 Waistline'da yine çıktı: debuggable kapısı alan referansını `flags:I`
  diye arıyordu, androguard ise `ApplicationInfo;->flags I` yazıyor. Birim testi aynı uydurma biçimle yazıldığı için
  yakalamadı. Test artık gerçek APK'dan alınmış satırları kullanıyor; düzeltme gerçek APK üzerinde `aegis static`
  ile doğrulandı. Diğer statik düzeltmelerin (medya servisi, DocumentsProvider, şema metotları, token adları,
  yedekleme anahtarı) tekrar turunda bulgu üretmediği görüldü.
- Markor'un tanıtım sayfaları aynı ekran kimliğini taşıdığı için keşif orada döngüye giriyor (4. turda koşu başına
  ~35 donukluk kurtarması). Kapsam ölçütü yine geçiyor; ama keşif süresi boşa gidiyor. Etkisi bilinen aksiyonu
  yeniden seçen bir strateji değişikliği keşfin belirlenimciliğini etkilediği için bu faza alınmadı.
- Körlemesine turun oranı düzeltmelerden önce ölçüldüğü için aracın görmediği uygulamalardaki oranı temsil eder.
  Düzeltmelerden sonraki oran bu uygulamalarda ölçülürse yine örneklem içi olur; bir sonraki bağımsız ölçüm yeni bir
  körlemesine liste ister.
- `not_launchable` yeni bir bitiş nedenidir. JUnit raporu onu da "koşu yarıda kaldı" diye gösterir: dinamik testler
  gerçekten yapılmadı.
- `config.schema.json` değişmedi.

## Ek (2026-12-24): sızıntının başlangıç değeri ve ekranı

34 kısa Android koşusunda T05 dört kez kaçtı. Kayıtlar yeniden değerlendirilince `PERF-MEM-002`'de iki sorun çıktı:

- **Başlangıç değeri** artık koşudaki bütün süreçlerin en düşüğüdür. Sürecin ilk ölçümü sızıntılı ekran açıldıktan
  sonraya düşünce artış bir eksik sayılıyordu. Aynı kayıtlarda bulunan sızıntı 36'dan 38'e çıktı. Hep aynı sayıda
  Activity tutan uygulamada başlangıç değeri de o sayıdır, bulgu üretilmez.
- **Sızıntının ekranı** artışa oranıyla seçilir (`artış² / görüldüğü örnek`), eşitlikte ada göre. Ana ekran her örnekte
  görüldüğü için artış sayıları eşit çıkıyor, eşitliği Python'un her çalıştırmada değişen küme sırası bozuyordu:
  36 raporun 21'i sızıntılı ekran yerine ana ekranı gösteriyordu. Ekran parmak izine girdiği için `aegis diff` aynı
  sızıntıyı "kapanan + yeni" sayabiliyordu. Yeni kuralda 38 bulgunun 36'sı doğru ekranı gösteriyor.
- Eski raporlarda yanlış ekranla yazılmış sızıntı, yeni raporla karşılaştırılınca bir kez farklı görünür.

## Ek (2026-12-24): BACK'in çıkarmadığı ekran

Yukarıda "bu faza alınmadı" denen Markor döngüsü ölçüldü: iki 10 dakikalık koşuda keşif eylemlerinin 283/320 ve
237/273'ü BACK. Sihirbazın sayfaları tek ekran kimliği taşıyor; o ekranda art arda 40 eylemden sonra
(`max_actions_per_screen`) motor yalnızca BACK gönderiyor, sihirbaz BACK ile kapanmıyor, kurtarmanın yeniden başlatması da
aynı ekrana dönüyor. Kapsamın etkilenmediği varsayımı yanlıştı: uygulamanın kendisi hiç keşfedilmiyor.

- Sınır dolduğunda BACK o ekranda en az 2 kez denendiyse ve **hiç** başka ekrana götürmediyse BACK yerine aday seçilir:
  önce hiç denenmemiş olan, yoksa ekranın içeriğini en sık değiştiren (ağırlıklı, tohumlu rastgele). Tehlikeli ve
  çökmeye karışmış adaylar seçilmez.
- BACK'in çıkardığı ekranlarda davranış değişmez.

## Ek (2026-12-24): iki süreçte görülen sızıntı

Android 11'deki kabul koşusunda sızıntılı ekran iki ayrı süreçte açıldı, ikisi de sızıntı ölçüldükten sonraki ölçüme kadar
yaşamadı: "son iki örnek" şartı sağlanmadı, T05 kaçtı. Sürecin yalnızca son örneğinde görülen artış, **aynı ekran** için
ikinci bir süreçte de görülürse artık sızıntı sayılır. Farklı ekranların tekil artışları sayılmaz. Bu kanıt koşu sonuna
saklanır ve yalnızca daha güçlüsü çıkmazsa bildirilir: 2 saatlik koşuda erken bildirilince 123 yerine 2 yazıyordu.

18'i gerçek uygulama turundan 140 kayıt yeniden değerlendirildi: bulunan sızıntı 59'dan 60'a çıktı, eklenen bulgu bu
kaçan T05'tir; gerçek uygulamalarda yeni bulgu yok.

## Ek (2026-12-24): sızıntı şüphesi yeniden açılarak doğrulanır

T05 iki kabul koşusunda daha kaçtı (#70 tohum 84, #71 tohum 82). Sızıntılı ekran her süreçte bir kez açılmış, tutulan
Activity sayısı 1'de kalmıştı. Eşiği 1'e indirmek çözüm değil: sistem son kapatılan Activity'yi geçici olarak tutabilir.

Keşifte sayı artınca şüpheli pencere (artıştan önce görülenlerin en seyrek görüleni) iki kez daha açılıp kapatılır
(`engine/leak_probe.py`). Sızıntı varsa sayı birikir ve mevcut kural bulur; bulgu kuralı değişmez. Kayıtlarda sınandı:
10 AegisTarget koşusunun hepsinde ilk şüpheli `LeakyActivity`; 20 gerçek uygulama koşusunda koşu başına 0–8 şüphe. Sınır
koşu başına 3 doğrulama, doğrulama başına 12 eylem. Şüphe günlüğe `technical: leak_probe` olarak yazılır.

İlk cihaz koşusunda tohum 82 yine kaçtı: sayı 1'den 3'e çıktı, ama ikinci ölçümden önce başka bir hata süreci öldürdü.
Doğrulama bitince iki ölçüm artık hemen alınır. Yalnız ölçümde artmayan pencere elenir; sonucu ölçülemeyen pencere
sonraki süreçte yeniden denenebilir.

## Ek (2026-12-24): değişen başlatıcı ve donan cihaz

Gerçek uygulama turunda iki F-Droid koşusu `max_recoveries` ile erken bitti:

- **Simge değişikliği.** Keşif "hesap makinesi olarak gizle" ayarını açtı; uygulama manifest'teki başlatıcı bileşenini
  kapatıp başkasını açtı. Uygulama kapanınca araç eski bileşeni 15 kez başlatmayı denedi. `am start` artık hata verirse
  etkin başlatıcı sistemden sorulur (`cmd package query-activities`) ve bir kez daha denenir.
- **Donan cihaz.** Emülatörün sistemi ("Process system isn't responding") 72 saniye yanıt vermedi, 15 kurtarma 10 saniyede
  tükendi. Uygulama son 3 kurtarmada hiç görülmediyse denemeler arasında 1, 2, … en çok 6 saniye beklenir. Uygulama geri
  gelip yine çöküyorsa beklenmez: çöken uygulamanın koşusu yavaşlamaz.
