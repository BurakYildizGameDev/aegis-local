# ADR 0053 — Parçalı Android paketleri

- **Durum:** Önerildi
- **Tarih:** 2026-12-24
- **Faz:** A18

## Bağlam

Mağazadan gelen uygulamaların çoğu tek APK değildir: temel APK'nın yanında işlemci, dil, ekran yoğunluğu ve özellik
modülü parçaları olur. Araç parça klasörünü kuruyordu ama bütün parçaları birden veriyordu; `.apks` ve `.aab` dosyalarını
tanıyıp reddediyordu.

## Karar

1. **Açma** `core/apk_package.py`'dedir, sürücü ve statik analiz ortak kullanır. Arşivdeki yollar kullanılmaz, her APK kendi
   adıyla geçici bir klasöre yazılır. Klasör süreç bitince silinir.
2. **Parça seçimi** dosya adına değil, her APK'nın manifest'indeki `split` adına ve `minSdk`'ye bakar:
   - Aynı parçanın birden çok sürümünden cihazın çalıştırdığı en yenisi.
   - İşlemci parçalarından modül başına bir tane: cihazın kendi ABI'si, yoksa çalıştırabildiği, o da yoksa ARM (Android 11+
     emülatörleri çevirebilir; uyarı verilir).
   - Dil ve yoğunluk parçalarının hepsi: Android uygun olanı kendi seçer.
   - Özellik modüllerinin hepsi: isteğe bağlı indirilen modülün ekranları da denensin.
3. **`.aab`** bundletool ile evrensel tek APK'ya çevrilir. bundletool araçla dağıtılmaz ve indirilmez: 32 MB'tır ve Java ister.
   Yolu `AEGIS_BUNDLETOOL` ortam değişkeninden ya da PATH'ten alınır. APK, Android Studio'nun hata ayıklama anahtarıyla
   imzalanır; o yoksa `~/.aegis/debug.keystore` bir kez üretilir. Her koşuda yeni anahtar üretilseydi uygulama üzerine
   kurulamazdı.
4. **Statik analiz** temel APK'yı inceler ve bunu sınırlama olarak yazar. `.aab`'de imza kuralları çalışmaz: imzayı araç attı.

## Sonuçlar

- OBB verisi kurulmaz; paket OBB taşıyorsa ön denetim uyarır.
- Şifreli `.apkm` (eski APKMirror biçimi) açılamaz.
- Yapılandırma şeması değişmedi.
