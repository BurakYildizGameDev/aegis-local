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
[Doküman 5](tdd/5_AegisLocal_Yol_Haritasi_Windows.md)'te (W-Faz 0–14, destek matrisiyle), mimari kararı [ADR 0011](adr/0011-windows-ajan-mimarisi.md)'de.

| Adım | İçerik |
|---|---|
| W0–W2 (Faz 15) | Plan ve destek matrisi; sürücünün ayrı bir süreçte ya da makinede çalışabilmesi (RPC, uzak ajan); motorda Android'e özgü kod kalmadığının denetimi |
| W3–W10 (Faz 16) → v1.1 | Test uygulamaları, Windows sürücüsü, çökme/donma/sızıntı, statik analiz (EXE, DLL, .NET, MSIX, Electron, MSI), Windows'a özgü saldırı yüzeyi, uygulama türleri ve gerçek uygulama turu |
| W11–W14 (Faz 17) → v2.0 | Windows Sandbox ve Hyper-V, kurucuların izole kurulumu, Windows ağ trafiği |

Doküman 5'in başındaki destek matrisi hangi Windows sürümlerinin (10, 11, Server), sürüm türlerinin (Home, Pro…),
mimarilerin (x64, ARM64) ve uygulama türlerinin (Win32, WinForms, WPF, WinUI, Electron, Qt, Java…) hangi seviyede
destekleneceğini ve nerede test edileceğini gösterir.

- Windows sürücüsünün testleri GitHub'ın Windows makinelerinde koşar (`windows-2022`, `windows-2025`,
  `windows-11-arm`): 15 Aralık 2026'daki denemede üçünde de UIA, girdi ve ekran görüntüsü çalıştı.
- GitHub'ın standart makinelerinde iç içe sanallaştırma ve x64 istemci Windows (10/11) yok. Sandbox/Hyper-V testlerinin
  ve istemci Windows doğrulamasının nerede yapılacağı Doküman 5 §0.7'de karar bekliyor.
- Home kullanıcıları için uzak ajan modu: ajan kendi sanal makinelerinde (VirtualBox, VMware) çalışır.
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
