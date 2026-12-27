@echo off
setlocal
chcp 65001 >nul
call "%~dp0_python.cmd" -m stronghold.live.live --profile "数据\示例\实测配置\个人15示例.json" --out "实机本地\最新识别.json" --save-frame "实机本地\最新识别.png"
if errorlevel 1 goto failed
pause
exit /b 0
:failed
pause
exit /b 1
