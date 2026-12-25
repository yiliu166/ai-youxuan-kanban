@echo off
REM Register JinceAIScrapeMorning 08:25 and JinceAIScrapeNight 20:25 (Mon-Fri only).
cd /d "%~dp0"

echo [*] Registering Jince AI scrape tasks  08:25 / 20:25
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0register_task.ps1"
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
    echo [FAIL] register_task.ps1 exit %RC%
    echo Task was NOT registered.
    pause
    exit /b %RC%
)

echo [OK] Look in taskschd.msc for:
echo     JinceAIScrapeMorning   08:25
echo     JinceAIScrapeNight     20:25
echo Immediate test:  schtasks /Run /TN JinceAIScrapeMorning
pause
exit /b 0
