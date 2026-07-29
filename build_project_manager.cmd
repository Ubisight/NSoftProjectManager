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
pyinstaller --noconfirm --onefile --windowed --name NSoftProjectManager "%ROOT%main.py"

echo.
echo Build termine.
echo Executable: "%ROOT%dist\NSoftProjectManager.exe"
echo.
pause
