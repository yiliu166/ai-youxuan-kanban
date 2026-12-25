@echo off
cd /d "%~dp0"
echo 当前目录: %CD%
echo.
echo 常用命令（请分行输入，不要粘在一行）:
echo   python check_playwright.py
echo   python scrape.py --session morning
echo.
cmd /k
