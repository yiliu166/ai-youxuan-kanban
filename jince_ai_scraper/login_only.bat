@echo off
cd /d "%~dp0"
echo ========================================
echo 换账号登录（不采集，只保存登录态）
echo 1. 浏览器会打开登录页
echo 2. 自动登录失败时，请手动换账号
echo 3. 登录成功后按回车结束
echo ========================================
echo.
call "%~dp0run.bat" --login-only --relogin
pause
exit /b %ERRORLEVEL%
