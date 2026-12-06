@echo off
REM Compila l'app in un singolo .exe Windows con PyInstaller e lo mette
REM direttamente in questa cartella: SentimentCOTDashboard.exe
REM Prima volta: py -m pip install -r requirements.txt
cd /d "%~dp0"

REM se l'app e' aperta, il vecchio exe e' bloccato: chiudila
tasklist /FI "IMAGENAME eq SentimentCOTDashboard.exe" | find /I "SentimentCOTDashboard.exe" >nul
if not errorlevel 1 (
  echo Chiudo l'app aperta per poter sostituire l'exe...
  taskkill /IM SentimentCOTDashboard.exe /F >nul
  timeout /t 2 /nobreak >nul
)

py -m PyInstaller --noconfirm --onefile --windowed ^
  --name "SentimentCOTDashboard" ^
  --icon "assets\icon.ico" ^
  --add-data "web;web" ^
  --add-data "assets;assets" ^
  app.py
if errorlevel 1 (
  echo.
  echo ERRORE: build non riuscito, guarda i messaggi qui sopra.
  pause
  exit /b 1
)

copy /Y "dist\SentimentCOTDashboard.exe" "SentimentCOTDashboard.exe" >nul
if errorlevel 1 (
  echo.
  echo ERRORE: non riesco a copiare l'exe nella cartella ^(e' ancora aperto?^)
  pause
  exit /b 1
)

echo.
echo Fatto. Avvia SentimentCOTDashboard.exe in questa cartella.
pause
