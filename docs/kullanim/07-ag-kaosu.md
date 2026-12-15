# Ağ kaosu ve çevrimdışı oynatma

Önce [ağ trafiği](06-ag-kaydi.md) sayfasındaki kurulumu yapın: aşağıdakiler uygulamanın HTTPS'inin
görülebilmesine dayanır.

## Ağ kaosu

```bash
aegis run --platform android --artifact app-debug.apk --mode standard --enable-proxy-chaos
```

Araç, koşunun son bölümünde (standart modda sürenin %10'u, kısa koşularda en az 60 saniye) sunucunuzun yanıtlarını bilerek bozar: alan siler, tip
değiştirir, gövdeyi keser, 500/429 döndürür, yanıtı geciktirir, bağlantıyı koparır. Sunucunuza giden istekler
değişmez. Bozulma yalnızca bu bölümde yapılır; öteki bölümlerde trafik olduğu gibi geçer.

Bu bölümde uygulama birkaç kez yeniden açılır (açılıştaki istekler de denensin diye) ve koşu boyunca istek
gönderdiği görülen düğmelere yeniden basılır.

| Kural | Anlamı |
|---|---|
| `NET-CHAOS-001` | Bozuk yanıttan sonra uygulama çöktü. Bulguda hangi yanıtın nasıl bozulduğu ve istisna yazar: `chaos.drop_field` → `items` alanı silindi → `JSONException: No value for items` |
| `NET-CHAOS-002` | Bozuk yanıttan sonra yüklenme göstergesi 15 saniye kapanmadı |

Kanıtlarda sunucunun gerçek yanıtı (`chaos.original_body_excerpt`) ve uygulamanın gördüğü yanıt
(`resp_body_excerpt`) aynı dosyada durur. `aegis replay <koşu> --until F-0003` aynı uç noktayı aynı biçimde bozar.

Kısa koşuda az yanıt bozulabilir. Raporda kaç yanıtın bozulduğu yazar; azsa `--duration`'ı uzatın ya da
`run.phase_ratios.net_chaos` oranını artırın. `quick` modunda kaos bölümü yoktur.

### Kendi kurallarınız

`payloads/chaos_rules.yaml` dosyasını kopyalayıp düzenleyin ve `--chaos-rules kurallarim.yaml` ile verin:

```yaml
version: 1
rules:
  - id: benim.odeme_hatasi
    match: {host: "api.example.com", method: POST, path: "/payments*", probability: 0.5}
    effect: {type: status, code: 503, body: '{"error":"maintenance"}'}
```

`effect.type`: `delay` (`ms`), `status` (`code`, `body`, `headers`), `json_mutation` (`op`: `drop_random_field`,
`flip_type`, `null_field`), `truncate_body` (`keep_ratio`), `replace_body` (`body`), `kill_connection`,
`inflate_json_array` (`factor`). Bir isteğe uyan kuralların `probability` toplamı, o isteğin bozulma olasılığıdır.

## Sunucu olmadan test (`--offline-mock`)

Önceki bir koşunun kaydı sunucunun yerine geçebilir:

```bash
aegis run --platform android --artifact app-debug.apk --offline-mock reports/<koşu>/network/flows.mitm
```

Birebir aynı istek kayıtta yoksa en yakın yanıt verilir: önce gövde, sonra sorgu, sonra yoldaki kimlik (`/notes/7` →
`/notes/{id}`) göz ardı edilir. Kayıtta hiç olmayan istek 502 alır. Yapılandırmadan değiştirilebilir:

```yaml
network:
  offline_mock:
    match: path              # body | query | path | template (varsayılan)
    on_missing: passthrough  # passthrough: gerçek sunucuya geçir | 404 | 502 (varsayılan)
```

- Sunucu yanıt vermediği için sunucu hataları (`NET-5XX-*`, `NET-REFL-001`) bu koşuda aranmaz; raporda yazar.
- Kayıt durum tutmaz: yeni eklenen not, listede görünmez.
- İki seçenek birlikte kullanılabilir: `--offline-mock … --enable-proxy-chaos`.
- `flows.mitm` gerçek parola ve token içerir, paylaşmayın.
