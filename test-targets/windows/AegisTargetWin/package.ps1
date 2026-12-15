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
    throw "WiX 5 gerekli: dotnet tool install --global wix --version 5.0.2"
}

function Assert-Wix5 {
    # MS-RL lisansini korumak icin WiX 5 zorunludur (WiX 6+ OSMF sozlesmesi ister).
    param([Parameter(Mandatory = $true)][string]$WixExe)

    $versionOutput = (& $WixExe --version 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $versionOutput -notmatch '^5\.') {
        throw "WiX 5 gerekli: dotnet tool install --global wix --version 5.0.2 (bulunan: '$versionOutput')"
    }
}

function New-SolidPng {
    # MSIX logoları için düz renkli PNG. System.Drawing Windows'ta hem PowerShell 5.1'de hem 7'de var; elle yazılmış
    # PNG/CRC kodu PowerShell 7'de sayı taşmasıyla düşüyordu (win-targets 49643722377).
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][int]$Width,
        [Parameter(Mandatory = $true)][int]$Height
    )
    Add-Type -AssemblyName System.Drawing
    $bmp = New-Object System.Drawing.Bitmap $Width, $Height
    try {
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        try { $g.Clear([System.Drawing.Color]::FromArgb(255, 30, 58, 95)) } finally { $g.Dispose() }
        $bmp.Save($Path, [System.Drawing.Imaging.ImageFormat]::Png)
    } finally {
        $bmp.Dispose()
    }
}

$makeappx = Find-WindowsSdkTool -ToolName 'makeappx.exe'
$signtool = Find-WindowsSdkTool -ToolName 'signtool.exe'
$wixExe = Find-WixTool
Assert-Wix5 -WixExe $wixExe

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
    # Sabit ad alani GUID'i: her bilesen GUID'i goreli yoldan belirlenimci uretilir (WIX0230 onlemi; '*' yok).
    $wixNamespaceGuid = [Guid]'7A9E3C21-5B4D-4F8A-9C1E-2D3F4A5B6C7D'

    function Switch-GuidEndianness {
        # RFC 4122 ag bayt sirasi ile .NET Guid karisik bayt sirasi arasinda donusturur.
        param([Parameter(Mandatory = $true)][byte[]]$Bytes)
        $t = $Bytes[0]; $Bytes[0] = $Bytes[3]; $Bytes[3] = $t
        $t = $Bytes[1]; $Bytes[1] = $Bytes[2]; $Bytes[2] = $t
        $t = $Bytes[4]; $Bytes[4] = $Bytes[5]; $Bytes[5] = $t
        $t = $Bytes[6]; $Bytes[6] = $Bytes[7]; $Bytes[7] = $t
    }

    function New-DeterministicGuid {
        # Paket ici goreli yoldan SHA-1 tabanli UUID v5 uretir.
        param(
            [Parameter(Mandatory = $true)][Guid]$Namespace,
            [Parameter(Mandatory = $true)][string]$Name
        )
        $nsBytes = $Namespace.ToByteArray()
        Switch-GuidEndianness -Bytes $nsBytes
        $nameBytes = [System.Text.Encoding]::UTF8.GetBytes($Name)

        $buffer = New-Object byte[] ($nsBytes.Length + $nameBytes.Length)
        [Array]::Copy($nsBytes, 0, $buffer, 0, $nsBytes.Length)
        [Array]::Copy($nameBytes, 0, $buffer, $nsBytes.Length, $nameBytes.Length)

        $sha1 = [System.Security.Cryptography.SHA1]::Create()
        try {
            $hash = $sha1.ComputeHash($buffer)
        } finally {
            $sha1.Dispose()
        }

        $guidBytes = New-Object byte[] 16
        [Array]::Copy($hash, 0, $guidBytes, 0, 16)
        $guidBytes[6] = [byte](($guidBytes[6] -band 0x0F) -bor 0x50)
        $guidBytes[8] = [byte](($guidBytes[8] -band 0x3F) -bor 0x80)
        Switch-GuidEndianness -Bytes $guidBytes

        return (New-Object System.Guid (,$guidBytes)).ToString('D').ToUpperInvariant()
    }

    $dirMap = @{}
    $dirMap[''] = 'INSTALLFOLDER'
    $counters = @{
        Dir  = 0
        File = 0
    }
    $dirXmlLines = New-Object 'System.Collections.Generic.List[string]'
    $compXmlLines = New-Object 'System.Collections.Generic.List[string]'

    $rootDirGuid = New-DeterministicGuid -Namespace $wixNamespaceGuid -Name 'dir:INSTALLFOLDER'
    $compXmlLines.Add(('      <Component Id="cmp_dir_root" Directory="INSTALLFOLDER" Guid="{0}">' -f $rootDirGuid))
    $compXmlLines.Add('        <RemoveFolder Id="rmf_INSTALLFOLDER" Directory="INSTALLFOLDER" On="uninstall" />')
    $compXmlLines.Add('        <RegistryValue Root="HKCU" Key="Software\AegisLocal\AegisTargetWin\Components" Name="dir_root" Type="integer" Value="1" KeyPath="yes" />')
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

            $dirRelKey = ($childRel -replace '\\', '/').ToLowerInvariant()
            $dirGuid = New-DeterministicGuid -Namespace $wixNamespaceGuid -Name ("dir:{0}" -f $dirRelKey)
            $compXmlLines.Add(('      <Component Id="cmp_{0}" Directory="{0}" Guid="{1}">' -f $dId, $dirGuid))
            $compXmlLines.Add(('        <RemoveFolder Id="rmf_{0}" Directory="{0}" On="uninstall" />' -f $dId))
            $compXmlLines.Add(('        <RegistryValue Root="HKCU" Key="Software\AegisLocal\AegisTargetWin\Components" Name="{0}" Type="integer" Value="1" KeyPath="yes" />' -f $dId))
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
        if (-not $targetDirId) {
            throw "Hedef dizin eslesmesi bulunamadi: $relParent"
        }
        $relFilePath = $f.FullName.Substring($buggyRoot.Length + 1)
        $relFileKey = ($relFilePath -replace '\\', '/').ToLowerInvariant()
        $fileGuid = New-DeterministicGuid -Namespace $wixNamespaceGuid -Name ("file:{0}" -f $relFileKey)
        $escapedSource = [System.Security.SecurityElement]::Escape($f.FullName)

        # Kullanici basina kurulumda (ICE38) dosya yerine HKCU kayit degeri KeyPath olur;
        # WIX0230 onlemi olarak Guid '*' yerine paket ici goreli yoldan UUID v5 uretilir.
        $compXmlLines.Add(('      <Component Id="cmp_f_{0}" Directory="{1}" Guid="{2}">' -f $fIdx, $targetDirId, $fileGuid))
        $compXmlLines.Add(('        <File Id="fil_{0}" Source="{1}" KeyPath="no" />' -f $fIdx, $escapedSource))
        $compXmlLines.Add(('        <RegistryValue Root="HKCU" Key="Software\AegisLocal\AegisTargetWin\Components" Name="{0}" Type="integer" Value="1" KeyPath="yes" />' -f $fileGuid))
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
