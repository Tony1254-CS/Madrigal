@echo off
setlocal
cd /d "%~dp0"
echo Building Madrigal.exe from Madrigal.spec ...
python -m PyInstaller --noconfirm --clean Madrigal.spec
if errorlevel 1 (
  echo.
  echo Build failed with exit code %ERRORLEVEL%.
  exit /b %ERRORLEVEL%
)
echo.
echo Done! Executable: %~dp0dist\Madrigal\Madrigal.exe
pause
