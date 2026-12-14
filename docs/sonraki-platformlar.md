# Android'den sonra: Windows ve iOS

Tarih: 13 Aralık 2026. Android v1.0'dan sonraki sıra ve alınan kararlar. Ayrıntılı görev listesi
[Doküman 3](tdd/3_AegisLocal_Yol_Haritasi_Tam_Proje.md)'te: Windows için Faz 15–17, iOS için Faz 19.

## Kararlar

| Konu | Karar |
|---|---|
| Sıra | Android v1.0 → Windows → iOS |
| iOS uygulamasını derleme | GitHub Actions, macOS makinesi |

## Öneriler ve açık konular

Bunlar henüz karara bağlanmadı; ilgili platforma gelince konuşulacak.

| Konu | Öneri |
|---|---|
| iOS simülatör testleri | Derlemeyle birlikte GitHub Actions'ta; her push'ta değil, PR'da ya da elle başlatınca |
| iOS sürücüsünü geliştirme | Kısa süreliğine bir Mac: ödünç, ikinci el Mac mini ya da kiralık bulut Mac. Mac bulunamazsa yalnızca GitHub ile de yapılabilir, ama daha yavaş ilerler |
| Opsiyonel yerel LLM danışmanı (Faz 18) | Windows ile iOS arasında mı, hiç mi yapılacağı belli değil |

## Windows

| Adım | İçerik |
|---|---|
| Faz 15 | Sürücünün ayrı bir süreçte ya da makinede çalışabilmesi (RPC); motorda Android'e özgü kod kalmadığının denetimi |
| Faz 16 | Windows sürücüsü, çökme ve donma tespiti, EXE/DLL statik analizi, bilinen hatalı test uygulaması (AegisTargetWin) |
| Faz 17 | Test edilen uygulamayı izole çalıştırma (Windows Sandbox ya da Hyper-V), Windows ağ trafiği → v2.0 |

- Geliştirme ve testler geliştirme bilgisayarında yapılır (Windows 11 Pro; Sandbox bu sürümde var).
- Test edilen uygulama son hâlde Sandbox'ta ya da sanal makinede çalışır. İzolasyonsuz mod yalnızca geliştirme
  içindir ve açık onay ister.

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
