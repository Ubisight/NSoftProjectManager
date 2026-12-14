@echo off
setlocal

set "SOURCE_DIR=%~dp0"
set "TARGET_DIR=%LOCALAPPDATA%\NSoftProjectManager"
set "DESKTOP_DIR=%USERPROFILE%\Desktop"

if not exist "%TARGET_DIR%" mkdir "%TARGET_DIR%"

rem Livraison en dossier: l'application et le CLI Proton voyagent ensemble.
if exist "%SOURCE_DIR%NSoftProjectManager.exe" (
  xcopy /E /I /Y "%SOURCE_DIR%*" "%TARGET_DIR%" >nul
  set "TARGET_PATH=%TARGET_DIR%\NSoftProjectManager.exe"
) else if exist "%SOURCE_DIR%dist\NSoftProjectManager\NSoftProjectManager.exe" (
  xcopy /E /I /Y "%SOURCE_DIR%dist\NSoftProjectManager" "%TARGET_DIR%" >nul
  set "TARGET_PATH=%TARGET_DIR%\NSoftProjectManager.exe"
) else (
  python -m pip install -r "%SOURCE_DIR%requirements.txt" || exit /b 1
  copy /Y "%SOURCE_DIR%main.py" "%TARGET_DIR%\main.py" >nul
  copy /Y "%SOURCE_DIR%gestionnaire_crm.py" "%TARGET_DIR%\gestionnaire_crm.py" >nul || exit /b 1
  xcopy /E /I /Y "%SOURCE_DIR%crm_partage" "%TARGET_DIR%\crm_partage" >nul || exit /b 1
  xcopy /E /I /Y "%SOURCE_DIR%nsoft_project_manager" "%TARGET_DIR%\nsoft_project_manager" >nul
  set "TARGET_PATH=%TARGET_DIR%\main.py"
)

if not exist "%TARGET_DIR%\proton-drive.exe" (
  echo.
  echo ATTENTION: proton-drive.exe n'a pas ete installe.
  echo Le planning restera en lecture seule: sans le verrou Proton, deux
  echo postes pourraient ecrire en meme temps et creer des doublons.
  echo.
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$target = '%TARGET_PATH%';" ^
  "$desktop = [Environment]::GetFolderPath('Desktop');" ^
  "$shortcutPath = Join-Path $desktop 'NSoft Project Manager.lnk';" ^
  "$shell = New-Object -ComObject WScript.Shell;" ^
  "$shortcut = $shell.CreateShortcut($shortcutPath);" ^
  "if ($target.ToLower().EndsWith('.exe')) {" ^
  "  $shortcut.TargetPath = $target;" ^
  "  $shortcut.Arguments = '';" ^
  "} else {" ^
  "  $pythonw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source;" ^
  "  if (-not $pythonw) { $pythonw = (Get-Command pyw.exe -ErrorAction SilentlyContinue).Source }" ^
  "  if (-not $pythonw) { $pythonw = (Get-Command python.exe -ErrorAction SilentlyContinue).Source }" ^
  "  $shortcut.TargetPath = $pythonw;" ^
  "  $shortcut.Arguments = '\"' + $target + '\"';" ^
  "}" ^
  "$shortcut.WorkingDirectory = Split-Path -Parent $target;" ^
  "$shortcut.IconLocation = \"$env:SystemRoot\\System32\\SHELL32.dll,220\";" ^
  "$shortcut.Save();"

echo.
echo Installation terminee.
echo Lanceur: "%DESKTOP_DIR%\NSoft Project Manager.lnk"
echo Dossier local: "%TARGET_DIR%"
echo.
echo Au premier lancement, connectez-vous a Proton Drive quand l'application
echo vous le demande: le navigateur s'ouvrira une seule fois.
echo.
pause
