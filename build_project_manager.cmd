@echo off
setlocal

set "ROOT=%~dp0"
set "VENV=%ROOT%.venv-launcher"

if not exist "%VENV%" (
  python -m venv "%VENV%"
)

call "%VENV%\Scripts\activate.bat"
python -m pip install --upgrade pip
python -m pip install pyinstaller

rem Construction en dossier: le CLI Proton est livre a cote de l'executable, a
rem un chemin stable. Avec --onefile, les 120 Mo du CLI seraient re-extraits
rem dans un dossier temporaire a chaque lancement.
pyinstaller --noconfirm --onedir --windowed --name NSoftProjectManager "%ROOT%main.py"

if exist "%ROOT%proton-drive.exe" (
  copy /Y "%ROOT%proton-drive.exe" "%ROOT%dist\NSoftProjectManager\proton-drive.exe" >nul
  echo CLI Proton inclus dans la livraison.
) else if exist "%ROOT%dist\proton-drive.exe" (
  copy /Y "%ROOT%dist\proton-drive.exe" "%ROOT%dist\NSoftProjectManager\proton-drive.exe" >nul
  echo CLI Proton inclus dans la livraison.
) else (
  echo.
  echo ATTENTION: proton-drive.exe est introuvable.
  echo Sans lui, l'application restera en lecture seule sur tous les postes.
  echo Telechargez-le sur proton.me/drive/download, placez-le a la racine du
  echo projet, puis relancez cette construction.
)

rem Le dossier livre doit contenir son propre installateur: c'est lui qu'on
rem copie tel quel sur chaque poste.
copy /Y "%ROOT%install_project_manager.cmd" "%ROOT%dist\NSoftProjectManager\install_project_manager.cmd" >nul

echo.
echo Build termine.
echo Dossier a livrer: "%ROOT%dist\NSoftProjectManager"
echo Executable: "%ROOT%dist\NSoftProjectManager\NSoftProjectManager.exe"
echo.
pause
