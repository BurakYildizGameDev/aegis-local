<#
.SYNOPSIS
    AegisTargetNative C/Win32 test uygulamasını MSVC ile derler (PowerShell 5.1 uyumlu).

.PARAMETER Arch
    Hedef mimari: x86, x64 (varsayılan) veya arm64.

.PARAMETER Variant
    Derleme türü: secure (varsayılan, WN02 negatif kontrolü) veya insecure (WN02).

.EXAMPLE
    powershell -File test-targets/windows/AegisTargetNative/build.ps1 -Arch x64 -Variant secure
.EXAMPLE
    powershell -File test-targets/windows/AegisTargetNative/build.ps1 -Arch x64 -Variant insecure
#>
[CmdletBinding()]
param(
    [ValidateSet('x86', 'x64', 'arm64')]
    [string]$Arch = 'x64',

    [ValidateSet('secure', 'insecure')]
    [string]$Variant = 'secure'
)

$ErrorActionPreference = 'Stop'

# 1. vswhere.exe ile Visual Studio kurulumunu bul
$progFilesX86 = ${env:ProgramFiles(x86)}
if (-not $progFilesX86) {
    $progFilesX86 = $env:ProgramFiles
}
$vswhere = Join-Path $progFilesX86 'Microsoft Visual Studio\Installer\vswhere.exe'
if (-not (Test-Path -LiteralPath $vswhere)) {
    throw "vswhere.exe bulunamadi: $vswhere"
}

$vsPath = (& $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath) |
    Where-Object { $_ -and $_.Trim() } |
    Select-Object -First 1

if (-not $vsPath -and $Arch -eq 'arm64') {
    $vsPath = (& $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.ARM64 -property installationPath) |
        Where-Object { $_ -and $_.Trim() } |
        Select-Object -First 1
}

if (-not $vsPath) {
    throw 'Gerekli MSVC araclarini iceren bir Visual Studio kurulumu bulunamadi.'
}

$vcvarsall = Join-Path $vsPath 'VC\Auxiliary\Build\vcvarsall.bat'
if (-not (Test-Path -LiteralPath $vcvarsall)) {
    throw "vcvarsall.bat bulunamadi: $vcvarsall"
}

# 2. vcvarsall.bat ortam degiskenlerini PowerShell surecine aktar
$vcvarsTarget = switch ($Arch) {
    'x86'   { 'x86' }
    'x64'   { 'x64' }
    'arm64' { 'x64_arm64' }
}

$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = 'cmd.exe'
$psi.Arguments = '/d /s /c ""{0}" {1} >nul && set"' -f $vcvarsall, $vcvarsTarget
$psi.UseShellExecute = $false
$psi.RedirectStandardOutput = $true
$psi.CreateNoWindow = $true

$proc = [System.Diagnostics.Process]::Start($psi)
$envOutput = $proc.StandardOutput.ReadToEnd()
$proc.WaitForExit()
if ($proc.ExitCode -ne 0) {
    exit $proc.ExitCode
}

foreach ($line in ($envOutput -split "`r?`n")) {
    if ($line -match '^([^=]+)=(.*)$') {
        [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], 'Process')
    }
}

# 3. Cikti dizinini ve derleme/baglama bayraklarini hazirla
$sourceFile = Join-Path $PSScriptRoot 'main.c'
$outDir = Join-Path $PSScriptRoot ("out\{0}\{1}" -f $Arch, $Variant)
New-Item -ItemType Directory -Path $outDir -Force | Out-Null

$objPath = Join-Path $outDir 'main.obj'
$exePath = Join-Path $outDir 'AegisTargetNative.exe'

$clFlags = @('/nologo', '/W4', '/O2')
$linkFlags = @()

if ($Variant -eq 'secure') {
    $clFlags += @('/GS', '/guard:cf')
    $linkFlags += @('/DYNAMICBASE', '/NXCOMPAT', '/GUARD:CF')
    if ($Arch -eq 'x64' -or $Arch -eq 'arm64') {
        $linkFlags += '/HIGHENTROPYVA'
    }
} else {
    $clFlags += '/GS-'
    if ($Arch -eq 'arm64') {
        # ARM64'te ASLR ve DEP kapatilamaz: baglayici /DYNAMICBASE:NO ve /FIXED'i desteklemez, Windows on ARM da
        # /NXCOMPAT:NO ile baglanmis ARM64 programi calistirmaz (windows-11-arm, 49651962645). Yalnizca /GS- ve CFG yok.
    } else {
        $linkFlags += @('/DYNAMICBASE:NO', '/NXCOMPAT:NO', '/FIXED')
        # 64 bit baglayici High Entropy VA'yi varsayilan acar; guvensiz derlemede kapali olmali.
        if ($Arch -eq 'x64') { $linkFlags += '/HIGHENTROPYVA:NO' }
    }
}

$clArgs = $clFlags + @(
    '/DUNICODE',
    '/D_UNICODE',
    "/Fo$objPath",
    "/Fe$exePath",
    $sourceFile,
    '/link'
) + $linkFlags + @('/SUBSYSTEM:WINDOWS', 'user32.lib')

Write-Host "Derleniyor ($Arch / $Variant) -> $exePath"
& cl.exe @clArgs
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

# 4. PE DLL characteristics satirlarini CI gunlugu icin yazdir
$dumpOut = & dumpbin.exe /headers $exePath
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

Write-Host "DLL characteristics ($Arch / $Variant):"
$inDllChars = $false
foreach ($line in $dumpOut) {
    if ($line -match 'DLL characteristics') {
        $inDllChars = $true
        Write-Host $line
        continue
    }
    if ($inDllChars) {
        if ($line -match '^\s{10,}\S' -and $line -notmatch '^\s+[0-9A-Fa-f]+\s') {
            Write-Host $line
        } else {
            $inDllChars = $false
        }
    }
}
