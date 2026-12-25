@echo off
cd /d "%~dp0"
echo 将删除 chrome_profile 里保存的旧登录态。
echo 删除后请双击 login_only.bat 用新账号登录。
echo.
pause
if exist "%~dp0chrome_profile" (
    rd /s /q "%~dp0chrome_profile"
    echo [OK] 已清除 chrome_profile
) else (
    echo [--] chrome_profile 不存在，无需清除
)
echo.
pause
exit /b 0
