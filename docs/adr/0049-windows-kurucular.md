# ADR 0049 — Windows kurucuları ve ajan paketi (W11)

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-23
- **Faz:** W11 (Doküman 5)

## Bağlam

W-K1 kurucuların ana sistemde hiç çalıştırılmamasını söylüyordu; kurulum Windows Sandbox içinde yapılacaktı. Sandbox
CI'da denenemediği için ertelendi (K-1 kararı, Doküman 5). Tek kullanımlık makinede (CI, sanal makine) ise kurucuyu
doğrudan çalıştırmanın sakıncası yok.

Ölçüm (`51203001233`; `windows-2025`, `windows-11-arm`; AegisTargetWin'in MSI ve MSIX paketleri):

- `msiexec /i … /qn` 2–3 saniyede kurdu, `/x` klasör ve kaldırma kaydı bırakmadı.
- `InstallLocation` boş, `UninstallString` ise `/I` ile kaldırma değil onarma komutu. Kurulan dosyalar ayrıntılı günlüğün
  `SetTargetFolder` ve `FileCopy` satırlarından eksiksiz okunabiliyor.
- Güvenilmeyen imzalı MSIX `0x800B0109` ile reddediliyor; sertifika Güvenilen Kişiler'e eklenince 3–4 saniyede kuruluyor.

## Karar

1. **Ayrı onay:** kurucu yalnız `--allow-install` ile çalışır; `--allow-unisolated` yetmez. Uzak koşuda izni ajanı başlatan
   verir, motor veremez. W-K1 bayraksız durumda aynen geçerlidir.
2. **Kullanıcının kurulumuna dokunulmaz:** aynı ürün ya da aynı `UpgradeCode`'lu bir ürün kuruluysa koşu başlamaz.
3. **Kaldırma:** yalnız koşunun kurduğu paket, koşu sonunda ya da kurulum yarıda kalınca kaldırılır.
4. **Başlatma:** MSI'da kurulan tek `.exe` (`createdump.exe` sayılmaz) ya da `--app-id` ile seçilen; MSIX'te AUMID.
5. **Sertifika deposu değişmez:** güvenilmeyen imza açıklamalı hatayla biter.
6. **Ajan paketi:** gömülü CPython (SHA-256 sabit) ve `uv.lock`'taki tekerlekler; hedef makinede Python gerekmez.

7. **Kısayol:** `.lnk` ve App Paths adı `.exe`'ye çözülür, süreci araç başlatır; kabuk başlatsaydı süreç kimliği alınamazdı.

## Sonuçlar

- Files 4.4 (WinUI 3, MSIX) gerçek turda (`51215055223`): 680 aksiyon, 29 pencere, çökme ve yabancı hedef yok.
  `PERF-MEM-001` bulgusu (~73 MB/dk) uygulamada sızıntı kanıtı değil: keşif sürekli yeni sekme açtı ve kapatmadı.

- Araç zorla öldürülürse uygulama kurulu kalır. Paket kaydı (`kurulum/paket.json`) kurulumdan önce yazılır; sonraki koşu
  uyarıp durur, `aegis doctor --restore` paketi kaldırır.
- Kurucu `.exe` (setup) dosyaları desteklenmez: ortak bir sessiz kurulum ve kaldırma arayüzleri yok.
- `replay` ve `minimize` kurucu çalıştırmaz.
