@echo off
cd /d "%~dp0"
echo [run_once] Manual test (weekends OK). Logs in logs\
echo.
call "%~dp0run.bat" %*
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
    echo [OK] Finished. Check logs\run_*.log and CSV in your Documents folder.
) else (
    echo [FAIL] exit code %RC%
)
pause
exit /b %RC%
