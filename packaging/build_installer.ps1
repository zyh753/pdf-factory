param([string]$Compiler = "")
$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $PSScriptRoot
if (!$Compiler) {
    $tools = Join-Path $project ".tools"
    $compilerDir = Join-Path $tools "inno"
    $Compiler = Join-Path $compilerDir "ISCC.exe"
    if (!(Test-Path -LiteralPath $Compiler)) {
        New-Item -ItemType Directory -Force -Path $tools | Out-Null
        $download = Join-Path $tools "innosetup-6.7.4.exe"
        $url = "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe"
        if (!(Test-Path -LiteralPath $download)) {
            Invoke-WebRequest -Uri $url -OutFile $download -TimeoutSec 180
        }
        $signature = Get-AuthenticodeSignature -LiteralPath $download
        if ($signature.Status -ne "Valid" -or $signature.SignerCertificate.Subject -notmatch "Pyrsys B\.V\.") {
            throw "Inno Setup installer signature verification failed."
        }
        $setup = Start-Process -FilePath $download -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/CURRENTUSER','/PORTABLE=1',('/DIR="' + $compilerDir + '"') -WindowStyle Hidden -Wait -PassThru
        if ($setup.ExitCode -ne 0) {
            throw "Could not install the Inno Setup compiler (exit code $($setup.ExitCode))."
        }
    }
}

$settings = Get-Content -LiteralPath (Join-Path $project "pyproject.toml") -Raw
if ($settings -notmatch '(?m)^version\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"') {
    throw "Project version not found."
}
$version = $Matches[1]
& $Compiler "/DVersion=$version" (Join-Path $PSScriptRoot "PDF-Factory.iss")
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup compilation failed (exit code $LASTEXITCODE)."
}
$asset = Join-Path $project "release\PDF-Factory-$version-Windows-x64-Setup.exe"
$hash = (Get-FileHash -LiteralPath $asset -Algorithm SHA256).Hash.ToLowerInvariant()
"$hash  $([IO.Path]::GetFileName($asset))" | Set-Content -LiteralPath "$asset.sha256" -Encoding ascii
Write-Output $asset
