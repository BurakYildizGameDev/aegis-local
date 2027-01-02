<#
.SYNOPSIS
    AegisLocal için Android SDK, emülatör ve standart AVD'leri hazırlar (Windows).

.DESCRIPTION
    1. SDK'yı bulur: ANDROID_HOME → ANDROID_SDK_ROOT → bilinen konumlar (C:\android-sdk,
       %USERPROFILE%\Android\Sdk, %LOCALAPPDATA%\Android\Sdk). Hiçbiri yoksa
       %LOCALAPPDATA%\Android\Sdk'ya cmdline-tools indirir (sha1, Google'ın depo dizininden doğrulanır).
    2. Yalnızca EKSİK paketleri kurar: platform-tools, emulator, platforms;android-37.2, build-tools 36+,
       API 34/30 (+ isteğe bağlı 36) google_apis x86_64 sistem imajları. Kurulumdan sonra her paketin
       diskte olduğunu doğrular (araçların çıkış kodu buna güvenmeye yetmiyor).
       - Yeni cmdline-tools (Android CLI, `android sdk`) varsa: `--no-metrics` ile, paket yolları "/" ile.
       - Yoksa klasik sdkmanager: paket yolları ";" ile.
       Not: Yeni cmdline-tools'ta sdkmanager kullanımdan kalktı; çağrıları `android sdk`'ye yönlendiren
       betik ";" içeren paket adlarını cmd'de böldüğü için burada doğrudan `android.exe` çağrılır.
    3. aegis34 (birincil), aegis30 (en düşük destek), isteğe bağlı aegis36 AVD'lerini avdmanager ile
       oluşturur. VAR OLAN AVD'LERE DOKUNMAZ.
    4. ANDROID_HOME ve PATH'i kullanıcı ortamına ekler (-NoEnv ile atlanır).
    5. emulator -accel-check ile donanım hızlandırmasını raporlar.

    Ayrıntılar: docs/dev-setup-android.md

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\setup-android-sdk.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\setup-android-sdk.ps1 -WithApi36 -AcceptLicenses
#>
[CmdletBinding()]
param(
    [string]$SdkRoot = '',
    [string]$CmdlineToolsBuild = '17093898',
    [string]$BuildTools = '36.1.0',
    [switch]$WithApi36,
    [switch]$SkipAvd,
    [switch]$NoEnv,
    # Klasik sdkmanager lisanslarını etkileşimsiz onayla (CI / otomasyon). Lisans metinlerini
    # okuduğunuzu beyan eder. Yeni Android CLI ayrı lisans adımı istemez.
    [switch]$AcceptLicenses
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest ilerleme çubuğu indirmeyi çok yavaşlatıyor

function Write-Step([string]$Text) { Write-Host "`n==> $Text" -ForegroundColor Cyan }

# ---------------------------------------------------------------- 0. Java
Write-Step 'Java (JDK 17+) kontrolü'
if (-not $env:JAVA_HOME -or -not (Test-Path (Join-Path $env:JAVA_HOME 'bin\java.exe'))) {
    # Android Studio kendi JDK'sını getirir; kuruluysa ayrıca JDK istenmez (yalnız bu betik için ayarlanır).
    $studioJdk = @($env:ProgramFiles, (Join-Path $env:LOCALAPPDATA 'Programs')) | Where-Object { $_ } |
        ForEach-Object { Join-Path $_ 'Android\Android Studio\jbr' } |
        Where-Object { Test-Path (Join-Path $_ 'bin\java.exe') } | Select-Object -First 1
    if (-not $studioJdk) {
        throw ('Java (JDK 17 veya üzeri) bulunamadı. Kurmak için: winget install EclipseAdoptium.Temurin.17.JDK ' +
               '--override "ADDLOCAL=FeatureMain,FeatureJavaHome /passive" ; sonra yeni bir terminal açıp betiği ' +
               'yeniden çalıştırın. Kuruluysa JAVA_HOME ortam değişkeni JDK klasörünü göstermeli.')
    }
    $env:JAVA_HOME = $studioJdk
}
# `java -version` stderr'e yazar; PS 5.1'de yönlendirmek hata kaydı üretir. JDK'nın `release` dosyası daha güvenilir.
$releaseFile = Join-Path $env:JAVA_HOME 'release'
$javaVersion = if (Test-Path $releaseFile) {
    ((Get-Content $releaseFile | Where-Object { $_ -match '^JAVA_VERSION=' }) -replace '^JAVA_VERSION="?([^"]*)"?$', '$1')
} else { '' }
Write-Host "JAVA_HOME = $env:JAVA_HOME  (sürüm: $javaVersion)"
$javaMajor = if ($javaVersion -match '^1\.(\d+)') { [int]$Matches[1] } elseif ($javaVersion -match '^(\d+)') { [int]$Matches[1] } else { 0 }
if ($javaMajor -lt 17) { throw "JDK 17 veya üzeri gerekli; JAVA_HOME'daki sürüm: '$javaVersion'" }

# ---------------------------------------------------------------- 1. SDK'yı bul veya kur
Write-Step 'Android SDK konumu'
if (-not $SdkRoot) {
    $candidates = @($env:ANDROID_HOME, $env:ANDROID_SDK_ROOT, 'C:\android-sdk',
                    (Join-Path $env:USERPROFILE 'Android\Sdk'), (Join-Path $env:LOCALAPPDATA 'Android\Sdk'))
    $SdkRoot = $candidates | Where-Object { $_ -and (Test-Path (Join-Path $_ 'platform-tools\adb.exe')) } | Select-Object -First 1
    if (-not $SdkRoot) { $SdkRoot = Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
}
Write-Host "SDK: $SdkRoot"

function Find-ToolsBin {
    # cmdline-tools\latest önce; yoksa en yüksek sürümlü klasör (ör. cmdline-tools\11.0)
    $root = Join-Path $SdkRoot 'cmdline-tools'
    if (-not (Test-Path $root)) { return $null }
    $latest = Join-Path $root 'latest\bin'
    if (Test-Path (Join-Path $latest 'avdmanager.bat')) { return $latest }
    $dirs = Get-ChildItem $root -Directory | Where-Object { Test-Path (Join-Path $_.FullName 'bin\avdmanager.bat') } |
        Sort-Object { $n = $_.Name -replace '[^\d.]', ''; if ($n -notmatch '^\d+(\.\d+)+$') { $n = "$($n -replace '\D', '').0" -replace '^\.0$', '0.0' }; [version]$n } -Descending
    if ($dirs) { return (Join-Path $dirs[0].FullName 'bin') }
    return $null
}

$toolsBin = Find-ToolsBin
if (-not $toolsBin) {
    Write-Step "cmdline-tools $CmdlineToolsBuild indiriliyor → $SdkRoot"
    $zipName = "commandlinetools-win-${CmdlineToolsBuild}_latest.zip"
    $repoXml = (Invoke-WebRequest -UseBasicParsing 'https://dl.google.com/android/repository/repository2-3.xml').Content
    $pattern = '<checksum type="sha1">([0-9a-f]{40})</checksum>\s*<url>' + [regex]::Escape($zipName) + '</url>'
    $match = [regex]::Match($repoXml, $pattern)
    if (-not $match.Success) { throw "$zipName depo dizininde bulunamadı; -CmdlineToolsBuild ile güncel numarayı verin." }
    $expectedSha1 = $match.Groups[1].Value

    $tmp = Join-Path ([IO.Path]::GetTempPath()) ("aegis-sdk-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    try {
        $zipPath = Join-Path $tmp $zipName
        Invoke-WebRequest -UseBasicParsing "https://dl.google.com/android/repository/$zipName" -OutFile $zipPath
        $actualSha1 = (Get-FileHash -Algorithm SHA1 $zipPath).Hash.ToLower()
        if ($actualSha1 -ne $expectedSha1) { throw "sha1 uyuşmuyor: beklenen $expectedSha1, gelen $actualSha1" }
        Write-Host "sha1 doğrulandı: $actualSha1"
        Expand-Archive -Path $zipPath -DestinationPath $tmp
        $latest = Join-Path $SdkRoot 'cmdline-tools\latest'
        New-Item -ItemType Directory -Path (Split-Path $latest) -Force | Out-Null
        Move-Item -Path (Join-Path $tmp 'cmdline-tools') -Destination $latest
    } finally {
        Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    }
    $toolsBin = Find-ToolsBin
}
Write-Host "cmdline-tools: $toolsBin"
$androidCli = Join-Path $toolsBin 'android.exe'
$useAndroidCli = Test-Path $androidCli
$sdkmanager = Join-Path $toolsBin 'sdkmanager.bat'
$avdmanager = Join-Path $toolsBin 'avdmanager.bat'

# ---------------------------------------------------------------- 2. eksik paketler
# paket yolu (";" biçimi) → kurulu olduğunu gösteren göreli yol
$required = [ordered]@{
    'platform-tools'       = 'platform-tools\adb.exe'
    'emulator'             = 'emulator\emulator.exe'
    'platforms;android-37.2' = 'platforms\android-37.2\android.jar'   # AegisTarget compileSdk 37.2
    'system-images;android-34;google_apis;x86_64' = 'system-images\android-34\google_apis\x86_64\system.img'
    'system-images;android-30;google_apis;x86_64' = 'system-images\android-30\google_apis\x86_64\system.img'
}
if ($WithApi36) { $required['system-images;android-36;google_apis;x86_64'] = 'system-images\android-36\google_apis\x86_64\system.img' }

$hasBuildTools36 = Get-ChildItem (Join-Path $SdkRoot 'build-tools') -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match '^(\d+)\.' -and [int]$Matches[1] -ge 36 }
if (-not $hasBuildTools36) { $required["build-tools;$BuildTools"] = "build-tools\$BuildTools\aapt2.exe" }

$missing = @($required.Keys | Where-Object { -not (Test-Path (Join-Path $SdkRoot $required[$_])) })
if ($missing.Count -eq 0) {
    Write-Step 'Tüm gerekli paketler zaten kurulu'
} else {
    Write-Step "Eksik paketler kuruluyor: $($missing -join ', ')"
    if ($useAndroidCli) {
        $slash = $missing | ForEach-Object { $_ -replace ';', '/' }
        & $androidCli --no-metrics "--sdk=$SdkRoot" sdk install @slash
    } else {
        if ($AcceptLicenses) {
            (1..50 | ForEach-Object { 'y' }) | & $sdkmanager "--sdk_root=$SdkRoot" --licenses | Out-Null
        } else {
            Write-Host 'SDK lisansları — lütfen okuyup onaylayın (y)'
            & $sdkmanager "--sdk_root=$SdkRoot" --licenses
        }
        & $sdkmanager "--sdk_root=$SdkRoot" --install @missing
    }
    $still = @($missing | Where-Object { -not (Test-Path (Join-Path $SdkRoot $required[$_])) })
    if ($still.Count -gt 0) { throw "Kurulumdan sonra hâlâ eksik: $($still -join ', ')" }
}

# ---------------------------------------------------------------- 3. AVD'ler
$env:ANDROID_HOME = $SdkRoot
$env:ANDROID_SDK_ROOT = $SdkRoot
$avdHome = if ($env:ANDROID_AVD_HOME) { $env:ANDROID_AVD_HOME } else { Join-Path $env:USERPROFILE '.android\avd' }

function New-AegisAvd([string]$Name, [string]$Image) {
    $avdDir = Join-Path $avdHome "$Name.avd"
    if (Test-Path $avdDir) {
        Write-Host "$Name zaten var, dokunulmadı ($avdDir)"
        return
    }
    Write-Host "$Name oluşturuluyor ($Image)"
    'no' | & $avdmanager create avd -n $Name -k $Image -d pixel_6
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $avdDir)) { throw "$Name oluşturulamadı." }
    # TDD-2 §3.2 önerilen değerler
    $configIni = Join-Path $avdDir 'config.ini'
    $lines = Get-Content $configIni | Where-Object { $_ -notmatch '^(hw\.ramSize|disk\.dataPartition\.size|hw\.keyboard)\s*=' }
    $lines += 'hw.ramSize=4096', 'disk.dataPartition.size=6G', 'hw.keyboard=yes'
    Set-Content -Path $configIni -Value $lines -Encoding ascii
}

if (-not $SkipAvd) {
    Write-Step "AVD'ler ($avdHome)"
    New-AegisAvd 'aegis34' 'system-images;android-34;google_apis;x86_64'
    New-AegisAvd 'aegis30' 'system-images;android-30;google_apis;x86_64'
    if ($WithApi36) { New-AegisAvd 'aegis36' 'system-images;android-36;google_apis;x86_64' }
}

# ---------------------------------------------------------------- 4. ortam değişkenleri
$pathAdds = @((Join-Path $SdkRoot 'platform-tools'), (Join-Path $SdkRoot 'emulator'), $toolsBin)
if (-not $NoEnv) {
    Write-Step 'Kullanıcı ortam değişkenleri (ANDROID_HOME, PATH)'
    [Environment]::SetEnvironmentVariable('ANDROID_HOME', $SdkRoot, 'User')
    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $parts = @($userPath -split ';' | Where-Object { $_ })
    foreach ($p in $pathAdds) { if ($parts -notcontains $p) { $parts += $p } }
    [Environment]::SetEnvironmentVariable('Path', ($parts -join ';'), 'User')
    Write-Host "ANDROID_HOME=$SdkRoot — yeni terminallerde geçerli olur."
}
$env:Path = ($pathAdds -join ';') + ';' + $env:Path

# ---------------------------------------------------------------- 5. hızlandırma
Write-Step 'Donanım hızlandırma (emulator -accel-check)'
& (Join-Path $SdkRoot 'emulator\emulator.exe') -accel-check
Write-Host @'

WHPX yoksa (yönetici PowerShell):
  Enable-WindowsOptionalFeature -Online -FeatureName HypervisorPlatform -All
ve yeniden başlatın. AEHD alternatifi yalnızca Hyper-V kapalıyken çalışır.
'@

Write-Step 'Bitti. Doğrulama:'
Write-Host @'
  emulator -avd aegis34 -netdelay none -netspeed full -no-boot-anim
  adb devices
  adb shell getprop ro.build.version.sdk      # 34 beklenir
  cd test-targets\android\AegisTarget; .\gradlew.bat installDebug
'@
