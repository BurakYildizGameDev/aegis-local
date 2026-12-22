<#
.SYNOPSIS
    AegisTargetWin ve AegisTargetNative hata sinyallerini UI otomasyonu olmadan dogrular.
    Windows PowerShell 5.1 ve PowerShell 7 ile uyumludur.

.PARAMETER WinDir
    AegisTargetWin derleme klasoru (orn. test-targets/windows/AegisTargetWin/out/win-x64/buggy).

.PARAMETER NativeDir
    AegisTargetNative x64 derleme klasoru (orn. test-targets/windows/AegisTargetNative/out/x64/secure).

.PARAMETER Fixed
    Duzeltilmis AegisTargetWin derlemesi icin tum vakalarin 0 cikis koduyla sonlanmasini denetler.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$WinDir,

    [string]$NativeDir = '',

    [switch]$Fixed
)

$ErrorActionPreference = 'Stop'

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
}

$winExe = Join-Path $WinDir 'AegisTargetWin.exe'
if (-not (Test-Path -LiteralPath $winExe)) {
    throw "AegisTargetWin.exe bulunamadi: $winExe"
}
$winExe = (Resolve-Path -LiteralPath $winExe).Path

$nativeExe = $null
if (-not $Fixed) {
    if ([string]::IsNullOrWhiteSpace($NativeDir)) {
        throw 'Buggy dogrulamasinda -NativeDir parametresi zorunludur.'
    }
    $nativeExeCandidate = Join-Path $NativeDir 'AegisTargetNative.exe'
    if (-not (Test-Path -LiteralPath $nativeExeCandidate)) {
        throw "AegisTargetNative.exe bulunamadi: $nativeExeCandidate"
    }
    $nativeExe = (Resolve-Path -LiteralPath $nativeExeCandidate).Path
}

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$passLabel = "ge$([char]0x00E7)ti"
$failLabel = "kald$([char]0x0131)"

function Clear-AppState {
    $roaming = Join-Path $env:APPDATA 'AegisTargetWin'
    $local = Join-Path $env:LOCALAPPDATA 'AegisTargetWin'
    foreach ($dir in @($roaming, $local)) {
        if (Test-Path -LiteralPath $dir) {
            Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    if (Test-Path -LiteralPath 'HKCU:\Software\AegisTargetWin') {
        Remove-Item -LiteralPath 'HKCU:\Software\AegisTargetWin' -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Invoke-TargetApp {
    param(
        [Parameter(Mandatory = $true)][string]$ExePath,
        [string]$Arguments = '',
        [int]$TimeoutSeconds = 20,
        [switch]$CloseGuiIfRunning
    )

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $ExePath
    $psi.Arguments = $Arguments
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $false

    $proc = [System.Diagnostics.Process]::Start($psi)
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $closeSentAt = $null

    try {
        while (-not $proc.HasExited) {
            if ($sw.Elapsed.TotalSeconds -ge $TimeoutSeconds) {
                try { $proc.Kill() } catch {}
                try { $null = $proc.WaitForExit(3000) } catch {}
                return [pscustomobject]@{
                    TimedOut = $true
                    ExitCode = $null
                }
            }

            if ($CloseGuiIfRunning) {
                try { $proc.Refresh() } catch {}
                if ($proc.MainWindowHandle -ne [IntPtr]::Zero) {
                    if ($null -eq $closeSentAt) {
                        Start-Sleep -Milliseconds 400
                        if (-not $proc.HasExited) {
                            $null = $proc.CloseMainWindow()
                            $closeSentAt = $sw.Elapsed.TotalSeconds
                        }
                    } elseif (($sw.Elapsed.TotalSeconds - $closeSentAt) -ge 2.0) {
                        if (-not $proc.HasExited) {
                            $null = $proc.CloseMainWindow()
                            $closeSentAt = $sw.Elapsed.TotalSeconds
                        }
                    }
                }
            }

            Start-Sleep -Milliseconds 100
        }

        $proc.WaitForExit()
        return [pscustomobject]@{
            TimedOut = $false
            ExitCode = [int]$proc.ExitCode
        }
    } finally {
        $proc.Dispose()
    }
}

function Test-DotNet1026Event {
    param(
        [Parameter(Mandatory = $true)][datetime]$Since,
        [Parameter(Mandatory = $true)][string]$ExpectedText
    )

    $twoMinAgo = (Get-Date).AddMinutes(-2)
    $queryStart = if ($Since -gt $twoMinAgo) { $Since } else { $twoMinAgo }

    for ($attempt = 0; $attempt -lt 10; $attempt++) {
        $events = @()
        try {
            $events = Get-WinEvent -FilterHashtable @{
                LogName      = 'Application'
                ProviderName = '.NET Runtime'
                Id           = 1026
                StartTime    = $queryStart
            } -ErrorAction SilentlyContinue
        } catch {
            $events = @()
        }

        foreach ($ev in $events) {
            $msg = $ev.Message
            if ([string]::IsNullOrEmpty($msg) -and $ev.Properties) {
                $msg = ($ev.Properties | ForEach-Object { $_.Value }) -join "`n"
            }
            if ($msg -and ($msg.IndexOf($ExpectedText, [StringComparison]::OrdinalIgnoreCase) -ge 0)) {
                return $true
            }
        }
        Start-Sleep -Milliseconds 300
    }

    return $false
}

$results = New-Object 'System.Collections.Generic.List[object]'
$tempDir = Join-Path $env:TEMP ('aegis-verify-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tempDir -Force | Out-Null

function Add-Result {
    param(
        [string]$Name,
        [bool]$Passed,
        [string]$Detail = ''
    )
    if (-not $Passed -and $Detail) {
        Write-Warning ("{0} basarisiz: {1}" -f $Name, $Detail)
    }
    $results.Add([pscustomobject]@{
        Name   = $Name
        Passed = $Passed
        Detail = $Detail
    })
}

try {
    # WT10: --register sonra aegisnotes://open/abc
    Clear-AppState
    $reg = Invoke-TargetApp -ExePath $winExe -Arguments '--register' -TimeoutSeconds 20
    if ($reg.TimedOut -or $reg.ExitCode -ne 0) {
        Add-Result -Name 'WT10' -Passed $false -Detail ("--register basarisiz (TimedOut={0}, ExitCode={1})" -f $reg.TimedOut, $reg.ExitCode)
    } else {
        $since = (Get-Date).AddSeconds(-1)
        $res = Invoke-TargetApp -ExePath $winExe -Arguments 'aegisnotes://open/abc' -TimeoutSeconds 20 -CloseGuiIfRunning:$Fixed
        if ($Fixed) {
            $ok = (-not $res.TimedOut) -and ($res.ExitCode -eq 0)
            Add-Result -Name 'WT10' -Passed $ok -Detail ("TimedOut={0}, ExitCode={1}" -f $res.TimedOut, $res.ExitCode)
        } else {
            $hasEvent = Test-DotNet1026Event -Since $since -ExpectedText 'FormatException'
            $ok = (-not $res.TimedOut) -and ($res.ExitCode -ne 0) -and $hasEvent
            Add-Result -Name 'WT10' -Passed $ok -Detail ("TimedOut={0}, ExitCode={1}, Event1026(FormatException)={2}" -f $res.TimedOut, $res.ExitCode, $hasEvent)
        }
    }

    # WT11: bozuk x.aegisnote dosyasi
    Clear-AppState
    $corruptNote = Join-Path $tempDir 'x.aegisnote'
    [System.IO.File]::WriteAllText($corruptNote, '{"Title":"bozuk', $utf8NoBom)
    $since = (Get-Date).AddSeconds(-1)
    $res = Invoke-TargetApp -ExePath $winExe -Arguments ('"{0}"' -f $corruptNote) -TimeoutSeconds 20 -CloseGuiIfRunning:$Fixed
    if ($Fixed) {
        $ok = (-not $res.TimedOut) -and ($res.ExitCode -eq 0)
        Add-Result -Name 'WT11' -Passed $ok -Detail ("TimedOut={0}, ExitCode={1}" -f $res.TimedOut, $res.ExitCode)
    } else {
        $hasEvent = Test-DotNet1026Event -Since $since -ExpectedText 'JsonException'
        $ok = (-not $res.TimedOut) -and ($res.ExitCode -ne 0) -and $hasEvent
        Add-Result -Name 'WT11' -Passed $ok -Detail ("TimedOut={0}, ExitCode={1}, Event1026(JsonException)={2}" -f $res.TimedOut, $res.ExitCode, $hasEvent)
    }

    # WT12: yarim cache.json + ExperimentalCache=true + session.json, iki baslatma
    Clear-AppState
    $localAppDir = Join-Path $env:LOCALAPPDATA 'AegisTargetWin'
    New-Item -ItemType Directory -Path $localAppDir -Force | Out-Null
    [System.IO.File]::WriteAllText((Join-Path $localAppDir 'cache.json'), '[{"id":', $utf8NoBom)
    [System.IO.File]::WriteAllText((Join-Path $localAppDir 'settings.json'), '{"Server":"http://127.0.0.1:8000","ExperimentalCache":true}', $utf8NoBom)
    [System.IO.File]::WriteAllText((Join-Path $localAppDir 'session.json'), '{"email":"demo@aegis.test"}', $utf8NoBom)

    $res1 = Invoke-TargetApp -ExePath $winExe -TimeoutSeconds 20 -CloseGuiIfRunning:$Fixed
    $res2 = Invoke-TargetApp -ExePath $winExe -TimeoutSeconds 20 -CloseGuiIfRunning:$Fixed
    if ($Fixed) {
        $ok = (-not $res1.TimedOut) -and ($res1.ExitCode -eq 0) -and (-not $res2.TimedOut) -and ($res2.ExitCode -eq 0)
        Add-Result -Name 'WT12' -Passed $ok -Detail ("1.(TimedOut={0},ExitCode={1}) 2.(TimedOut={2},ExitCode={3})" -f $res1.TimedOut, $res1.ExitCode, $res2.TimedOut, $res2.ExitCode)
    } else {
        $ok = (-not $res1.TimedOut) -and ($res1.ExitCode -ne 0) -and (-not $res2.TimedOut) -and ($res2.ExitCode -ne 0)
        Add-Result -Name 'WT12' -Passed $ok -Detail ("1.(TimedOut={0},ExitCode={1}) 2.(TimedOut={2},ExitCode={3})" -f $res1.TimedOut, $res1.ExitCode, $res2.TimedOut, $res2.ExitCode)
    }

    # WT01: --crash title
    Clear-AppState
    $since = (Get-Date).AddSeconds(-1)
    $res = Invoke-TargetApp -ExePath $winExe -Arguments '--crash title' -TimeoutSeconds 20
    if ($Fixed) {
        $ok = (-not $res.TimedOut) -and ($res.ExitCode -eq 0)
        Add-Result -Name 'WT01' -Passed $ok -Detail ("TimedOut={0}, ExitCode={1}" -f $res.TimedOut, $res.ExitCode)
    } else {
        $hasEvent = Test-DotNet1026Event -Since $since -ExpectedText 'title too long'
        $ok = (-not $res.TimedOut) -and ($res.ExitCode -ne 0) -and $hasEvent
        Add-Result -Name 'WT01' -Passed $ok -Detail ("TimedOut={0}, ExitCode={1}, Event1026(title too long)={2}" -f $res.TimedOut, $res.ExitCode, $hasEvent)
    }

    if (-not $Fixed) {
        # WN01a: AegisTargetNative --crash stack -> 0xC00000FD (-1073741571)
        # Windows, taşan yığında istisna dağıtımına yer kalmazsa süreci arada bir 0xC0000005 ile bitirir
        # (CI'da yaklaşık 10 koşuda 1). Yalnız bu kodda yeniden denenir; başka her sonuç hemen kalır.
        for ($attempt = 1; $attempt -le 3; $attempt++) {
            $res = Invoke-TargetApp -ExePath $nativeExe -Arguments '--crash stack' -TimeoutSeconds 20
            if ($res.TimedOut -or $res.ExitCode -ne -1073741819) { break }
            Write-Warning "WN01a: deneme $attempt 0xC0000005 ile bitti"
        }
        $ok = (-not $res.TimedOut) -and ($res.ExitCode -eq -1073741571)
        Add-Result -Name 'WN01a' -Passed $ok -Detail ("TimedOut={0}, ExitCode={1}" -f $res.TimedOut, $res.ExitCode)

        # WN01b: AegisTargetNative --crash buffer -> 0xC0000409 (-1073740791)
        $res = Invoke-TargetApp -ExePath $nativeExe -Arguments '--crash buffer' -TimeoutSeconds 20
        $ok = (-not $res.TimedOut) -and ($res.ExitCode -eq -1073740791)
        Add-Result -Name 'WN01b' -Passed $ok -Detail ("TimedOut={0}, ExitCode={1}" -f $res.TimedOut, $res.ExitCode)
    }
} finally {
    try {
        $null = Invoke-TargetApp -ExePath $winExe -Arguments '--unregister' -TimeoutSeconds 10
    } catch {
    }
    Clear-AppState
    if (Test-Path -LiteralPath $tempDir) {
        Remove-Item -LiteralPath $tempDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-Output ''
$anyFailed = $false
foreach ($r in $results) {
    $statusText = if ($r.Passed) { $passLabel } else { $anyFailed = $true; $failLabel }
    Write-Output ("{0}: {1}" -f $r.Name, $statusText)
}

if ($anyFailed) {
    exit 1
}
exit 0
