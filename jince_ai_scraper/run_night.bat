@echo off
cd /d "%~dp0"
call "%~dp0run.bat" --session night --scheduled
exit /b %ERRORLEVEL%
