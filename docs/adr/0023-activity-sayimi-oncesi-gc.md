# 0023 — Activity sızıntısı ölçümünden önce zorunlu GC

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi; GC'siz kural ve run-as dışı GC ADR 0038 ile değişti |
| **Tarih** | 2026-12-11 |
| **Faz** | A-Faz 9 (v0.1 kabulü) |
| **İlgili** | TDD-2 §6.9 (telemetri), TDD-1 §10 (oracle'lar); ADR 0022 |

## Bağlam

PERF-MEM-002, aynı pencereye dönüldükçe `dumpsys meminfo` "Activities" sayısının artmasına bakıyor.
Bu sayı canlı Activity nesnelerini sayar; kapatılmış ama henüz toplanmamış Activity'ler de içindedir.
A9 kabulünde (aggressive, 5 dk) sızıntılı AegisTarget'ta ana ekrandaki örnekler 3 → 6 → 5 gibi
oynadı ve oracle'ın "art arda üç kesin artış" kuralı T05'i seed 41/42'de kaçırdı. Aynı tohum bir
önceki turda bulmuştu: sonuç cihaz zamanlamasına bağlıydı.

Emülatörde (API 34) ölçüldü:

- Sızıntısız gezinmeden (3× Heavy + Settings) sonra ham sayı 3, `run-as <paket> kill -10 <pid>`
  sonrası 1.
- Sızıntılı ekrana her ziyaretten sonra GC'li sayı tam olarak bir artıyor: 2 → 3 → 4.
- Sinyal ~30 ms'de gönderiliyor; `dumpsys meminfo` zaten ~1 sn sürdüğünden ek bekleme gerekmiyor
  (0, 100, 300 ms aynı sonucu verdi).

ART, SIGUSR1 alınca GC çalıştırır. Kabuktan uygulama sürecine sinyal göndermek ancak uygulamanın
kullanıcısıyla, yani `run-as` ile (yalnızca debuggable APK) mümkün.

## Karar

- `platform.android.telemetry.gc_before_meminfo: auto | true | false` (varsayılan `auto` = debuggable
  ise açık) ve `gc_settle_ms` (varsayılan 100). Sürücü her bellek örneğinden önce
  `run-as <paket> kill -10 <pid>` gönderir; başarılıysa `metrics.gc_forced = 1`.
- `fd_metrics` artık gerçekten okunuyor (önceden yalnızca debuggable bakılıyordu); ikisi de `run-as`
  gerektirdiği için `true` debuggable olmayan APK'da etkisizdir.
- Oracle: `gc_forced` örneklerde sayı kesindir. O pencerede sayı hiç düşmeden (eşitlik serbest) en az
  `ACTIVITY_MIN_GROWTH` (2) artmışsa bulgu üretilir; düşüş seriyi yeniden başlatır, süreç değişimi
  sıfırlar. GC'siz örneklerde eski kural (art arda 3 kesin artış) aynen kalır.

## Sonuçlar

- Sızıntı, araya sızıntısız ziyaretler girse de bulunur; ham sayıdaki gürültü yanlış pozitif üretmez
  (düşüş seriyi bozar).
- Ölçüm GC'den sonra yapıldığı için PSS de daha az salınır; PERF-MEM-001 eğimi biraz düşebilir.
- Her örnekte bir GC: uygulamanın kendi zamanlamasına küçük bir müdahale. Release APK'da (run-as yok)
  davranış değişmez; orada eski, gürültülü kural geçerli. Bu sınırlama raporda ayrıca yazılmıyor.
- `config.schema.json` yeniden üretildi (iki yeni isteğe bağlı alan).
