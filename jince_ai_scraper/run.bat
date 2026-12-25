@echo off
setlocal enabledelayedexpansion
REM ASCII-only. Task Scheduler entry. Args are forwarded to scrape.py.
REM If Python lives somewhere else, set PY_OVERRIDE to its full path.

set "PY_OVERRIDE="
set "SCRIPT_DIR=%~dp0"
set "SCRIPT=%SCRIPT_DIR%scrape.py"
set "BATLOG=%SCRIPT_DIR%logs\bat.log"

if not exist "%SCRIPT_DIR%logs" mkdir "%SCRIPT_DIR%logs"

set "PY="
set "PY_ARGS="
if defined PY_OVERRIDE if exist "%PY_OVERRIDE%" set "PY=%PY_OVERRIDE%"

if not defined PY (
    if exist "%~dp0python\python.exe" (
        set "PY=%~dp0python\python.exe"
    )
)
if not defined PY (
    if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
        set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    )
)
if not defined PY (
    if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" (
        set "PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
    )
)
if not defined PY (
    for /f "delims=" %%P in ('where python 2^>nul') do (
        if not defined PY set "PY=%%P"
    )
)
if not defined PY (
    for /f "delims=" %%P in ('where py 2^>nul') do (
        if not defined PY (
            set "PY=%%P"
            set "PY_ARGS=-3"
        )
    )
)

if not defined PY (
    echo [%date% %time%] [BAT] FATAL: python not found, set PY_OVERRIDE in run.bat >> "%BATLOG%"
    echo Python not found. Set PY_OVERRIDE in run.bat
    exit /b 100
)

if not exist "%SCRIPT%" (
    echo [%date% %time%] [BAT] FATAL: missing %SCRIPT% >> "%BATLOG%"
    exit /b 101
)

echo [%date% %time%] [BAT] launch "%PY%" %PY_ARGS% "%SCRIPT%" %* >> "%BATLOG%"
pushd "%SCRIPT_DIR%"
"%PY%" %PY_ARGS% "%SCRIPT%" %*
set "RC=%ERRORLEVEL%"
popd
echo [%date% %time%] [BAT] exit code %RC% >> "%BATLOG%"
exit /b %RC%
