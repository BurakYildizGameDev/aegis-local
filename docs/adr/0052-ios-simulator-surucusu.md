# ADR 0052 — iOS simülatör sürücüsü

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-23
- **Faz:** 19b (Doküman 3)

## Bağlam

iOS uygulaması yalnızca macOS'ta, Xcode'un simülatöründe çalıştırılabilir. Kararlar GitHub'ın macOS makinelerinde
yapılan iki ölçüme dayanır (iOS 26.2 ve 26.5, `deney/ios-simulator`):

| Ölçülen | Sonuç |
|---|---|
| Simülatörün açılması | 75–112 sn |
| WebDriverAgent'ın hazır olması | 37–245 sn |
| Ekran ağacı (JSON) / ekran görüntüsü | ~0,2 sn / ~0,15 sn |
| Dokunma; tek istekte 10 dokunuş | 0,4 sn; 0,7 sn |
| 1000 harf yazma / silme | 1,5–2,5 sn / ~9 sn |
| Çökmeden sonra `.ips` raporunun yazılması | 8–90 sn, bazen daha uzun |
| Donmuş uygulamada ağaç okuma | 5–8 sn sonra yalnız kök düğüm |

## Karar

### 1. Kapsam
Yalnızca simülatör derlemesi (`.app`). Gerçek aygıt ve IPA desteklenmez. `--platform ios` macOS dışında başlamadan
engellenir. Ağ yakalama ve uzak ajan yoktur.

### 2. Simülatör
Her koşu kendi simülatörünü oluşturur ("aegis-…") ve siler; kullanıcının simülatörlerine dokunulmaz.
`platform.ios.simulator` verilirse o kullanılır, silinmez; sonunda uygulama ondan kaldırılır. Yarıda kalan koşunun
simülatörünü `aegis doctor --platform ios` bildirir.

### 3. WebDriverAgent
Appium'un hazır derlemesi kullanılır; `xcodebuild` ve ek Python paketi gerekmez. Araç dosyayı kendisi indirmez: `doctor`,
sürümü ve SHA-256'sı sabit indirme komutunu gösterir. İstemci yalnız 127.0.0.1'e bağlanır (`http.client`).

### 4. Ekran ve girdi
- Uygulama öğeleri ağaçtan alınır; klavye tuşları, durum çubuğu ve kaydırma çubukları alınmaz. Düğmenin içindeki yazı ayrı
  öğe değildir. Klavyenin altında kalan öğeleri WebDriverAgent görünmez bildirir.
- iOS'ta geri tuşu yoktur: açık klavyede "Return", sonra gezinme çubuğundaki geri düğmesi, o da yoksa sol kenardan çekme.
- Hızlı dokunma tek istekte gönderilir. Aralıklar tek tek ölçülemez; sonuçta yalnızca hedef aralık ve toplam süre yazar.
- Sistem pencereleri (izin, "… içinde aç") kabul edilir ve olay olarak yazılır. Uygulamanın kendi uyarılarına dokunulmaz.

### 5. Çökme, kapanma, donma
- Simülatördeki uygulama Mac'te sıradan bir süreçtir; kapandığı süreç numarasından anında görülür.
- Objective-C istisnasının adı ve yığını uygulamanın hata çıktısında hazırdır, rapor beklenmez. Anahtarı yeni
  `normalize_apple_stack` üretir: istisna adı + uygulamanın kendi ilk 5 işlevi.
- Simülatör `/tmp` ve `/var` altına çıktı yazamaz, `simctl` de hata vermez (ölçüldü: 6'da 0; proje ve ev klasöründe 4'te 4).
  Koşu dizini oradaysa çıktı `~/.aegis/ios-cikti` altında tutulur, koşu sonunda silinir.
- Sinyalle kapanmada `.ips` raporu `crash_report_wait_s` (90 sn) kadar beklenir. Gelmezse SpringBoard'un bildirdiği sinyal
  yazılır; o durumda yığın yoktur. `SIGKILL`/`SIGTERM` beklenmez, süreç ölümü sayılır.
- Ağaç 4 sn içinde gelmezse ana iş parçacığı, okuma sürerken `sample` ile örneklenir (yanıt donma bitince de gelebilir;
  sonradan alınan örnek bir şey göstermez). Olay döngüsünde bekliyorsa ya da ekran ağacını hazırlıyorsa donma sayılmaz:
  yavaşlık Mac'in kendisinden olabilir.
- `sample` ek seçeneksiz çağrılır: donmuş uygulamada ilk kullanım 7-17 sn, `-mayDie` ile 63-100+ sn, `lldb` 30-80 sn.
- WebDriverAgent istekleri sırayla işler ve arada bir takılır (en uzun ölçülen 58 sn); istek sınırı 90 sn.
- WebDriverAgent kapanan ya da yeniden başlayan uygulamanın eski sürecine bir süre daha bakar ("is not running"). Başlatma
  yeni süreç numarasını bekler; ekran okuma en çok 10 sn yeniden dener.

### 6. Günlük
`log stream` yalnızca uygulama paketinin içindeki kodun satırlarını alır. Sistem kitaplıklarının aynı süreçten yazdığı
satırlar uygulamanın sızıntısı değildir ve sayıca kat kat fazladır.

### 7. Veri
Veri klasörü Mac'in diskinden okunur: `UserDefaults` anahtarıyla, SQLite tablo ve sütunuyla. Veri silme, uygulamayı kaldırıp
yeniden kurmaktır; anahtarlık ayrıca sıfırlanır, çünkü kaldırınca silinmez.

### 8. Hız
Durulmuş bir simülatörde (GitHub'ın 3 çekirdekli Mac'i, iOS 26.5) ölçülen istek süreleri: ekran ağacı 0,11–0,16 sn, klavye
açıkken 0,6 sn; dokunma 0,4 sn; 17 harf yazma 0,4 sn, temizleyip yazma 0,8 sn. Ağaçtan `accessible` ve `customActions`
alanlarını çıkarmak ölçülebilir kazanç sağlamadı; süreyi `visible` belirler ve o gereklidir. En uzun duraklamalar simülatör açıldıktan sonraki
ilk dakikalarda görülür: sistemin arka plan işleri makineyi doldurur, tek bir istek 80 sn'yi bulabilir.

Metin girişi (dokun, odağı bekle, temizle, yaz, geri oku, klavyeyi kapat) 2,65 sn sürüyordu. Dokunuştan sonraki sabit 0,3 sn
bekleme kaldırıldı: odaklanan öğenin yeri dokunulan alanla karşılaştırılır, uyuyorsa hemen yazılır (2,24 sn; 15 girişin
15'i doğru). Uymuyorsa 0,3 sn dolana kadar yeniden sorulur, sonra odaktaki alan kabul edilir; ama odak ekrandaki
başka bir metin alanındaysa yazılmaz: boş yere dokunup klavye kapatılır ve alan bir kez daha denenir.

Bu denetim bir hatayı ortaya çıkardı: klavyeyi kapatacak "boş yer" gezinme çubuğuna denk geliyordu ve klavye açık
kalıyordu. Yatay ekranda klavye parola alanını örttüğünden parola e-posta alanına yazılıyordu. Boş yer artık çubuğun altından
seçilir.

Bütün çağrıların süresi ölçülünce (52084602619, iki uygulamalı tam koşu, ~860 sn) iki gereksiz kalem görüldü: her depolama
taramasında sorulan veri klasörü (20 çağrı, 42,6 sn) ve hiç kullanılmayan ana ekran ağacı (okuma başına ~4 sn). Klasör artık kurulum başına bir
kez sorulur, ana ekranın ağacı okunmaz. Kalan sürenin çoğu dokunma (0,5 sn), ekran ağacı (0,33 sn) ve çökmeden sonraki
`simctl launch`'tır (10-24 sn); bunlar WebDriverAgent'ın ve `simctl`'in kendi süreleridir.

## Sonuçlar

- Motor kodu değişmedi. Yapılandırma şemasına `platform.ios` eklendi (eklemeli).
- Rapor geç gelen bir çökme yığınsız, zamanında gelen aynı çökme yığınlı yazılır; ikisi ayrı bulgu görünür.
- Denetim `ios-surucu.yml`: gerçek simülatörde sürücü testleri, sözleşme testleri ve bilinen hatalı uygulamada tam koşu.
