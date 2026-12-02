param([switch]$Uv)
$ErrorActionPreference = "Stop"

function Get-Sha256([string]$Path) {
    $stream = [IO.File]::OpenRead($Path)
    $hasher = [Security.Cryptography.SHA256]::Create()
    try {
        return [BitConverter]::ToString($hasher.ComputeHash($stream)).Replace("-", "")
    } finally {
        $hasher.Dispose()
        $stream.Dispose()
    }
}

$cache = Join-Path $PSScriptRoot ".tools"
New-Item -ItemType Directory -Force -Path $cache | Out-Null
if ($Uv) {
    $archive = Join-Path $cache "uv-x86_64-pc-windows-msvc.zip"
    $expected = "12c4aa5774d2924cbc8b9b7a6b351951f9dfc5d7f11995742ed558434114bd1d"
    $url = "https://releases.astral.sh/github/uv/releases/download/0.13.12/uv-x86_64-pc-windows-msvc.zip"
    if (!(Test-Path -LiteralPath $archive) -or (Get-Sha256 $archive) -ne $expected) {
        Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $archive -TimeoutSec 180
    }
    if ((Get-Sha256 $archive) -ne $expected) {
        throw "The uv archive checksum did not match."
    }
    $bin = Join-Path $cache "bin"
    New-Item -ItemType Directory -Force -Path $bin | Out-Null
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($archive)
    try {
        $entry = $zip.Entries | Where-Object Name -eq "uv.exe"
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $bin "uv.exe"), $true)
    } finally {
        $zip.Dispose()
    }
    Remove-Item -LiteralPath $archive
    return
}
$installer = Join-Path $cache "basic-miktex-25.12-x64.exe"
$expected = "14B42DD9F4B4A7813A8BFD69C8F99316C2888CC4EE26F631F397E163D85D6C62"
if (!(Test-Path -LiteralPath $installer) -or (Get-Sha256 $installer) -ne $expected) {
    $url = "https://mirrors.ctan.org/systems/win32/miktex/setup/windows-x64/basic-miktex-25.12-x64.exe"
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $installer -TimeoutSec 240
}
if ((Get-Sha256 $installer) -ne $expected) {
    throw "The MiKTeX installer checksum did not match."
}
$setup = Start-Process -FilePath $installer -ArgumentList "--unattended","--private","--auto-install=yes" -WindowStyle Hidden -Wait -PassThru
if ($setup.ExitCode -ne 0) {
    throw "MiKTeX setup returned $($setup.ExitCode)."
}
