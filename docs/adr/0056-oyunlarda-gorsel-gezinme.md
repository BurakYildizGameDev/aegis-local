# 0056 — Oyunlarda ve ağaçsız ekranlarda görüntüyle gezinme

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-24 |
| **Faz** | 22a |
| **İlgili** | TDD-1 §7.3 (`coordinate_grid`), ADR 0047 (kör mod) |

## Bağlam

Oyunlar düğmelerini sisteme bildirmez; araç ekranı 8×4 ızgaraya bölüp hücrelere rastgele dokunuyordu. Puzzles'ın
dört gerçek uygulama koşusunda (51515118916, 51515919562) üç sorun ölçüldü:

- Ağaç oyun ekranında 6-8 küçük düğme veriyordu (Game, Type, Undo…). Her biri ekranın %1'inden küçük olduğu için ekran
  "ağaçsız" sayılıyor, düğmeler kullanılmıyordu.
- Ekran kimliği görüntünün hash'iydi. Tahtadaki her hamle yeni ekran oldu (koşu başına 81-148) ve ızgara her seferinde
  baştan denendi; 4-12 oyun açıldığı hâlde aksiyonların %38-80'i tek oyunun tahtasına gitti.
- "Dokunuş etki etti mi" denetimi görüntüye bakmıyordu: oyundaki her dokunuş etkisiz sayılıyordu.

## Karar

1. **Bölgeler.** Görüntüdeki kenarlardan düğme yüzü, yazı, simge ve tahta karesi bulunur (`engine/visual_regions.py`).
   Yalnız Pillow kullanılır; 1080×2400 ekranda kimlikle birlikte 0,06 sn sürer (geliştirme makinesi).
2. **Kimlik.** Ekran, aynı penceredeki bilinen ekranlarla bölge yerleşimine göre karşılaştırılır; bölgelerin en az %70'i
   ortaksa aynı ekrandır. Karşılaştırma ekranın ilk görülen hâliyle yapılır. Az bölgeli ekranda görüntü hash'i kullanılır.
   Yeni görünen ekrana en çok iki kez daha bakılır: geçiş animasyonuysa oturmuş hâli, hareketli görüntüyse (kamera, oyun
   sahnesi) yalnız yerinde duran bölgeler kullanılır. İlk turda (51631353514) F-Droid'in canlı kamera ekranı hep yeni
   sanıldı ve koşu başına 48-53 aksiyon aldı.
3. **Dokunma sırası.** Önce ağacın verdiği düğmeler ve bölgeler, hepsi bir kez denenince geri tuşu, sonra bölgesiz ızgara
   hücreleri. Bir pencerede art arda en çok 16 karar verilir, sonra geri dönülür; yeni ekran çıkarmayan ziyaretin ardından
   hak yarıya iner (en az 6). İkinci turda (51639354222) bu sınır yokken kamera ekranı 63, bir sudoku tahtası 190 aksiyon
   aldı. Tehlikeli sayılan düğmeye ("Çıkış", "Sil") ağaçsız ekranda dokunulmaz.
4. **Etki.** Bölgeler görüntünün parmak izini taşır (durum çubuğu hariç); görüntü değiştiyse dokunuş etkilidir.
5. **Dürüstlük.** Bölgeler ağaç öğesi sayılmaz: `element_count` değişmez, sayıları `visual_regions` alanına yazılır. Ekran
   raporda "ağaçsız" kalır. Bölge bulgu üretmez.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| OCR (Tesseract, RapidOCR) | Ek kurulum ya da büyük model; önce bağımlılıksız yolun yettiği yer ölçülecek |
| OpenCV | Büyük bağımlılık; gereken işlem Pillow ile yapılabiliyor |
| Yerel görüntü modeli | Yavaş ve ekran başına saniyeler; Faz 18'in konusu |

## Sonuçlar

- Görüntüden bulunan düğmenin adı bilinmez: "satın al" ya da "sil" düğmesine dokunulabilir. Koşular emülatörde yapılır.
- Yeni ekranda bir ya da iki ek ekran görüntüsü alınır. Bütünü hareketli sahnede ekranlar birbirinden ayırt edilmez.
- Windows'ta görüntü ile pencere koordinatının eşlenmesi ayrı iştir; orada bölge aranmaz, ızgara sürer.
- Ağaçsız ekranların `img:` kimlikleri önceki sürümden farklıdır.
