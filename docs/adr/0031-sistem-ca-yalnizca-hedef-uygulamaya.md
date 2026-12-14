# 0031 — Release build'in HTTPS'i: CA yalnızca hedef uygulamaya sistem CA'sı gibi gösterilir

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-13 |
| **Faz** | A-Faz 13 (A13.4) |
| **İlgili** | TDD-2 §7.3; ADR 0014 (iki stratejiyi birleştirir), ADR 0029 |

## Bağlam

ADR 0014 release build için iki yol öngörüyordu: API ≤ 33'te `system_store_root` (`-writable-system`, `adb remount`,
yeniden başlatma) ve API 34+'ta deneysel `apex_inject` (CA deposunu zygote'un ad alanına bağlama). Kod yazmadan önce
aegis30 (API 30) ve aegis34'te (API 34) ölçüldü:

- CA deposunun bellekteki (tmpfs) kopyasını bağlamak iki sürümde de çalışıyor. Sistem bölümüne yazmak,
  `-writable-system` ve yeniden başlatma gerekmiyor.
- Depo yolu değişiyor: API 34'te `/apex/com.android.conscrypt/cacerts`, API 30'da `/system/etc/security/cacerts`.
- Bağlama bütün cihazda görünürse Google servisleri de CA'ya güveniyor. API 30 koşusunda `update.googleapis.com`,
  `youtubei.googleapis.com` gibi adreslerin 18 akışı hedef uygulamanınki sayıldı. ADR 0029 "çözülen HTTPS hedef
  uygulamanındır" der; bu kural ancak CA'ya başka kimse güvenmiyorsa doğrudur.
- `am_proc_start` olayı süreç doğduktan 13–37 ms sonra geliyor; uygulamanın ilk kodu yaklaşık 100 ms'de çalışıyor.
- İzleyiciyi başlatan adb bağlantısı kapanınca cihazdaki süreç ölmüyor.

## Karar

- Tek strateji: `system_store_root`. `apex_inject` yapılandırmadan kaldırıldı; daha önce de "henüz yok" hatası
  veriyordu, yani çalışan bir ayar bozulmuyor.
- CA kopyası yalnızca hedef uygulamanın uid'siyle başlayan süreçlerin ad alanına bağlanır. Zygote, init ve öteki
  uygulamalar değişmez.
- Cihazdaki izleyici `am_proc_start` olayını okur. Süreç zygote'un ad alanından ayrılmadan bağlama yapmaz; yoksa
  zygote'u, dolayısıyla sonraki bütün uygulamaları değiştirirdi.
- Komutlar `su 0` ile çalışır, `adb root` ile değil: kabuk root olunca `am` ve `content` izin denetimlerini atlar ve
  bileşen testleri (ADR 0026, 0028) yanlış sonuç verir.
- Guard'a `ca_mount` girdisi eklendi; bağlama kurulmadan önce diske yazılır. Teardown ve `aegis doctor --restore`
  izleyiciyi kimliğiyle kapatır, bağlamayı kaldırır. Cihaz yeniden başlarsa zaten iz kalmaz.
- Root yoksa koşu, cihazda bir şey değişmeden hata verir ve `debug_overrides`'ı önerir.
- Birincil yol yine `debug_overrides`'tır (ADR 0014).

## Alternatifler

| Seçenek | Neden reddedildi |
|---|---|
| `-writable-system` + `adb remount` | Kalıcı değişiklik, yeniden başlatma ister, API 34'te etkisiz, CA'ya bütün cihaz güvenir |
| Zygote'a bağlama (`apex_inject`) | Öteki uygulamaların trafiği hedef uygulamanınki sayılır |
| Uygulama başladıktan sonra ana süreçten bağlama | Bilgisayar–cihaz gecikmesi ilk istekleri kaçırabilir |

## Sonuçlar

- Release build'in HTTPS'i uygulamaya dokunmadan görülür; `NET-TLS-001` çıkmaz. API 30, 34 ve 36 emülatörlerinde
  cihaz testiyle doğrulandı.
- Kendi CA listesini kullanan ya da sertifika sabitleyen uygulamalarda işe yaramaz; `NET-TLS-001` yine çıkar.
- `isolatedProcess` süreçleri başka bir uid ile çalışır ve CA'yı görmez.
- Google Play imajlarında ve sıradan telefonlarda kullanılamaz.
