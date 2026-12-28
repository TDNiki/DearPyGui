@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 2
set "DPG_RUNNER=testing\lines\run_suite.py"
set "DPG_PY="
if defined DPG_PY310 set "DPG_PY=%DPG_PY310%"
if not defined DPG_PY if defined DPG_PY313 set "DPG_PY=%DPG_PY313%"
if not defined DPG_PY if exist "build\lines\cp313\tools\python.exe" set "DPG_PY=%CD%\build\lines\cp313\tools\python.exe"
if defined DPG_PY goto found
for %%P in (python.exe) do set "DPG_PY=%%~$PATH:P"
if defined DPG_PY goto found
where py.exe >nul 2>nul
if errorlevel 1 goto missing
py -3 -I -B -X utf8 "%DPG_RUNNER%" %*
goto done
:found
"%DPG_PY%" -I -B -X utf8 "%DPG_RUNNER%" %*
:done
set "rc=%ERRORLEVEL%"
popd
if "%~1"=="" pause
exit /b %rc%
:missing
echo Python 3.10 or 3.13 x64 is required.
popd
if "%~1"=="" pause
exit /b 2
