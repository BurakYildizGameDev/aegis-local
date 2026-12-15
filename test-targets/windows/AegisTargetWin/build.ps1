param(
    [ValidateSet('win-x64', 'win-arm64')][string]$Rid = 'win-x64',
    [ValidateSet('buggy', 'fixed')][string]$Variant = 'buggy'
)

$ErrorActionPreference = 'Stop'
$project = Join-Path $PSScriptRoot 'AegisTargetWin.csproj'
$output = Join-Path $PSScriptRoot "out/$Rid/$Variant"
if ($Variant -eq 'fixed') {
    & dotnet publish $project -c Release -r $Rid --self-contained true -p:PublishSingleFile=false -p:AegisFixed=true -o $output
} else {
    & dotnet publish $project -c Debug -r $Rid --self-contained true -p:PublishSingleFile=false -o $output
}
exit $LASTEXITCODE
