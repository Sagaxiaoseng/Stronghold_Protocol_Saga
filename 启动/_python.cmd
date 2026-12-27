@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0.." || exit /b 1
set "PYEXE=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%PYEXE%" (
    "%PYEXE%" -B -X utf8 %*
) else (
    py -3 -B -X utf8 %*
)
set "rc=%errorlevel%"
popd
exit /b %rc%
