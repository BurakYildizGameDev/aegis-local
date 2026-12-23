# Uzak ajan: motor bir makinede, cihaz başka makinede

AegisLocal iki parçaya ayrılabilir:

- **Ajan** (`aegis agent serve`): cihazın bağlı olduğu makinede çalışır. Cihazı seçer, gerekirse emülatörü açar,
  uygulamayı kurar, dokunur ve cihaz kayıtlarını okur.
- **Motor** (`aegis run --driver-endpoint`): keşfi yönetir, bulguları üretir ve raporu yazar.

Aradaki bağlantı tek bir TCP portudur (ADR 0040). Böylece motor, emülatörün çalışamadığı bir makinede de çalışabilir:
CI'da emülatör ayrı bir makinedeyse ya da cihaz başka bir bilgisayara bağlıysa.

Rapor, bulgular ve tekrar üretme komutları aynıdır. Aynı tohumla aynı koşu aynı olayları üretir.

## Başlatmak

Cihazın bağlı olduğu makinede ajanı açın:

```bash
aegis agent serve --driver android --token-file ~/.aegis/ajan.token --port 7700
```

Token dosyası yoksa oluşturulur ve yalnızca sizin okuyabileceğiniz izinle yazılır. Ajan varsayılan olarak yalnızca
`127.0.0.1`'de dinler ve tek bir motora hizmet eder. Ctrl+C ile kapanır; açtığı emülatörü de kapatır.

Token dosyasını motorun çalışacağı makineye güvenli bir yoldan kopyalayın (`scp`, parola yöneticisi). Sonra o
makinede koşuyu başlatın:

```bash
aegis run -p android -a app-debug.apk --driver-endpoint 127.0.0.1:7700 --token-file ajan.token
```

APK bağlantı üzerinden ajana gönderilir. İki makine aynı klasörü paylaşıyorsa (ağ sürücüsü, Docker birimi)
`--share-dir <klasör>` ile kopyalama atlanır; dosyalar o klasörün içindeyse yolla gönderilir.

Cihaz seçimi ayarları (`--device`, `--avd`, `platform.android.*`) ajanın makinesinde uygulanır. Koşu ayarları
motordan ajana gönderilir.

## Güvenlik

Bağlantı **şifrelenmez**. Token yalnızca karşı tarafın kim olduğunu doğrular; ağdaki biri trafiği okuyabilir.

- **Önerilen yol, SSH tüneli:** ajan `127.0.0.1`'de kalır, motor tünelin yerel ucuna bağlanır.

  ```bash
  ssh -N -L 7700:127.0.0.1:7700 kullanici@cihaz-makinesi
  aegis run -p android -a app-debug.apk --driver-endpoint 127.0.0.1:7700 --token-file ajan.token
  ```

- **Güvenilir yerel ağ:** ajanı başka bir adreste dinletmek için `--host 0.0.0.0 --allow-remote` gerekir. Bunu
  yalnızca kimsenin dinleyemediği bir ağda yapın.
- **Sırlar ajana gider.** Giriş akışlarındaki `${env:...}` değerleri (parola, e-posta) motor tarafında çözülür ve koşu
  ayarlarıyla birlikte ajana gönderilir. Raporda ve olay kaydında maskelenirler, ama bağlantıda düz metindir.
  Gerçek hesap parolalarını yalnızca SSH tüneli üzerinden kullanın.
- **Ajanın çalışma klasörü** ham cihaz kayıtları içerir. `--work-dir` verilmezse ajan geçici bir klasör kullanır ve
  kapanırken siler. `--work-dir` verirseniz klasörü siz temizlersiniz.
- Ajan aynı anda tek motora hizmet eder. İkinci bağlantı, ilki kopmadıysa reddedilir. 300 saniye hiç ileti gelmeyen
  bağlantı kopmuş sayılır.

## Windows ajanı

Windows masaüstü uygulamalarını ayrı bir Windows makinesinde ya da sanal makinesinde (VM) koşmak için ajan
`--driver windows` ile başlatılabilir. Gerçek masaüstüne fare/klavye girdisi gideceği için `--allow-unisolated`
onayı zorunludur:

1. **Windows makinesinde** ajan paketini (`aegis-agent-win-x64.zip` ya da `-arm64.zip`) açıp `baslat.cmd` dosyasını
   çalıştırın; Python gerekmez ve 2. adımı atlarsınız. Paket `scripts/build_agent_win.py` ile üretilir. Ya da AegisLocal'ı
   kurun (`uv sync --extra windows`) ve `aegis doctor --platform windows` ile
   denetleyin. Ekranın kilitlenmesini ve uyku kipini kapatın.
2. Ajanı o makinenin **masaüstünde açtığınız** bir PowerShell penceresinden başlatın. SSH oturumundan ya da hizmet
   olarak başlatılan ajan masaüstünü göremez, uygulamanın pencerelerini okuyamaz:

   ```powershell
   uv run aegis agent serve --driver windows --allow-unisolated --token-file ajan.token --port 7700
   ```

3. `ajan.token` dosyasını motorun makinesine güvenli bir yoldan kopyalayın.
4. **Motorun makinesinde** (Linux da olabilir) tüneli açın. Windows makinesinde OpenSSH sunucusu kurulu olmalıdır:

   ```bash
   ssh -N -L 7700:127.0.0.1:7700 kullanici@windows-makinesi
   ```

5. Koşuyu başlatın. Hedef klasör ya da `.exe` bağlantı üzerinden gönderilir:

   ```bash
   aegis run --platform windows --artifact uygulama.exe --driver-endpoint 127.0.0.1:7700 --token-file ajan.token
   ```

`aegis replay` ve `aegis minimize` uzak ajana bağlanmaz; bulguyu yeniden üretmek için koşu klasörünü Windows makinesine
kopyalayıp komutu orada `--artifact <uygulama>` ve `--allow-unisolated` ile çalıştırın.

- **Sanal makine önerisi:** `--allow-unisolated` ajanın çalıştığı masaüstüne doğrudan girdi gönderdiğinden ve açık
  oturumu kullandığından, Windows ajanını kullanıcının günlük bilgisayarı yerine ayrı bir Windows VM içinde
  çalıştırmanız önerilir.
- **Paylaşılan klasör:** Taşınabilir uygulama klasörünü kopyalamadan göstermek için ajan ve motorda aynı yol ya da
  ortak bağlama noktası altında `--share-dir` verilebilir.
- **Güvenlik ve kapsam:** Kurucu dosyalar (`.msi`, `.msix`) yalnız ajan `--allow-install` ile başlatıldıysa
  kurulur ([Kurucular](12-windows.md#kurucular)). Bağlantı TLS kullanmadığı için yerel ağ dışında her zaman `--host 127.0.0.1` + SSH tüneli
  kullanın; yalnızca güvenilir ağda `--allow-remote` açın. Uzak makinede ekran kilitliyse preflight koşuyu
  durdurur; RDP oturumu simge durumuna küçültülürse UI Automation ve ekran görüntüsü durur.

## Bağlantı koparsa

- **Kısa kopma:** motor yeniden bağlanır. Yalnızca okuma çağrıları (ekranı okumak, ölçüm toplamak) tekrarlanır;
  dokunma gibi bir aksiyon yarıda kaldıysa tekrarlanmaz, kurtarma politikası devreye girer. Kopma olay kaydına kurtarma olarak yazılır.
- **Ajan kapandıysa:** koşu `driver_unresponsive` ile biter ve rapor o ana kadarki bulgularla yazılır.
- **Uzun süren çağrılar:** Kurulum ve cihaz seçimi 15 dakikaya, sıfırlama 5 dakikaya, diğer çağrılar 2 dakikaya kadar
  sürebilir. Emülatörün ilk açılışı bu sürenin içindedir.

## Sınırlamalar

- Ajan `--driver android`, `--driver windows --allow-unisolated` (Windows makinede) ve test için
  `--driver fake --model <yaml>` sürücülerini sunar.
- Bağlantı TLS kullanmaz; şifreleme SSH tüneline bırakılmıştır.
- Ajan ve motor aynı AegisLocal sürümünden olmalıdır. Protokol ya da şema sürümleri farklıysa el sıkışma reddedilir.
