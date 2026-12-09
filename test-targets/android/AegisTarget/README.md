# AegisTarget (Android)

**Hataları bilerek eklenmiş** küçük bir not uygulaması. AegisLocal'ın her özelliği, bu
uygulamadaki belirli bir hatayı bulabildiğiyle kanıtlanır (TDD-2 §15). Mağazaya gitmez;
yalnızca emülatörde test hedefidir.

> **Durum (A-Faz 0):** boş iskelet — tek Compose ekranı. Ekranlar ve hatalar fazlara göre
> eklenir; takvim aşağıda ve `expected_findings.yaml`'da.

## Derleme ayarları

| Ayar | Değer |
|---|---|
| Paket | `com.aegis.target` |
| `minSdk` / `targetSdk` / `compileSdk` | 26 / 34 / 37.2 (Compose BOM 2026.12 kütüphaneleri 37.1+ istiyor) |
| AGP / Gradle / Kotlin | 9.5.3 / 9.9.3 (wrapper, sha256 sabit) / 2.5.0 |
| UI | Jetpack Compose (BOM 2026.12.00), `testTagsAsResourceId = true`; bazı ekranlar View (A4+) |
| JDK | 17+ (`JAVA_HOME`) |
| Debug source set | `app/src/debug/` — A13'te `network_security_config` (debug-overrides) buraya eklenir |

## Derleme ve kurulum

Önce Android SDK ve emülatör: [docs/dev-setup-android.md](../../../docs/dev-setup-android.md).

```bash
./gradlew installDebug          # Windows: .\gradlew.bat installDebug
adb shell am start -n com.aegis.target/.MainActivity
```

## Hata takvimi (Doküman 4, Ek A)

| Hata | Eklendiği faz | Doğrulandığı faz |
|---|---|---|
| T01 uzun başlık çökmesi | A4 | A5, A7 |
| T02 ANR | A5 | A5 |
| T03 rotate çökmesi | A4 | A5, A8 |
| T04 native abort | A5 | A5, A7 |
| T05 Activity sızıntısı | A5 | A5/A6 |
| Login arkası gizli çökme | A6 | A6 |
| T06 çift POST, T09 düz HTTP login, T12 eksik `items` | A13 | A13, A14 |
| T07 log'a parola, T08 prefs'e parola | A7 | A7 |
| T10 exported NPE, T11 deep link çökmesi | A11 | A12 |
| T13–T15 statik | A11 | A11 |
| T16 süreç ölümü geri yükleme | A8 | A8 |
| T17 IDOR, T18 kimliksiz admin (backend) | A13 | A15 |
