@echo off
cd /d "%~dp0"
echo ========================================
echo Jince Scraper - Environment Check
echo ========================================
echo Folder: %CD%
echo.

if not exist "%~dp0scrape.py" (
    echo [ERROR] scrape.py not found
    goto :end
)

set "PY="
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY set "PY=%%P"
if not defined PY (
    echo [ERROR] Python not found
    goto :end
)
echo Python: %PY%
echo.

"%PY%" "%~dp0check_playwright.py"
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
    echo [OK] Environment ready - run run_once.bat
) else (
    echo [FAIL] Run fix_playwright.bat as Administrator
    echo Then set use_cdp=true in config.json if needed
)

:end
echo.
pause
exit /b 0
