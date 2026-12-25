@echo off
REM Fix Playwright on broken-driver PCs. Run AS ADMINISTRATOR.
setlocal
cd /d "%~dp0"
echo Work folder: %CD%
if not exist "%~dp0scrape.py" (
    echo [FATAL] scrape.py not found here.
    pause
    exit /b 98
)

set "PY="
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY set "PY=%%P"
if not defined PY (
    echo Python not found
    pause
    exit /b 100
)
echo Python: %PY%

echo.
echo [1/2] Install playwright from local wheels ...
"%PY%" -m pip install --disable-pip-version-check --no-index --find-links="%~dp0wheels" -r "%~dp0requirements.txt"
if errorlevel 1 (
    "%PY%" -m pip install --disable-pip-version-check --find-links="%~dp0wheels" -i "https://pypi.tuna.tsinghua.edu.cn/simple" --trusted-host pypi.tuna.tsinghua.edu.cn --timeout 30 --retries 1 -r "%~dp0requirements.txt"
)
if errorlevel 1 goto :fail

echo [2/2] Run diagnostic (uses Edge/Chrome when present, no Chromium download) ...
"%PY%" "%~dp0check_playwright.py"
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
    echo [OK] Ready. Run run_once.bat
    echo TIP: if only CDP works, config.json already has use_cdp true
) else (
    echo [FAIL] exit %RC%
    echo Set "use_cdp": true in config.json and try run_once.bat anyway
)
pause
exit /b %RC%

:fail
echo [FAIL] aborted
pause
exit /b 1
