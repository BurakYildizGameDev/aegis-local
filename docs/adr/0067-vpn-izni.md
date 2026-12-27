# 0067 — VPN izni her zaman reddedilir

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-27 |
| **Faz** | 24c |
| **İlgili** | ADR 0032, ADR 0066 |

## Bağlam

VPN uygulamaları Android'in VPN izin penceresini açar. Pencere geri tuşunu yok sayar (ADR 0032). Araç onu sistem diyaloğu
saymıyordu: öğelerini okumuyor, geri tuşuna basıyor, sonra uygulamayı yeniden başlatıyordu. 10 dakikalık turda (52073167998)
bu yüzden Intra 36, Yggdrasil 37 kez yeniden başlatıldı; ikisi de yeni ekran göremedi.

## Karar

VPN izin penceresi sistem diyaloğu olarak tanınır ve "İptal" düğmesiyle kapatılır. `permission_dialog_policy` buna
uygulanmaz. Olay kayda `vpn_consent: cancel` olarak yazılır. Düğme okunamazsa hiçbir yere dokunulmaz.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| İzin politikasına bağlamak (%80 izin) | Onay, cihazın bütün trafiğini sınanan uygulamaya verir; ağ yakalamayı da bozar |
| VPN iznini ayarla açılabilir yapmak | İhtiyaç görülmedi; gerekirse sonradan eklenebilir |

## Sonuçlar

- VPN bağlıyken görünen ekranlar gezilmez.
- İptalden sonra pencereyi hemen yeniden açan uygulamada kurtarma merdiveni eskisi gibi çalışır.
