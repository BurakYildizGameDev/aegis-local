<#
.SYNOPSIS
    AegisTargetWin buggy derlemesinden imzali MSIX ve kullanici basina MSI kurucu paketlerini olusturur.
    Windows PowerShell 5.1 ve PowerShell 7 ile uyumludur.

.PARAMETER Rid
    Hedef calisma ortami kimligi: win-x64 (varsayilan) veya win-arm64.
#>
[CmdletBinding()]
param(
    [ValidateSet('win-x64', 'win-arm64')]
    [string]$Rid = 'win-x64'
)

$ErrorActionPreference = 'Stop'

$outRidDir = Join-Path $PSScriptRoot ("out\{0}" -f $Rid)
$buggyDir = Join-Path $outRidDir 'buggy'
$exePath = Join-Path $buggyDir 'AegisTargetWin.exe'
if (-not (Test-Path -LiteralPath $exePath)) {
    throw "Buggy derleme bulunamadi: $exePath. Once build.ps1 -Rid $Rid -Variant buggy calistirin."
}

$manifestTemplate = Join-Path $PSScriptRoot 'AppxManifest.xml'
$wxsPath = Join-Path $PSScriptRoot 'AegisTargetWin.wxs'
if (-not (Test-Path -LiteralPath $manifestTemplate)) {
    throw "AppxManifest.xml bulunamadi: $manifestTemplate"
}
if (-not (Test-Path -LiteralPath $wxsPath)) {
    throw "AegisTargetWin.wxs bulunamadi: $wxsPath"
}

function Find-WindowsSdkTool {
    param([Parameter(Mandatory = $true)][string]$ToolName)

    $candidateDirs = New-Object 'System.Collections.Generic.List[string]'
    $progFilesX86 = ${env:ProgramFiles(x86)}
    if (-not $progFilesX86) {
        $progFilesX86 = $env:ProgramFiles
    }

    $kitsBin = Join-Path $progFilesX86 'Windows Kits\10\bin'
    if (Test-Path -LiteralPath $kitsBin) {
        $verDirs = Get-ChildItem -LiteralPath $kitsBin -Directory |
            Where-Object { $_.Name -match '^\d+\.\d+\.\d+\.\d+$' } |
            Sort-Object { [version]$_.Name } -Descending
        foreach ($vd in $verDirs) {
            $candidateDirs.Add((Join-Path $vd.FullName 'x64'))
            $candidateDirs.Add((Join-Path $vd.FullName 'x86'))
        }
        $candidateDirs.Add((Join-Path $kitsBin 'x64'))
        $candidateDirs.Add((Join-Path $kitsBin 'x86'))
    }

    if ($env:WindowsSdkDir) {
        $sdkBin = Join-Path $env:WindowsSdkDir 'bin'
        if (Test-Path -LiteralPath $sdkBin) {
            $candidateDirs.Add((Join-Path $sdkBin 'x64'))
        }
    }

    $vswhere = Join-Path $progFilesX86 'Microsoft Visual Studio\Installer\vswhere.exe'
    if (Test-Path -LiteralPath $vswhere) {
        $vsRoot = (& $vswhere -latest -products * -property installationPath) |
            Where-Object { $_ -and $_.Trim() } |
            Select-Object -First 1
        if ($vsRoot) {
            $candidateDirs.Add((Join-Path $vsRoot 'SDK\ScopeCppSDK\vc15\SDK\bin'))
        }
    }

    foreach ($dir in $candidateDirs) {
        $toolPath = Join-Path $dir $ToolName
        if (Test-Path -LiteralPath $toolPath) {
            return $toolPath
        }
    }

    $cmd = Get-Command $ToolName -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }

    throw "Windows SDK araci bulunamadi: $ToolName"
}

function Find-WixTool {
    $cmd = Get-Command 'wix' -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    $globalTool = Join-Path $env:USERPROFILE '.dotnet\tools\wix.exe'
    if (Test-Path -LiteralPath $globalTool) {
        return $globalTool
    }
    throw "WiX araci bulunamadi. 'dotnet tool install --global wix' komutu ile kurun."
}

function Get-UInt32BEBytes {
    param([uint64]$Value)
    return [byte[]]@(
        [byte](($Value -shr 24) -band 0xFF),
        [byte](($Value -shr 16) -band 0xFF),
        [byte](($Value -shr 8) -band 0xFF),
        [byte]($Value -band 0xFF)
    )
}

function Get-Crc32 {
    param([byte[]]$Data)
    [uint64]$poly = 0xEDB88320
    [uint64]$crc = 0xFFFFFFFF
    foreach ($b in $Data) {
        $crc = $crc -bxor [uint64]$b
        for ($i = 0; $i -lt 8; $i++) {
            if (($crc -band [uint64]1) -ne 0) {
                $crc = ($crc -shr 1) -bxor $poly
            } else {
                $crc = $crc -shr 1
            }
        }
    }
    return ($crc -bxor [uint64]0xFFFFFFFF)
}

function New-PngChunk {
    param(
        [string]$Type,
        [byte[]]$Data
    )
    $typeBytes = [System.Text.Encoding]::ASCII.GetBytes($Type)
    $lenBytes = Get-UInt32BEBytes -Value ([uint64]$Data.Length)

    $crcInput = New-Object byte[] ($typeBytes.Length + $Data.Length)
    [Array]::Copy($typeBytes, 0, $crcInput, 0, $typeBytes.Length)
    if ($Data.Length -gt 0) {
        [Array]::Copy($Data, 0, $crcInput, $typeBytes.Length, $Data.Length)
    }
    $crcBytes = Get-UInt32BEBytes -Value (Get-Crc32 -Data $crcInput)

    $ms = New-Object System.IO.MemoryStream
    $ms.Write($lenBytes, 0, 4)
    $ms.Write($typeBytes, 0, 4)
    if ($Data.Length -gt 0) {
        $ms.Write($Data, 0, $Data.Length)
    }
    $ms.Write($crcBytes, 0, 4)
    $bytes = $ms.ToArray()
    $ms.Dispose()
    return $bytes
}

function New-SolidPng {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][int]$Width,
        [Parameter(Mandatory = $true)][int]$Height
    )

    $stride = 1 + ($Width * 4)
    $raw = New-Object byte[] ($Height * $stride)
    for ($y = 0; $y -lt $Height; $y++) {
        $rowStart = $y * $stride
        $raw[$rowStart] = 0
        for ($x = 0; $x -lt $Width; $x++) {
            $px = $rowStart + 1 + ($x * 4)
            $raw[$px] = 30
            $raw[$px + 1] = 58
            $raw[$px + 2] = 95
            $raw[$px + 3] = 255
        }
    }

    [uint64]$s1 = 1
    [uint64]$s2 = 0
    foreach ($b in $raw) {
        $s1 = ($s1 + [uint64]$b) % 65521
        $s2 = ($s2 + $s1) % 65521
    }
    [uint64]$adler = ($s2 -shl 16) -bor $s1

    $compMs = New-Object System.IO.MemoryStream
    $compMs.WriteByte(0x78)
    $compMs.WriteByte(0x01)
    $deflate = New-Object System.IO.Compression.DeflateStream($compMs, [System.IO.Compression.CompressionMode]::Compress, $true)
    $deflate.Write($raw, 0, $raw.Length)
    $deflate.Dispose()
    $adlerBytes = Get-UInt32BEBytes -Value $adler
    $compMs.Write($adlerBytes, 0, 4)
    $idatData = $compMs.ToArray()
    $compMs.Dispose()

    $ihdrData = New-Object byte[] 13
    [Array]::Copy((Get-UInt32BEBytes -Value ([uint64]$Width)), 0, $ihdrData, 0, 4)
    [Array]::Copy((Get-UInt32BEBytes -Value ([uint64]$Height)), 0, $ihdrData, 4, 4)
    $ihdrData[8] = 8
    $ihdrData[9] = 6
    $ihdrData[10] = 0
    $ihdrData[11] = 0
    $ihdrData[12] = 0

    $sig = [byte[]]@(0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A)
    $ihdrChunk = New-PngChunk -Type 'IHDR' -Data $ihdrData
    $idatChunk = New-PngChunk -Type 'IDAT' -Data $idatData
    $iendChunk = New-PngChunk -Type 'IEND' -Data ([byte[]]@())

    $outMs = New-Object System.IO.MemoryStream
    $outMs.Write($sig, 0, $sig.Length)
    $outMs.Write($ihdrChunk, 0, $ihdrChunk.Length)
    $outMs.Write($idatChunk, 0, $idatChunk.Length)
    $outMs.Write($iendChunk, 0, $iendChunk.Length)
    [System.IO.File]::WriteAllBytes($Path, $outMs.ToArray())
    $outMs.Dispose()
}

$makeappx = Find-WindowsSdkTool -ToolName 'makeappx.exe'
$signtool = Find-WindowsSdkTool -ToolName 'signtool.exe'
$wixExe = Find-WixTool

$arch = if ($Rid -eq 'win-arm64') { 'arm64' } else { 'x64' }
$msixPath = Join-Path $outRidDir 'AegisTargetWin.msix'
$msiPath = Join-Path $outRidDir 'AegisTargetWin.msi'

$tempDir = Join-Path $env:TEMP ('aegis-pkg-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tempDir -Force | Out-Null
$cert = $null

try {
    # 1. MSIX paketleme
    $msixStage = Join-Path $tempDir 'msix-stage'
    New-Item -ItemType Directory -Path $msixStage -Force | Out-Null
    Copy-Item -Path (Join-Path $buggyDir '*') -Destination $msixStage -Recurse -Force

    $manifestText = [System.IO.File]::ReadAllText($manifestTemplate)
    $manifestText = $manifestText -replace 'ProcessorArchitecture="[^"]+"', ('ProcessorArchitecture="{0}"' -f $arch)
    [System.IO.File]::WriteAllText((Join-Path $msixStage 'AppxManifest.xml'), $manifestText, (New-Object System.Text.UTF8Encoding($false)))

    $assetsDir = Join-Path $msixStage 'Assets'
    New-Item -ItemType Directory -Path $assetsDir -Force | Out-Null
    New-SolidPng -Path (Join-Path $assetsDir 'StoreLogo.png') -Width 50 -Height 50
    New-SolidPng -Path (Join-Path $assetsDir 'Square44x44Logo.png') -Width 44 -Height 44
    New-SolidPng -Path (Join-Path $assetsDir 'Square150x150Logo.png') -Width 150 -Height 150

    Write-Host "MSIX olusturuluyor -> $msixPath"
    & $makeappx pack /d $msixStage /p $msixPath /o
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }

    # Gecici kendinden imzali sertifika olustur ve MSIX'i imzala
    $tempPwd = [Guid]::NewGuid().ToString('N')
    $securePwd = ConvertTo-SecureString -String $tempPwd -AsPlainText -Force
    $cert = New-SelfSignedCertificate `
        -Type Custom `
        -Subject 'CN=AegisLocal Test' `
        -KeyUsage DigitalSignature `
        -FriendlyName 'AegisTargetWin Temp Test Cert' `
        -CertStoreLocation 'Cert:\CurrentUser\My' `
        -TextExtension @('2.5.29.37={text}1.3.6.1.5.5.7.3.3', '2.5.29.19={text}')

    $pfxPath = Join-Path $tempDir 'temp-signing.pfx'
    Export-PfxCertificate -Cert $cert -FilePath $pfxPath -Password $securePwd | Out-Null

    Write-Host "MSIX imzalaniyor -> $msixPath"
    & $signtool sign /fd SHA256 /f $pfxPath /p $tempPwd $msixPath
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }

    # 2. MSI paketleme (kullanici basina LocalAppDataFolder)
    $dirMap = @{}
    $dirMap[''] = 'INSTALLFOLDER'
    $counters = @{
        Dir  = 0
        File = 0
    }
    $dirXmlLines = New-Object 'System.Collections.Generic.List[string]'
    $compXmlLines = New-Object 'System.Collections.Generic.List[string]'

    $compXmlLines.Add('      <Component Id="cmp_dir_root" Directory="INSTALLFOLDER" Guid="*">')
    $compXmlLines.Add('        <RemoveFolder Id="rmf_INSTALLFOLDER" Directory="INSTALLFOLDER" On="uninstall" />')
    $compXmlLines.Add('        <RegistryValue Root="HKCU" Key="Software\AegisLocal\AegisTargetWin" Name="installed" Type="integer" Value="1" KeyPath="yes" />')
    $compXmlLines.Add('      </Component>')

    $buggyRoot = (Resolve-Path -LiteralPath $buggyDir).Path.TrimEnd('\')

    function Add-DirectoryTreeXml {
        param(
            [string]$PhysicalDir,
            [string]$RelPath,
            [string]$Indent
        )
        $subDirs = Get-ChildItem -LiteralPath $PhysicalDir -Directory | Sort-Object Name
        foreach ($sd in $subDirs) {
            $counters.Dir++
            $dId = "dir_{0}" -f $counters.Dir
            $childRel = if ($RelPath) { "$RelPath\$($sd.Name)" } else { $sd.Name }
            $dirMap[$childRel] = $dId
            $escapedName = [System.Security.SecurityElement]::Escape($sd.Name)
            $dirXmlLines.Add(('{0}<Directory Id="{1}" Name="{2}">' -f $Indent, $dId, $escapedName))

            $compXmlLines.Add(('      <Component Id="cmp_{0}" Directory="{0}" Guid="*">' -f $dId))
            $compXmlLines.Add(('        <RemoveFolder Id="rmf_{0}" Directory="{0}" On="uninstall" />' -f $dId))
            $compXmlLines.Add(('        <RegistryValue Root="HKCU" Key="Software\AegisLocal\AegisTargetWin\Dirs" Name="{0}" Type="integer" Value="1" KeyPath="yes" />' -f $dId))
            $compXmlLines.Add('      </Component>')

            Add-DirectoryTreeXml -PhysicalDir $sd.FullName -RelPath $childRel -Indent ($Indent + '  ')
            $dirXmlLines.Add(('{0}</Directory>' -f $Indent))
        }
    }

    Add-DirectoryTreeXml -PhysicalDir $buggyRoot -RelPath '' -Indent '      '

    $allFiles = Get-ChildItem -LiteralPath $buggyRoot -File -Recurse | Sort-Object FullName
    foreach ($f in $allFiles) {
        $counters.File++
        $fIdx = $counters.File
        $parentPath = $f.Directory.FullName.TrimEnd('\')
        $relParent = if ($parentPath.Length -gt $buggyRoot.Length) {
            $parentPath.Substring($buggyRoot.Length + 1)
        } else {
            ''
        }
        $targetDirId = $dirMap[$relParent]
        $escapedSource = [System.Security.SecurityElement]::Escape($f.FullName)

        $compXmlLines.Add(('      <Component Id="cmp_f_{0}" Directory="{1}" Guid="*">' -f $fIdx, $targetDirId))
        $compXmlLines.Add(('        <File Id="fil_{0}" Source="{1}" KeyPath="no" />' -f $fIdx, $escapedSource))
        $compXmlLines.Add(('        <RegistryValue Root="HKCU" Key="Software\AegisLocal\AegisTargetWin\Files" Name="f_{0}" Type="integer" Value="1" KeyPath="yes" />' -f $fIdx))
        $compXmlLines.Add('      </Component>')
    }

    $fragmentLines = New-Object 'System.Collections.Generic.List[string]'
    $fragmentLines.Add('<Wix xmlns="http://wixtoolset.org/schemas/v4/wxs">')
    $fragmentLines.Add('  <Fragment>')
    if ($dirXmlLines.Count -gt 0) {
        $fragmentLines.Add('    <DirectoryRef Id="INSTALLFOLDER">')
        foreach ($line in $dirXmlLines) { $fragmentLines.Add($line) }
        $fragmentLines.Add('    </DirectoryRef>')
    }
    $fragmentLines.Add('    <ComponentGroup Id="AppFiles">')
    foreach ($line in $compXmlLines) { $fragmentLines.Add($line) }
    $fragmentLines.Add('    </ComponentGroup>')
    $fragmentLines.Add('  </Fragment>')
    $fragmentLines.Add('</Wix>')

    $appFilesWxsPath = Join-Path $tempDir 'AppFiles.wxs'
    [System.IO.File]::WriteAllText($appFilesWxsPath, ($fragmentLines -join "`r`n"), (New-Object System.Text.UTF8Encoding($false)))

    Write-Host "MSI olusturuluyor -> $msiPath"
    & $wixExe build $wxsPath $appFilesWxsPath -arch $arch -o $msiPath
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }

    $wixpdb = [System.IO.Path]::ChangeExtension($msiPath, '.wixpdb')
    if (Test-Path -LiteralPath $wixpdb) {
        Remove-Item -LiteralPath $wixpdb -Force -ErrorAction SilentlyContinue
    }
} finally {
    if ($cert -and $cert.Thumbprint) {
        $certItem = Join-Path 'Cert:\CurrentUser\My' $cert.Thumbprint
        if (Test-Path -LiteralPath $certItem) {
            Remove-Item -LiteralPath $certItem -Force -ErrorAction SilentlyContinue
        }
    }
    if (Test-Path -LiteralPath $tempDir) {
        Remove-Item -LiteralPath $tempDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
