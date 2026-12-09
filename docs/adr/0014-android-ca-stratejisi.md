# 0014 — Android CA stratejisi: debug-overrides birincil

| Alan | Değer |
|---|---|
| **Durum** | Kabul edildi |
| **Tarih** | 2026-12-09 |
| **Faz** | A-Faz 0 (uygulama: A13) |
| **İlgili** | TDD-2 §7; risk A1, A10 |

## Bağlam

HTTPS trafiğini mitmproxy ile görmek için uygulamanın proxy CA'sına güvenmesi gerekir:

1. Android 7+ (API 24) uygulamaları, aksini `network_security_config` ile söylemedikçe
   kullanıcı CA'larına güvenmez.
2. Android 14+ (API 34) sistem CA'larını güncellenebilir Conscrypt APEX modülünden
   (`/apex/com.android.conscrypt/cacerts`) okur; `/apex` değiştirilemez. Eski "root + sistem
   deposuna kopyala" yöntemi çalışmaz. Zygote ve uygulama süreçlerinin mount namespace'ine
   `nsenter` ile bind-mount yapmak gerekir (HTTP Toolkit yöntemi). Bu yöntemin API 35
   emülatörlerinde çalıştığı topluluk kaynaklarıyla doğrulanmıştır; API 36 için
   doğrulanmış bir kaynak bulunamadı (2026-12).
3. Hedef kullanıcı kendi uygulamasını test eder ve debug build'ine erişebilir (TDD-1 §2.3
   Varsayım A).

## Karar

- **Birincil:** `debug_overrides`. Kullanıcının debug source set'ine, yalnızca
  `android:debuggable=true` iken etkin olan bir `network_security_config` eklenir; CA
  uygulamaya gömülür (`@raw/aegis_debug_ca`, cihazda kurulum gerekmez) veya kullanıcı
  deposundan okunur. `aegis cert export --format android-res` bu dosyaları üretir.
- **İkincil:** `system_store_root` — API ≤ 33, Google APIs imajı (Play değil), `-writable-system`.
- **Deneysel:** `apex_inject` — API 34+, root; açık bayrak ve uyarıyla.
- `none`: yalnızca düz HTTP ve TLS hata sinyalleri.
- Yakalamanın çalıştığı çalışma zamanında doğrulanır (TDD-2 §7.4); başarısızsa
  `NET-TLS-001` + `limitations`.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Varsayılan olarak `apex_inject` | Root gerektirir, Android sürümleri arasında kararsız, API 36'da doğrulanmamış |
| Sertifika sabitleme atlatma (Frida vb.) | Kapsam dışı (TDD-2 §2.2): araç kendi uygulamanı test etmek içindir |
| Yalnızca kullanıcı CA'sı (`src="user"`) | Android 11+ elle kurulum ister; gömülü CA daha otomatik |

## Sonuçlar

- AegisTarget'ın `debug` source set'i A0'dan itibaren ayrıdır; CA dosyası A13'te eklenir.
- Release build'de HTTPS içeriği genellikle görülemez; rapor bunu açıkça söyler.
- Release `network_security_config`'inde `base-config` içinde `src="user"` bulunması
  statik analizde `STATIC-AND-NSC-002` (HIGH) olarak raporlanır.
