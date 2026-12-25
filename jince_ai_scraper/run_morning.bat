@echo off
cd /d "%~dp0"
call "%~dp0run.bat" --session morning --scheduled
exit /b %ERRORLEVEL%
