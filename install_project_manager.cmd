@echo off
setlocal

set "SOURCE_DIR=%~dp0"
set "TARGET_DIR=%LOCALAPPDATA%\NSoftProjectManager"
set "DESKTOP_DIR=%USERPROFILE%\Desktop"

if not exist "%TARGET_DIR%" mkdir "%TARGET_DIR%"

if exist "%SOURCE_DIR%dist\NSoftProjectManager.exe" (
  copy /Y "%SOURCE_DIR%dist\NSoftProjectManager.exe" "%TARGET_DIR%\NSoftProjectManager.exe" >nul
  set "TARGET_PATH=%TARGET_DIR%\NSoftProjectManager.exe"
) else (
  copy /Y "%SOURCE_DIR%main.py" "%TARGET_DIR%\main.py" >nul
  xcopy /E /I /Y "%SOURCE_DIR%nsoft_project_manager" "%TARGET_DIR%\nsoft_project_manager" >nul
  set "TARGET_PATH=%TARGET_DIR%\main.py"
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$target = '%TARGET_PATH%';" ^
  "$desktop = [Environment]::GetFolderPath('Desktop');" ^
  "$shortcutPath = Join-Path $desktop 'NSoft Project Manager.lnk';" ^
  "$shell = New-Object -ComObject WScript.Shell;" ^
  "$shortcut = $shell.CreateShortcut($shortcutPath);" ^
  "if ($target.ToLower().EndsWith('.exe')) {" ^
  "  $shortcut.TargetPath = $target;" ^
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
pause
