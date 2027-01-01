# AegisTarget (Android)

**Hataları bilerek eklenmiş** küçük bir not uygulaması. AegisLocal'ın her özelliği, bu
uygulamadaki belirli bir hatayı bulabildiğiyle kanıtlanır (TDD-2 §15). Mağazaya gitmez;
yalnızca emülatörde test hedefidir.

> **Durum (A-Faz 15, v10 — 0.0.10):** `LoginActivity` (View, giriş noktası; **giriş zorunlu**: yalnızca
> `demo@aegis.test` / `Aegis-2026` ve ikinci kullanıcı `demo2@aegis.test` / `Aegis-2027`;
> oturum hatırlanır, `pm clear` ile silinir; yanlış girişte hata metni)
> → `MainActivity` (Compose not listesi, "+" ile yeni not, "Ara", "Ayarlar", "Ağır" / "Native" / "Galeri";
> API 33+ bildirim izni ister) → `EditorFragment` (View; açıkken alttaki liste gizlenir),
> `SettingsActivity` ("Deneysel senkron" anahtarı, "Şimdi senkronize et", "Hesabı sil" onaylı, "Çıkış"
> oturumu kapatır), `HeavyActivity` (Compose), `NativeActivity` (Compose + JNI `libaegisnative.so`),
> `LeakyActivity` (View). Enjekte hatalar:
> - **T01** başlık > 5000 → `IllegalArgumentException`
> - **T02** "Ağır işlem" ana thread'de 10 sn uyur; bu sırada dokunulursa → input ANR
> - **T03** Kaydet'ten sonraki 1,5 sn içinde döndürme → `IllegalStateException: Fragment … not attached`
> - **T04** Native ekranda girdi `boom` → JNI `abort()` (SIGABRT tombstone)
> - **T05** `LeakyActivity` her açılışta kendini statik listeye ekler → `Activities` sayısı artar
> - **X01** (giriş arkasında) "Deneysel senkron" AÇIKKEN "Şimdi senkronize et" → `IllegalStateException:
>   experimental sync without token` (anahtar kalıcıdır; sıra önemli)
> - **T11** `notes://open/abc` (sayısal olmayan kimlik) → `NumberFormatException`
> - **X02** `notes://open/1?redirect=<adres>` → adres doğrulanmadan tarayıcıda açılır (açık yönlendirme)
> - **X03** `notes://open/1?url=<adres>` → adres doğrulanmadan uygulama içi WebView'de yüklenir (2 sn gecikmeyle)
> - **X04** ana ekranda "Örnek" → T11 ile aynı çökme, arayüzden; araç tek bulguda birleştirmeli
> - **X05** `SyncService`, `account` extra'sı yoksa → `NullPointerException`
> - **X06** `ImportReceiver`, `items` extra'sı yoksa → `NullPointerException`
> - **X07** `HistoryProvider` → `projection` SQL'e aynen konur, şema okunur
> - **X08** `NotesProvider.openFile` → `..%2F` ile uygulamanın klasörü dışındaki dosya açılır
> - **X09** `NotesProvider` → bütün notlar izinsiz okunur
> - **T06** Kaydet'e her dokunuş `POST /notes` gönderir; hızlı dokununca aynı not yinelenir (`EditorFragment.kt`)
> - **T09** her giriş denemesi parolayla birlikte düz HTTP'den de gider (`Backend.kt`)
> - **T17** kaydedilen not `GET /notes/{id}` ile geri okunur; sunucu onu başka kullanıcıya da verir
> - **T18** "Ayarlar" açılınca `GET /admin/stats`; sunucu kimliği denetlemez
> - **X11** "Ara" ekranı: sunucu tırnaklı girdide SQL hatasını 500 gövdesinde döndürür
> - **X12** "Ara" ekranı: sunucu girdiyi HTML yanıtına kodlamadan yazar
> - **X14** Ayarlar → "Profil": yazılan ad saklanmaz; uygulama arka planda kapatılıp geri açılınca alan boştur
> - **X16** aynı ekranda fotoğraf düğmesinin adı yok; ekran okuyucu ne olduğunu söyleyemez (boyutu yeterli)
> - **X17** aynı ekranda bilgi düğmesi 32 dp, önerilen 48 dp'den küçük (adı var)
> - **X18** aynı ekranda ses artırma tuşuna basılınca → `IllegalStateException`
> - **X10** ağ güvenlik yapılandırması `127.0.0.1`'e düz HTTP'ye izin verir
> - **Negatif kontrol:** `RefreshReceiver` arka planda servis başlatır; sistemin reddetmesi bulgu OLMAMALI
> - **T07** her giriş denemesi doğrulamadan önce `Log.d("AegisLogin", "login $email $password")`
> - **T08** her giriş denemesi doğrulamadan önce düz `SharedPreferences`'a (`login_draft.xml`, `pwd`)
> - **Negatif kontrol:** başarılı girişte parola `EncryptedSharedPreferences` (`secure_prefs.xml`) içine de
>   yazılır; şifreli olduğu için PRIV-STORE-001 ÇIKMAMALI
> - **T16** düzenleyici taslağı Activity'ye bağlı bir ViewModel'de `lateinit`; yalnızca listeden açılırken
>   atanır. Döndürmede hayatta kalır, ama süreç arka planda öldürülüp son görevlerden dönülünce sistem
>   `EditorFragment`'ı kayıtlı durumdan geri yükler ve taslak atanmamıştır →
>   `UninitializedPropertyAccessException` (`EditorDraft.kt`)
>
> Giriş için setup flow: [`aegis_setup_flows.yaml`](aegis_setup_flows.yaml) (`AEGIS_TARGET_EMAIL`,
> `AEGIS_TARGET_PASSWORD` ortam değişkenleriyle).
>
> Kalan ekranlar ve hatalar fazlara göre eklenir; takvim aşağıda ve `expected_findings.yaml`'da.
>
> Not: bu imajda `EditText` metni varsayılan olarak 5000 karakterde kesiyor (API 34'te ölçüldü); başlık
> ve e-posta alanlarında `maxLength="20000"` bu yüzden açıkça verildi.

## Derleme ayarları

| Ayar | Değer |
|---|---|
| Paket | `com.aegis.target` |
| `minSdk` / `targetSdk` / `compileSdk` | 26 / 34 / 37.2 (Compose BOM 2026.12 kütüphaneleri 37.1+ istiyor) |
| AGP / Gradle / Kotlin | 9.5.3 / 9.9.3 (wrapper, sha256 sabit) / 2.5.0 |
| UI | Jetpack Compose (BOM 2026.12.00), `testTagsAsResourceId = true`; bazı ekranlar View (A4+) |
| JDK | 17+ (`JAVA_HOME`) |
| NDK / CMake | 28.2.13676358 / 3.22.1 (T04; yalnızca `x86_64` ve `arm64-v8a`) |
| Debug source set | `app/src/debugCa/res` — proxy CA'sı varsa debug build'e eklenir (aşağıda) |

## Derleme ve kurulum

Önce Android SDK ve emülatör: [docs/dev-setup-android.md](../../../docs/dev-setup-android.md).

```bash
./gradlew installDebug          # Windows: .\gradlew.bat installDebug
adb shell am start -n com.aegis.target/.LoginActivity
```

### Backend ve HTTPS yakalama (A13)

Uygulama backend olmadan da çalışır; istekler arka planda düşer. Backend ile:

```bash
uv run python test-targets/backend/serve.py                  # HTTP 8000 + HTTPS 8443
uv run aegis cert export -o test-targets/android/AegisTarget/app/src/debugCa/res/raw/aegis_debug_ca.pem
./gradlew assembleDebug                                      # CA debug build'e gömülür
./gradlew assembleRelease                                    # CA'sız: NET-TLS-001 kontrolü
./gradlew assembleDirect                                     # proxy ayarını yok sayar, backend 10.0.2.2: WireGuard testi
```

CA bilgisayara özeldir ve depoya girmez. Dosya yoksa proje yine derlenir, yalnızca HTTPS yakalanamaz. Backend'in
sertifikası kendi imzalıdır: `network.upstream_insecure: true` gerekir. Release build yalnızca emülatörde
denenebilsin diye debug anahtarıyla imzalanır.

## Hata takvimi (Doküman 4, Ek A)

| Hata | Eklendiği faz | Doğrulandığı faz |
|---|---|---|
| T01 uzun başlık çökmesi | A4 | A5, A7 |
| T02 ANR | A5 | A5 |
| T03 rotate çökmesi | A4 | A5, A8 |
| T04 native abort | A5 | A5, A7 |
| T05 Activity sızıntısı | A5 | A5/A6 |
| Login arkası gizli çökme | A6 | A6 |
| T06 çift POST, T09 düz HTTP login | A13 | A13 |
| T12 eksik `items` (ağ kaosu), X13 kapanmayan yüklenme göstergesi | A14 | A14 |
| T07 log'a parola, T08 prefs'e parola | A7 | A7 |
| T10 exported NPE, T11 deep link çökmesi | A11 | A12 |
| X02 / X03 deep link açık yönlendirme (tarayıcı / WebView) | A12 | A12 |
| X04 aynı çökme arayüzden; X05 servis, X06 receiver; X07–X09 provider (SQL, dosya, veri) | A12 | A12 |
| T13–T15 statik (allowBackup, ExportedDebugActivity, `strings.xml`'de sahte AWS anahtarı) + exported `NotesProvider` | A11 | A11 |
| T16 süreç ölümü geri yükleme | A8 | A8 |
| T17 IDOR, T18 kimliksiz admin (backend) | A13 | A15 |
| X14 kaybolan form metni | 29d | 29d |
| X16 adsız düğme, X17 küçük dokunma alanı; yavaş açılan oyun (`oyun`, `yavas` sürümü) | 34 | 34 |
| X18 ses artırma tuşu çökmesi | 36 | 36 |
