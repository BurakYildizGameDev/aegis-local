# 3. Raporu okumak

Her koşunun dizini (`reports/<paket>_<zaman>/`):

| Dosya | İçerik |
|---|---|
| `report.html` | İnsanlar için rapor: tek dosya, çevrimdışı açılır, dışarıya bağlanmaz |
| `report.json` | Aynı içerik makine için (şema: `docs/schemas/report.schema.json`) |
| `findings.json` | Yalnızca bulgular |
| `events.jsonl` | Koşunun tam zaman çizelgesi; raporların tek kaynağı |
| `evidence/` | Ekran görüntüleri, stack trace'ler, log pencereleri, UI ağaçları |
| `screen_graph.json` | Keşfedilen ekranlar ve geçişler |

Raporu yeniden üretmek (ör. aracı güncelledikten sonra):

```bash
uv run aegis report reports/<koşu dizini>            # html + json
uv run aegis report reports/<koşu dizini> --format html
```

## Bölümler

**Yönetici özeti.** Bulgu sayısı, farklı çökme sayısı, keşfedilen ekranlar ve ekran kapsamı (manifestteki
Activity'lerin kaçı ziyaret edildi). Altındaki renkli çubuk şiddet dağılımını gösterir.

**Sınırlamalar.** Aracın bu koşuda **yapamadıkları**. Örneğin:

- ağ yakalama kapalıysa ağ bulguları aranmamıştır;
- APK debuggable değilse depolama incelenmemiştir;
- koşu boyunca tek ekran görüldüyse uygulamanın gerisi denenmemiştir.

Bu durumlarda "0 bulgu", "sorun yok" anlamına gelmez. Bu bölümü atlamayın.

**Bulgular.** Her kart bir bulgudur (aynı hata tekrar ettiyse `×N`):

- *Şiddet* (kritik → bilgi) ve *güven*. Güven seviyeleri:
  - *doğrulandı*: kanıt kesin, ör. stack trace;
  - *güçlü belirti*;
  - *olası*: sezgisel, ör. bellek trendi.
- **Kural kimliği** (ör. `STAB-CRASH-001`), CWE ve OWASP MASVS eşlemesi. Android ve iOS bulgularında, karşılığı
  varsa OWASP MASWE zayıflık numarası da yazar (ör. `MASWE-0026`); arama kutusu bu numarayla da bulur.
- **Görüldüğü yol:** aynı çökme hem arayüzden hem dışarıdan (dışa açık bileşen, deep link) tetiklendiyse tek
  kartta birleşir; diğer kural `+STAB-CRASH-001` gibi yazılır ve yüksek olan şiddet geçerlidir.
- **Kanıtlar:** bulgu anındaki ve hemen öncesindeki ekran görüntüleri (tıklayınca tam boyut), ham kayıt
  (stack trace, tombstone, ANR), bulgunun ±birkaç saniyelik **log penceresi**, gerekiyorsa UI ağacı ve
  depolama alıntısı.
  - Parolalar ve `secret` değerler bu dosyalarda **maskelidir** (`***REDACTED:…***`, `«…»`).
- **Aksiyon zinciri:** bulgudan hemen önce yapılan aksiyonlar. Hatayı elle tekrar üretmek için en hızlı
  yol budur.
- **Tekrar üretme:** aynı `--seed` ile koşmak aynı aksiyon sırasını üretir. Daha hızlısı, karttaki komut:
  `aegis replay <koşu> --until F-000N`. Uygulamayı sıfırlar, giriş akışını çalıştırır ve yalnızca bu
  bulguya giden aksiyonları oynatır; yeni bir koşu dizini ve raporu yazar ("Replay" bölümü: yeniden
  üretildi mi, hangi adımda saptı).
  - Bu aksiyonlar bulguyu hiç üretmezse, uygulama verisinin son silinmesinden beri yapılan bütün adımlar
    denenir; hata daha önce kaydedilen bir ayara ya da dosyaya bağlı olabilir.
  - Karttaki koşu yolu, raporun üretildiği klasöre göredir. Koşu o klasörün dışındaysa yalnız koşu klasörünün adı
    yazar; komutu onun bir üst klasöründe çalıştırın. Rapor böylece bilgisayarınızdaki tam yolu göstermez.
  - Setup flow'da `${env:...}` sır varsa özgün yapılandırmayı da verin: `--config <dosya>`.
  - Zamanlamaya bağlı hatalar her denemede çıkmayabilir: `--attempts 5` oranı gösterir. Cihaz ya da adb
    hatasıyla yarım kalan denemeler orana katılmaz, ayrıca yazılır.
- **Minimal adımlar:** `aegis minimize <koşu> --finding F-000N` zinciri bulgu hâlâ çıkarken küçültür
  (her deneme bir replay; en çok 30). Sonuç bu rapora "Minimal adımlar" olarak eklenir ve kart
  "küçültüldü" rozeti alır.
- **İki koşuyu karşılaştırma:** `aegis diff <eski> <yeni>` bulguları yeni / kapanan / süren diye ayırır.
  "Kapanan", yeni koşuda görülmedi demektir; iki tam koşuyu karşılaştırın.

Üstteki çubuktan şiddete göre süzebilir, metinle arayabilir, bulguları kategoriye ya da MASVS grubuna
göre gruplayabilirsiniz.

**Stres.** Hangi stres senaryolarının kaç kez çalıştığı ve **gerçekleşen** zamanlamalar. Örneğin hızlı
dokunmada hedef 30 ms ama emülatör 160 ms'de bir dokunabildiyse rapor 160 ms yazar. Hedef tutturulamadıysa
sınırlamalarda da belirtilir.

**Keşif haritası.** Ekranlar ve aralarındaki geçişler. Kalın çerçeve başlangıç ekranıdır; kırmızı kenar
çökme ya da ANR ile ilişkilenen geçiştir.

**Bellek ve CPU.** Koşu boyunca uygulamanın belleği (mavi) ve CPU'su (turuncu). Kesikli çizgiler çökme ve
ANR anlarıdır. Sürekli yükselen bellek bir sızıntı belirtisidir; bunu ayrıca `PERF-MEM-*` bulgusu olarak
da görürsünüz.

## Sık görülen kurallar

| Kural | Anlamı |
|---|---|
| `STAB-CRASH-001` / `-002` | Java/Kotlin çökmesi / native çökme |
| `STAB-CRASH-004` | Uygulama çöktü, çökmeyi kendisi yakalayıp kendi hata ekranını açtı |
| `STAB-ANR-001` | Uygulama yanıt vermiyor (ana thread bloklandı) |
| `STAB-DEATH-001` | Süreç açıklamasız öldü |
| `PERF-MEM-001` / `-002` | Bellek trendi (açılıştan sonraki ilk 2 dk sayılmaz) / kapatılan Activity'ler süreç bitene kadar bellekte kalıyor (koşu sonunda raporlanır) |
| `PRIV-LOG-001` / `-002` | Parola / kullanıcı girdisi sistem loguna yazılıyor |
| `PRIV-STORE-001` / `-002` | Parola / girdi uygulama depolamasında düz metin |
| `INP-LEN-001` | Alan 10.000 karakteri kesmeden kabul ediyor (bilgi) |

Tam liste ve şiddetler: `config/severity_rules.yaml`.

## Uygulama türüne göre ne beklenir

AegisLocal ekranı Android'in erişilebilirlik ağacından (UI ağacı) okur. Ne kadar derin keşif yapılacağı,
uygulamanın bu ağacı ne kadar verdiğine bağlıdır. A-Faz 17'de 60 açık kaynak uygulamada ölçüldü:

| Arayüz | Keşif | Dikkat |
|---|---|---|
| Klasik View'lar, Jetpack Compose | Öğe düzeyinde: düğmeler, alanlar, listeler; form fuzz'ı çalışır | — |
| WebView ağırlıklı | Sayfa erişilebilirlik bilgisi veriyorsa öğe düzeyinde | Sayfanın içindeki form fuzz'ı sınırlı; ağ bulguları için proxy açın |
| Flutter | Flutter'ın erişilebilirlik ağacı üzerinden öğe düzeyinde | Flutter Android'in proxy ayarını yok sayar: ağ kaydı için WireGuard ([Ağ trafiği](06-ag-kaydi.md)) |
| Özel çizim, oyun (canvas, OpenGL) | Ağaç yok: düğmeye benzeyen bölgeler görüntüden bulunup denenir, sonra ızgara üzerinde dokunulur | Form fuzz'ı ve donuk ekran kuralı bu ekranlarda çalışmaz; raporun "Sınırlamalar" bölümü kaç ekranın okunamadığını yazar |

Diğer etkenler:

- **Release APK.** Depolama taraması ve zorunlu GC yalnızca debuggable APK'da (ya da root'lu emülatörde) yapılır.
  Activity sızıntısı (`PERF-MEM-002`) GC zorlanamazsa aranmaz. Bulguda ekranı bellekte tutan sınıf ve alan yazar; bellek
  dökümü alınamadıysa bulgu "olası" kalır.
- **Tanıtım ekranları ve sihirbazlar.** Geri tuşunu bilerek yok sayan ekranlar donuk sayılmaz; keşif "İleri"
  gibi öğelerle ilerler.
- **Başka uygulamanın sistem diyaloğu.** Koşu sırasında başlatıcının ya da başka bir uygulamanın "yanıt vermiyor"
  diyaloğu çıkarsa kapatılır, ama hedef uygulamanın bulgusu sayılmaz.
- **Kütüphane kodu.** Statik kurallar `static.ignore_packages` listesinde olmayan kütüphanelerde de bulgu
  üretebilir; bunların çoğu *olası* güvendedir. Kendi kodunuzla ilgisi yoksa listeye ekleyin
  ([Statik analiz](05-statik-analiz.md)).
