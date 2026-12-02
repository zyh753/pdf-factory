$ErrorActionPreference = "Stop"
$cache = Join-Path $PSScriptRoot ".tools"
New-Item -ItemType Directory -Force -Path $cache | Out-Null
$installer = Join-Path $cache "basic-miktex-25.12-x64.exe"
$expected = "14B42DD9F4B4A7813A8BFD69C8F99316C2888CC4EE26F631F397E163D85D6C62"
if (!(Test-Path -LiteralPath $installer) -or (Get-FileHash -LiteralPath $installer).Hash -ne $expected) {
    $url = "https://mirrors.ctan.org/systems/win32/miktex/setup/windows-x64/basic-miktex-25.12-x64.exe"
    Invoke-WebRequest -Uri $url -OutFile $installer -TimeoutSec 240
}
if ((Get-FileHash -LiteralPath $installer).Hash -ne $expected) {
    throw "The MiKTeX installer checksum did not match."
}
$setup = Start-Process -FilePath $installer -ArgumentList "--unattended","--private","--auto-install=yes" -WindowStyle Hidden -Wait -PassThru
if ($setup.ExitCode -ne 0) {
    throw "MiKTeX setup returned $($setup.ExitCode)."
}
