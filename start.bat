@echo off
rem CineWatch launcher: starts the server and opens the dashboard in your browser.
cd /d "%~dp0"
set CINEWATCH_PORT=26050
echo.
echo   Starting CineWatch on http://127.0.0.1:26050 ...
echo   Press Ctrl+C in this window to stop the server.
echo.
start "" /min cmd /c "timeout /t 2 /nobreak >nul & start "" http://127.0.0.1:26050"
py -3.14 main.py
pause
