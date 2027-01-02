$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path '.local\engine\bridge\runtime\python.exe')) { throw 'Run setup-jarvis.ps1 first.' }
# comtypes generates this module on first use. Generate it now so that it is in the package.
& .venv\Scripts\python.exe -c "import comtypes.client; comtypes.client.GetModule('UIAutomationCore.dll')"
if ($LASTEXITCODE) { throw 'Generating the UI Automation module failed.' }
& .venv\Scripts\pyinstaller.exe --noconfirm --windowed --onedir --hidden-import win32timezone --hidden-import comtypes.gen.UIAutomationClient --name 'AJ JARVIS' --distpath build\frozen --workpath build\jarvis --specpath . --paths . --icon jarvis\icon.ico --add-data 'bridge\openskydive_bridge\windows_activation.py;bridge\openskydive_bridge' --add-data 'jarvis\index.html;jarvis' --add-data 'jarvis\style.css;jarvis' --add-data 'jarvis\ui.js;jarvis' --add-data 'jarvis\moose.npz;jarvis' --add-data 'jarvis\wake\*.onnx;jarvis\wake' --add-data 'bridge\openskydive_bridge\providers.json;bridge\openskydive_bridge' --add-data 'bridge\openskydive_bridge\messages.json;bridge\openskydive_bridge' --add-data 'bridge\openskydive_bridge\spoken_*.json;bridge\openskydive_bridge' --collect-all clr_loader --collect-all pythonnet launch_jarvis.py
if ($LASTEXITCODE) { throw 'AJ JARVIS packaging failed.' }
$target = 'release\AJ JARVIS'
robocopy 'build\frozen\AJ JARVIS' $target /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NP
if ($LASTEXITCODE -ge 8) { throw 'Copying the dashboard failed. Close AJ JARVIS before packaging.' }
robocopy '.local\engine' "$target\engine" /E /XD '$PLUGINSDIR' /NFL /NDL /NJH /NJS /NP
if ($LASTEXITCODE -ge 8) { throw 'Bundling the desktop engine failed.' }
Copy-Item -LiteralPath 'bridge\openskydive_bridge\commands\websites.py' -Destination "$target\engine\bridge\openskydive_bridge\commands\websites.py" -Force
& .venv\Scripts\python.exe scripts\patch-engine.py "$target\engine\bridge\openskydive_bridge"
if ($LASTEXITCODE) { throw 'Adding the fast path to the desktop engine failed.' }
Copy-Item -LiteralPath LICENSE -Destination "$target\LICENSE-openSkydive.txt"
Write-Host "Ready: $target\AJ JARVIS.exe"

