@echo off
setlocal
cd /d "%~dp0"
echo Building Madrigal.exe ...
python -m PyInstaller --noconfirm --clean --windowed --name Madrigal ^
  --icon "madrigal.ico" ^
  --add-data "..\ui.html;." ^
  --add-data "..\app.py;." ^
  --hidden-import webview ^
  --hidden-import webview.platforms.edgechromium ^
  desktop.py
echo.
echo Done! Executable: %~dp0dist\Madrigal\Madrigal.exe
pause
