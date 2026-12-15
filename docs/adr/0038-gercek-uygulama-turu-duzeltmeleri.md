# 0038 — Gerçek uygulama turunun düzeltmeleri: GC'siz sızıntı kuralı yok, statik kurallarda değer akışı

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-15 |
| **Faz** | A-Faz 17 (gerçek uygulama turu → v1.0.1) |
| **İlgili** | Doküman 4 A-Faz 17; ADR 0023 (GC'yi kısmen değiştirir), ADR 0031 (CA stratejisi) |

## Bağlam

v1.0.0'ın kabulü kendi hedef uygulamamızla (AegisTarget) yapıldı. A17'de F-Droid'den 10 açık kaynak uygulama, her biri
çevrimdışı (ağ kapalı, bütün fazlar) ve çevrimiçi (yalnızca keşif ve stres, trafik kaydı) olarak 10'ar dakika
koşuldu (GitHub Actions, run 49440086442). Sağlamlık, kapsam ve etik ölçütleri geçti. Bilgi düzeyi dışındaki
bulgulardan elle incelenip karar verilenlerin %40'ı yanlış pozitifti; ölçüt ≤ %10. Yanlışların kaynağı:

| Kural | Örnek | Neden |
|---|---|---|
| STATIC-AND-CODE-012 | 50 | Log mesajının kendisi ("Autofill password hint"), etiket ve görünüm kimliği (`R.id.password`) "hassas değer" sayıldı; `hint == "password"` karşılaştırması da |
| PERF-MEM-002 | 14 (7 uygulama) | Release APK'da GC zorlanamıyor; döndürme ve geri gezinmeden sonra toplanmamış Activity'ler ham sayıyı art arda artırıyor |
| STATIC-AND-004-SENSITIVE | 8 | Sistemin "uygulama ayarları" / veri kullanımı bağlantısı için dışa açık `SettingsActivity` adı yüzünden hassas sayıldı |
| UX-STUCK-001 | 2 | "Tüm dosyalara erişim" appop'u `install -g` ile verilmiyor; keşif Ayarlar'a gidip izin ekranında takıldı |
| STATIC-AND-CODE-011 | 1 + 24 belirsiz | Sabit tablo/sütun adlarının ve sayısal kimliklerin birleştirilmesi SQL enjeksiyonu sayıldı |
| STATIC-SECRET-PRIVATE-KEY | 1 | Yalnızca PEM başlığı (ayrıştırma kodunun sabiti), gövde yok |
| STATIC-AND-CODE-001/008 | 3 | BouncyCastle'ın kendi EST istemcisi ve şifre kipleri; uygulamanın kararı değil |

## Karar

1. **PERF-MEM-002 yalnızca GC zorlanmış örneklerde.** ADR 0023'ün "GC'siz örneklerde eski kural (art arda 3 artış)"
   kısmı kaldırıldı: GC'siz sayıyla bulgu üretilmez, rapor sınırlama yazar ("GC zorlanamadı … PERF-MEM-002
   aranmadı"). GC, debuggable APK'da yine `run-as`; değilse **root'lu emülatörde** `su 0 kill -10 <pid>` ile
   zorlanır (root bir kez sorulur). Gerçek cihazda `su` denenmez: root yöneticisi ekranda izin penceresi açar.
   Tur 2 GC zorlanınca da 12 bulgu verdi: canlı sayıya görev yığınındaki Activity'ler de giriyor (X → Y → X
   gezintisi meşru olarak üç Activity bırakır). GC'li örnekte sürücü `dumpsys activity activities`'ten paketin
   yığın kayıtlarını da sayar (`metrics.activity_records`); oracle canlı sayıdan bunu düşer, yani yalnızca hiçbir
   yerde gösterilmediği halde bellekte tutulan Activity'lere bakar.
2. **Tüm dosyalara erişim.** `grant_runtime_permissions: true` iken API 30+ cihazda kurulumdan sonra
   `appops set <paket> MANAGE_EXTERNAL_STORAGE allow`. İzni beyan etmeyen uygulamada etkisiz, kaldırınca silinir.
3. **STATIC-AND-CODE-012**: sabit mesajlı log çağrısı değer sızdıramaz, atlanır. Sayılan: anahtar/alan adı
   biçimindeki sabit (boşluksuz) ilk kullanımında bir karşılaştırmaya (`equals`, `contains`, `hashCode`, `when`)
   gitmiyorsa; nesne alanı (`iget-object`/`sget-object`); kaynak kimliği yalnızca aynı metot bir görünümün metnini
   okuyorsa (`findViewById(R.id.password).text`; AegisTarget T07 bu yolla bulunur). Log etiketi sayılmaz.
4. **STATIC-AND-CODE-011**: yalnızca sabit olmayan metin (`String`, `CharSequence`, `Object`) birleştirildiğinde;
   sayı birleştirme ve sabitler sayılmaz. Aynı metotta `DatabaseUtils.sqlEscapeString`/`appendEscapedSQLString`
   varsa bulgu yok. `String.format` ve `makeConcatWithConstants` argümanları çözülemediği için temkinli sayılır.
5. **STATIC-AND-004-SENSITIVE**: bütün intent filtreleri yalnızca sistemin giriş eylemlerinden oluşan Activity
   (`APPLICATION_PREFERENCES`, `MANAGE_NETWORK_USAGE`, `QS_TILE_PREFERENCES`, LAUNCHER'sız `MAIN` vb.) adı yüzünden
   hassas sayılmaz; düz STATIC-AND-004 özetinde kalır.
6. **Özel anahtar** kalıbı başlıktan sonra en az 64 karakterlik base64 gövde ister.
7. **Kütüphaneler**: `static.ignore_packages` varsayılanına `org.bouncycastle.`, `org.spongycastle.`,
   `org.apache.commons.` eklendi.
8. **UX-ERRDLG-001** değişmedi: ekranda ham istisna adı göstermek, tetikleyen ağ koşulu (proxy sertifikası reddi,
   kapalı ağ) olsa da kuralın aradığı şeydir. Metin bir ağ/TLS hatasıysa açıklamaya bu bağlam ve
   `extra.network_related` eklenir.
9. **Çevrimiçi turda CA**: `auto` yine `system_store_root`'u seçmez (ADR 0031). A17'nin çevrimiçi yapılandırması onu
   açıkça ister (CI emülatörü root'lu).

## Sonuçlar

- Release APK'yı gerçek (root'suz) cihazda koşan kullanıcı Activity sızıntısı bulgusu almaz, raporda nedenini görür.
  Önceden aldığı bulgu çoğunlukla yanlıştı.
- Statik kurallar hâlâ metot içi: değerin başka metotta kaçışlanması ya da başka metottan log'a gitmesi görülmez.
  AntennaPod'daki 16 SQL birleştirme bulgusu (değerler başka metotta kaçışlanıyor) "belirsiz" kalır.
- `run-as` olmayan emülatörde her bellek örneğinden önce bir `su 0` çağrısı (~30 ms).
- `config.schema.json` değişmedi (yalnızca varsayılan liste ve yorum); `ayarlar.md` yeniden üretildi.
