# Statik analiz (`aegis static`)

Uygulamayı çalıştırmadan APK'yı inceler: manifest, ağ güvenlik yapılandırması, imza, gömülü sırlar ve
(isteğe bağlı) DEX kodu. Cihaz ya da emülatör gerekmez.

```bash
aegis static --artifact app-release.apk                       # manifest derinliği: saniyeler
aegis static --artifact app-release.apk --depth full          # DEX kod kuralları da (zaman sınırlı)
aegis static --artifact app-release.apk -f json,html,sarif    # SARIF: GitHub code scanning vb.
aegis static --artifact app-release.apk --suggest-scope       # koddaki hostlardan scope.yaml taslağı
```

Çıktı sıradan bir koşu dizinidir (`reports/<paket>_<zaman>/`). `report.html` ve `report.json`
yazılır; istenirse `report.sarif` da eklenir. `aegis diff` iki statik koşuyu da karşılaştırır.

`.apks`, `.xapk`, `.apkm` ve `.aab` da verilebilir ([ayrıntı](02-ilk-kosu.md#birden-çok-apklı-uygulamalar)). Parçalı
uygulamada yalnızca temel APK incelenir. `.aab` mağaza imzası taşımadığı için imza kuralları çalışmaz.

## Derinlik

- **`manifest`** (varsayılan): manifest, NSC, imza, native kütüphaneler ve kaynak dizelerinde
  (`strings.xml`, `assets/`, `res/raw/`) sır taraması.
  - 70 MB'lık bir uygulamada ~2 sn sürer.
- **`full`**: ek olarak DEX kodu okunur. Bu derinlikte çalışan kurallar:
  - TrustManager ve HostnameVerifier her şeyi kabul ediyor mu;
  - WebView'da JS köprüsü ve file:// erişimi; TLS hatalarını yok saymak (`proceed()`);
  - ECB modu, zayıf özet algoritmaları, sabit IV;
  - `MODE_WORLD_READABLE`, `Runtime.exec`;
  - SQL string birleştirme;
  - log'a hassas değer yazma.

  Koddaki sabit dizelerde de sır aranır.
  - Zaman sınırı `--timeout` (varsayılan 300 sn) ile verilir. Sınır dolarsa o ana kadar incelenen DEX
    dosyalarının sonucu raporlanır ve "kısmi sonuç" sınırlaması yazılır.
  - Kütüphane paketleri (`androidx.`, `kotlin.`, `com.google.`, `okhttp3.` …) varsayılan olarak
    atlanır (`static.ignore_packages`).

## Bulguları okumak

- Her statik bulgunun kartında **Konum (yapı dosyası)** kanıtı vardır:
  - manifest öğesi (`activity com.x.DebugActivity`), NSC dosyası ya da kod konumu
    (`Lcom/x/Net;->trust(...)`);
  - APK'da kaynak satırı yoktur.
- Gömülü sırların değeri rapora tam yazılmaz: ilk 4 ve son 4 karakter, uzunluk ve sha256 kısaltması.
- Güven düzeyleri:
  - **doğrulandı**: manifest gerçekleri;
  - **güçlü belirti**: kod kalıpları;
  - **olası**: sezgisel kurallar, ör. MD5 bütünlük denetimi için de kullanılıyor olabilir.
- "Statik analiz" bölümü dinamik fazlara aktarılan ipuçlarını gösterir: dışa açık bileşenler (ve
  koddaki extra anahtarları), deep link desenleri, koddaki hostlar. Aynı bilgi
  `static/hints.json`'dadır.

## `aegis run` ile

Android koşularında statik analiz kurulumdan önce otomatik çalışır (STATIC fazı). Bulguları aynı
rapora girer.
- Kapatmak için `--no-static` kullanın.
- Derinliği yapılandırmadan seçin: `static.depth: full`.
- Statik analiz hata verirse koşu sürer; rapora sınırlama olarak yazılır.
- Bulunan dışa açık Activity'ler keşiften önce **bileşen fazında** bozuk girdilerle doğrudan başlatılır.
  Çökerse `CMP-CRASH-001` bulgusu çıkar: cihazdaki başka bir uygulama da aynı çökmeyi tetikleyebilir.
- Aynı fazda uygulamanın **deep link**'leri de denenir: geçerli adres, bozuk kimlikler (`/abc`, `/-1`, çok
  uzun…) ve dış adres taşıyan parametreler (`?redirect=…`, `?url=…`).
  - Çökme yine `CMP-CRASH-001` olur; başlıkta "Deep link" yazar.
  - Uygulama verilen dış adresi doğrulamadan açarsa `DL-REDIR-001` (açık yönlendirme) çıkar. Denemede
    kullanılan `aegis-redirect.invalid` adresi gerçekte yoktur; gerçek bir siteye istek gitmez.
  - Yalnızca deep link'leri kapatmak için `platform.android.components.deep_links: false`.
- Dışa açık **servis** ve **receiver**'lar da bozuk girdilerle çağrılır; çökme yine `CMP-CRASH-001` olur.
- Dışa açık **provider**'lar başka bir uygulama gibi sorgulanır (`CMP-PROV-001`): veri döndürüyor mu, SQL
  enjeksiyonuna açık mı, klasörü dışındaki bir dosyayı açıyor mu? Yalnızca okuma yapılır. Raporda satır
  sayısı ve sütun adları görünür, verinin kendisi görünmez.
- Raporda "Bileşen fazı" tablosu hangi bileşenin kaç kez denendiğini gösterir. Statik bulgu (ör.
  `STATIC-AND-007`) ile onu kanıtlayan bulgu "Aynı bileşen" satırıyla birbirine bağlanır.
- Faz ayarları:
  - Yalnızca bazı türleri denemek için `platform.android.components.include: [activity, provider]`.
  - `--no-static` bu fazı da kapatır. Yalnızca fazı kapatmak için
    `platform.android.components.enabled: false`.
  - Faz toplam sürenin en çok %10'unu kullanır (`platform.android.components.budget_ratio`).
  - `static.depth: full` ile koddaki gerçek extra anahtarları kullanılır; denemeler daha isabetli olur.

## iOS (`.ipa`, `.app`)

```bash
aegis static --artifact Uygulama.ipa
aegis static --artifact Uygulama.app      # simülatör derlemesi (klasör)
```

Mac ya da ek paket gerekmez. Yalnız dosya incelenir; çalıştırmak için: [iOS](13-ios.md).

| Kural | Ne arar? |
|---|---|
| `STATIC-IOS-001` | Şifresiz bağlantı her adres için serbest (`NSAllowsArbitraryLoads`) |
| `STATIC-IOS-002` | Tek alan adı için gevşetilmiş ağ güvenliği |
| `STATIC-IOS-003` | Web görünümü ya da medya için şifresiz bağlantı |
| `STATIC-IOS-004` | Özel URL şeması (deep link ipucu) |
| `STATIC-IOS-005` | Hata ayıklayıcı bağlanabilir (`get-task-allow`) |
| `STATIC-IOS-006`, `-007`, `-011` | PIE, yığın koruması ya da ARC yok |
| `STATIC-IOS-008`, `-014` | Dosya ya da anahtar zinciri kaydı kilitliyken de okunabilir |
| `STATIC-IOS-009`, `-010` | İstenen izinler; eksik ya da boş izin açıklaması |
| `STATIC-IOS-012` | Riskli C işlevleri (`strcpy`, `MD5` …) |
| `STATIC-IOS-013` | Belgeler klasörü dışarıya açık |
| `STATIC-IOS-014` | Anahtarlık kaydı aygıt kilitliyken de okunabilir (`kSecAttrAccessibleAlways`) |
| `STATIC-IOS-015` | Nedeni bildirilmesi gereken işlev kullanılıyor, `PrivacyInfo.xcprivacy` içinde nedeni yok |
| `STATIC-IOS-016` | iOS SDK sürümü `static.required_ios_sdk` altında |
| `STATIC-IOS-017` | En düşük iOS sürümü `static.required_ios_min` altında |

- App Store'dan indirilen paketin kodu şifrelidir: ayarlar ve izinler denetlenir, koddaki sırlar aranamaz. Rapor bunu
  yazar. En iyi sonuç kendi derlediğiniz IPA ile alınır.
- Geliştirme imzalı pakette `STATIC-IOS-005` olağandır; kullanıcılara dağıttığınız paketi inceleyin.
- İmzanın geçerliliği doğrulanmaz.

## Kapsam taslağı

`--suggest-scope`, uygulamanın kodunda ve kaynaklarında görülen hostlardan `scope.suggested.yaml`
yazar.
- Bu yalnızca bir **taslaktır**: kendi sistemleriniz olmayan hostları silin.
- Yetki beyanı boş bırakılır; aktif ağ testleri ([yetkilendirme](08-yetkilendirme.md)) beyan doldurulmadan başlamaz.
