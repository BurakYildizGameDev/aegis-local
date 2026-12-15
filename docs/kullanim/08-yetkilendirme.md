# Yetkilendirme testi

Bir kullanıcı başka bir kullanıcının kaydını açabiliyor mu? Giriş yapmadan veri alınabiliyor mu? Araç, uygulamanın
koşu sırasında gönderdiği istekleri ikinci bir kullanıcının kimliğiyle ve kimliksiz olarak yeniden gönderir.

> **Bu test sunucunuza gerçek istek gönderir.** Yalnızca size ait ya da yazılı test yetkiniz olan sunucularda kullanın;
> canlı ortam yerine deneme ortamını tercih edin.

### Başlamadan önce

- **Yetki yazılı olsun.** Sunucu size ait değilse (müşteri, işveren, üçüncü taraf API) kapsamı ve tarihi belirten yazılı
  izin alın. Kapsam dosyasındaki beyan bir izin değildir; yalnızca neyi bilerek yaptığınızı kaydeder.
- **Yalnızca kendi açtığınız iki test hesabını kullanın.** Gerçek kullanıcıların kayıtlarına bakmayın.
- **`allowed_hosts`'a tam ad yazın.** `*.example.com` gibi geniş desenler paylaşılan ya da canlı sistemleri de kapsayabilir.
- **Sunucuyu işleten kişiye haber verin.** İstekler saldırı gibi görünebilir ve alarm üretebilir.
- Başkasına ait veri gördüyseniz kopyalamayın ve durun; açığı sistemin sahibine bildirin.

Önce [ağ trafiği](06-ag-kaydi.md) sayfasındaki kurulumu yapın.

## 1. Kapsam dosyası

`config/scope.example.yaml` dosyasını `config/scope.yaml` olarak kopyalayıp doldurun. Bu dosya depoya eklenmez.

```yaml
authorization:
  statement: "Bu sistemin sahibiyim."
  owner: "Ad Soyad"
  date: 2026-12-14
network:
  allowed_hosts: ["api.staging.example.com"]
  active_tests:
    authz: true
    allow_mutating_methods: false
    max_requests: 300
    rate_limit_rps: 2
```

Yetki beyanı boşsa, `authz: true` değilse ya da `allowed_hosts` boşsa test başlamaz. Listede olmayan adrese istek gitmez,
yönlendirmeler izlenmez, POST istekleri hiçbir zaman yinelenmez. `allow_mutating_methods: true` PUT, PATCH ve DELETE'i de
dener ve **veriyi değiştirir**.

## 2. İkinci kullanıcı

İkinci bir test hesabı açın ve giriş adımlarını `when: [authz_user_b]` ile ekleyin:

```yaml
setup_flows:
  login_user_b:
    when: [authz_user_b]
    steps:
      - {action: input_text, locator: {resource_id: "email"}, value: "${env:EMAIL_B}"}
      - {action: input_text, locator: {resource_id: "password"}, value: "${env:PASSWORD_B}", secret: true}
      - {action: tap, locator: {resource_id: "login"}}
      - {expect: {element: {resource_id: "home"}, timeout_s: 15}}
authz:
  enabled: true
```

```bash
aegis run --platform android --artifact app-debug.apk --enable-proxy --config ayarlarim.yaml
```

Test, öteki bölümler bitince başlar; `--duration` süresine dahil değildir. Araç uygulama verisini siler, ikinci kullanıcıyla
giriş yapar ve istekleri gönderir. İkinci kullanıcı yoksa yalnızca kimliksiz erişim denenir.

## 3. Sonuçlar

| Kural | Anlamı |
|---|---|
| `AUTHZ-IDOR-001` | İkinci kullanıcı, aracın birinci kullanıcının hesabına yazdığı işaretli değeri okudu (kesin) |
| `AUTHZ-IDOR-002` | İkinci kullanıcı birinci kullanıcınınkiyle neredeyse aynı yanıtı aldı (olası) |
| `AUTHZ-NOAUTH-001` | Aynı veri kimlik bilgisi olmadan da alınıyor |

Rapordaki **Yetkilendirme** tablosu denenen her uç noktayı, kimin hangi durum kodunu aldığını ve kararı gösterir.
"Sonuçsuz", güvenli demek değildir; nedeni yanında yazar (ör. oturum süresi dolmuş). Bütün istek ve yanıtlar maskeli olarak
`network/authz_flows.jsonl` dosyasındadır.

Bir kayıt bilerek herkese açıksa bulgu geçersizdir; araç bunu bilemez.

## Bitmiş bir koşudan denemek

Cihaz gerekmez. Yakalanan token'lar diske yazılmadığı için iki kullanıcının token'ını kapsam dosyasına ortam değişkeniyle
verin:

```yaml
sessions:
  user_a: {headers: {Authorization: "Bearer ${env:AEGIS_TOKEN_A}"}}
  user_b: {headers: {Authorization: "Bearer ${env:AEGIS_TOKEN_B}"}}
```

```bash
aegis authz --run reports/<koşu> --dry-run    # yalnızca plan; hiçbir istek gönderilmez
aegis authz --run reports/<koşu>              # dener; sonuç kendi koşu dizinine yazılır
```

`user_a`, koşuda uygulamaya giren kullanıcı olmalıdır. Uygulama birden çok kimlik başlığı gönderiyorsa (ör. token ve API
anahtarı) hepsini yazın.

## Bilmeniz gerekenler

- Yalnızca uygulamanın koşu sırasında gönderdiği istekler denenir. Daha uzun koşu daha çok uç nokta görür.
- Yönetici ile kullanıcı arasındaki rol ayrımı denenmez.
- Adresinde ya da gövdesinde token bulunan istekler maskeli kaydedildiği için yeniden gönderilemez; raporda sayısı yazar.
