param([string]$SevenZip)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
uv venv --allow-existing --python 3.12 .venv
if ($LASTEXITCODE) { throw 'Python environment setup failed.' }
uv pip install --python .venv -r jarvis/requirements.txt
if ($LASTEXITCODE) { throw 'Python package setup failed.' }
if (-not (Test-Path '.local\engine\bridge\runtime\python.exe')) {
    if (-not $SevenZip) { $SevenZip = (Get-Command 7z.exe -ErrorAction SilentlyContinue).Source }
    if (-not $SevenZip) { $SevenZip = "$env:ProgramFiles\7-Zip\7z.exe" }
    if (-not (Test-Path -LiteralPath $SevenZip)) { throw 'Provide -SevenZip with the path to a 7z.exe that supports NSIS extraction.' }
    New-Item -ItemType Directory -Force .local | Out-Null
    $archive = '.local\openSkydive-Windows-setup.exe'
    $digest = 'ef45e45d9e42da41e360bbaa99d829bff3429052ce8a0055db65611c5224b66f'
    if (-not (Test-Path $archive) -or (Get-FileHash $archive).Hash -ne $digest) {
        curl.exe --fail --silent --show-error --location 'https://github.com/ThinkFlowLab/openSkydive/releases/download/v0.3.4/openSkydive-Windows-setup.exe' --output $archive
        if ($LASTEXITCODE) { throw 'Engine download failed.' }
    }
    if ((Get-FileHash $archive).Hash -ne $digest) { throw 'Engine checksum mismatch.' }
    & $SevenZip x $archive '-o.local\engine' -y -bso0
    if ($LASTEXITCODE) { throw 'Engine extraction failed.' }
}
Write-Host 'AJ JARVIS is ready. Open Start AJ JARVIS.cmd.'
