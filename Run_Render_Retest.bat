@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0Run_Full_Tests.bat" --retest %*
set "rc=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %rc%
