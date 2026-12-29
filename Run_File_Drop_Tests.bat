@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not defined DPGS_PYTHON set "DPGS_PYTHON=python"
"%DPGS_PYTHON%" -I -B -X utf8 testing\dnd\verify.py %*
exit /b %errorlevel%
