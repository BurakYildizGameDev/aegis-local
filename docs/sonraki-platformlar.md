# Android'den sonra: Windows ve iOS

Tarih: 13 Aralık 2026. Android v1.0'dan sonraki sıra ve alınan kararlar. Ayrıntılı görev listesi
[Doküman 3](tdd/3_AegisLocal_Yol_Haritasi_Tam_Proje.md)'te: Windows için Faz 15–17, iOS için Faz 19.

## Kararlar

| Konu | Karar |
|---|---|
| Sıra | Android v1.0 (yayımlandı: v1.0.0) → Windows → iOS |
| iOS uygulamasını derleme | GitHub Actions, macOS makinesi |

## Öneriler ve açık konular

Bunlar henüz karara bağlanmadı; ilgili platforma gelince konuşulacak.

| Konu | Öneri |
|---|---|
| iOS simülatör testleri | Derlemeyle birlikte GitHub Actions'ta; her push'ta değil, PR'da ya da elle başlatınca |
| iOS sürücüsünü geliştirme | Kısa süreliğine bir Mac: ödünç, ikinci el Mac mini ya da kiralık bulut Mac. Mac bulunamazsa yalnızca GitHub ile de yapılabilir, ama daha yavaş ilerler |
| Opsiyonel yerel LLM danışmanı (Faz 18) | Windows ile iOS arasında mı, hiç mi yapılacağı belli değil |

## Windows

Android v1.0.0 15 Aralık 2026'da yayımlandı; sıradaki platform Windows. Ayrıntılı plan
[Doküman 5](tdd/5_AegisLocal_Yol_Haritasi_Windows.md)'te (W-Faz 0–12), mimari kararı [ADR 0011](adr/0011-windows-ajan-mimarisi.md)'de.

| Adım | İçerik |
|---|---|
| W0–W2 (Faz 15) | Plan; sürücünün ayrı bir süreçte ya da makinede çalışabilmesi (RPC); motorda Android'e özgü kod kalmadığının denetimi |
| W3–W8 (Faz 16) → v1.1 | AegisTargetWin, Windows sürücüsü, çökme/donma/sızıntı, EXE/DLL statik analizi; izolasyonsuz |
| W9–W12 (Faz 17) → v2.0 | Windows Sandbox ve Hyper-V ajanı, Windows ağ trafiği |

- Windows sürücüsünün testleri GitHub'ın Windows makinelerinde koşar: 15 Aralık 2026'daki denemede UIA, fare/klavye
  girdisi ve ekran görüntüsü orada çalıştı.
- GitHub'ın standart makinelerinde iç içe sanallaştırma yok. Sandbox ve Hyper-V testlerinin nerede koşacağı W9'da
  kararlaştırılacak (Doküman 5 §0.5).
- Test edilen uygulama son hâlde Sandbox'ta ya da sanal makinede çalışır. İzolasyonsuz mod geliştirme ve CI içindir ve
  açık onay ister.

## iOS

| Adım | Mac gerekir mi? |
|---|---|
| IPA statik analizi (Faz 19a) | Hayır, Windows ve Linux'ta çalışır. iOS'a bununla başlanması öneriliyor |
| Uygulamayı simülatör için derleme | Evet → GitHub Actions |
| Simülatörde otomatik testler ve kısa koşular | Evet → GitHub Actions |
| Sürücüyü yazma ve hata ayıklama (Faz 19b) | Evet → GitHub'da her deneme push ve bekleme ister; yerel ya da kiralık Mac daha uygun |

- Yalnızca simülatör desteklenecek. Gerçek iPhone planda yok; telefon için derlenmiş IPA simülatörde çalışmaz.

### GitHub Actions maliyeti

Depo 14 Aralık 2026'da herkese açıldı. Herkese açık depolarda
[standart makineler ücretsiz](https://docs.github.com/en/billing/concepts/product-billing/github-actions), macOS da
dahil; iOS'a başlarken yeniden kontrol edilmeli. Depo yeniden gizli yapılırsa macOS dakikaları plan kotasından harcanır.

Tek bir iş [en fazla 6 saat](https://docs.github.com/en/actions/reference/limits) sürebilir.
