@echo off
setlocal enabledelayedexpansion

echo ==========================================
echo   BUILD EXE  (Stamptool)
echo ==========================================
echo.

set SRC=
for %%f in (*.py) do set SRC=%%f

if "%SRC%"=="" (
  echo [ERROR] No .py file found in this folder.
  echo Put this build.bat next to the python file.
  pause
  exit /b 1
)

echo Source file : %SRC%
echo.

echo [1/2] Installing packages...
python -m pip install --upgrade pip
python -m pip install pypdf reportlab pypdfium2 pillow tkinterdnd2 pyinstaller
if errorlevel 1 (
  echo [ERROR] Install failed. Check your internet connection.
  pause
  exit /b 1
)

echo.
echo [2/2] Building exe. This takes 2-5 minutes...
python -m PyInstaller --noconsole --onefile --name StampTool_v1.1.0 --collect-all tkinterdnd2 --collect-all pypdfium2 --collect-all reportlab --collect-all pypdf "%SRC%"
if errorlevel 1 (
  echo.
  echo [ERROR] Build failed. Read the messages above.
  pause
  exit /b 1
)

echo.
echo ==========================================
echo   DONE :  dist\StampTool_v1.1.0.exe
echo ==========================================
echo.
echo You can rename the exe in Explorer if you want.
echo Run it once yourself before sharing.
echo.
pause
