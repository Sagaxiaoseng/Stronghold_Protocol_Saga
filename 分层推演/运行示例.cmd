@echo off
setlocal
chcp 65001 >nul
set "PYEXE=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%PYEXE%" set "PYEXE=py"
"%PYEXE%" -B -X utf8 "%~dp0demo.py" --example
if errorlevel 1 goto done
echo.
"%PYEXE%" -B -X utf8 "%~dp0demo.py" --round 4
if errorlevel 1 goto done
echo.
"%PYEXE%" -B -X utf8 "%~dp0demo.py" --round 6 --budget-ms 1500
if errorlevel 1 goto done
echo.
"%PYEXE%" -B -X utf8 "%~dp0demo.py"
:done
pause
endlocal
