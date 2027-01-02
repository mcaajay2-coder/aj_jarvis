param([string]$SevenZip)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
uv venv --allow-existing --python 3.12 .venv
if ($LASTEXITCODE) { throw 'Python environment setup failed.' }
uv pip install --python .venv -r jarvis/requirements.txt
if ($LASTEXITCODE) { throw 'Python package setup failed.' }
# The Hey Jarvis model of openWakeWord. Its licence, CC BY-NC-SA 4.0, allows personal use, so it is not part of this repository.
$models = @{
    'melspectrogram.onnx'  = 'ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f'
    'embedding_model.onnx' = '70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f'
    'hey_jarvis_v0.1.onnx' = '94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb'
    'silero_vad.onnx'      = 'a35ebf52fd3ce5f1469b2a36158dba761bc47b973ea3382b3186ca15b1f5af28'
}
New-Item -ItemType Directory -Force jarvis\wake | Out-Null
foreach ($name in $models.Keys) {
    $file = "jarvis\wake\$name"
    if ((Test-Path $file) -and (Get-FileHash $file).Hash -eq $models[$name]) { continue }
    curl.exe --fail --silent --show-error --location "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/$name" --output $file
    if ($LASTEXITCODE) { throw 'Hey Jarvis model download failed.' }
    if ((Get-FileHash $file).Hash -ne $models[$name]) { Remove-Item $file; throw 'Hey Jarvis model checksum mismatch.' }
}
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
