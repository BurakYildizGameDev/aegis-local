# Kullanım belgeleri

Android uygulaması deneyecekseniz sırayla okuyun. Windows uygulaması için doğrudan
[Windows belgesine](12-windows.md) geçin, sonra [raporu okumak](03-raporu-okumak.md) bölümüne bakın.

0. [5 dakikada demo](demo.md) — hazır bir deneme uygulamasıyla ilk rapor.
1. [Kurulum](01-kurulum.md) — Python, Android SDK, emülatör, `aegis doctor`.
2. [İlk koşu](02-ilk-kosu.md) — APK ile ilk rapor, giriş gerektiren uygulamalar, modlar.
3. [Raporu okumak](03-raporu-okumak.md) — `report.html`, kanıtlar, sınırlamalar, tekrar üretme.
4. [Sık sorunlar](04-sik-sorunlar.md) — emülatör, izin diyalogları, siyah ekran görüntüleri, Windows.
5. [Statik analiz](05-statik-analiz.md) — `aegis static`, derinlik, SARIF, kapsam taslağı.
6. [Ağ trafiği](06-ag-kaydi.md) — `--enable-proxy`, HTTPS için CA, release build, WireGuard, `aegis net record`, OpenAPI.
7. [Ağ kaosu ve çevrimdışı oynatma](07-ag-kaosu.md) — `--enable-proxy-chaos`, kendi kurallarınız, `--offline-mock`.
8. [Yetkilendirme testi](08-yetkilendirme.md) — kapsam dosyası, ikinci kullanıcı, `aegis authz`.
9. [CI'da kullanmak](09-ci.md) — çıkış kodları, JUnit, SARIF, bilinen bulguları bastırmak.
10. [Docker ve GitHub Actions](10-docker.md) — kurulum yapmadan başsız koşu, örnek iş akışı.
11. [Uzak ajan](11-uzak-ajan.md) — motor bir makinede, cihaz başka makinede; token, SSH tüneli, güvenlik.
12. [Windows masaüstü sürücüsü](12-windows.md) — yerel Windows uygulamalarını güvenli biçimde denemek.
13. [iOS uygulamaları](13-ios.md) — simülatörde deneme (macOS), hazırlık, sınırlar.

Bütün ayarlar: [ayarlar.md](ayarlar.md).

Hedef: kurulum bittikten sonra 30 dakika içinde ilk raporu almak.

> **Yalnızca kendi uygulamanızı** ya da yazılı test yetkiniz olan uygulamaları test edin. AegisLocal veri
> göndermez; her şey sizin bilgisayarınızda çalışır.
