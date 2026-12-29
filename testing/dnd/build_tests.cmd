@echo off
setlocal
cd /d "%~dp0..\.." || exit /b 1
if not defined DPGS_DND_TEST_DIR set "DPGS_DND_TEST_DIR=build\dndwork"
if not exist "%DPGS_DND_TEST_DIR%" mkdir "%DPGS_DND_TEST_DIR%" || exit /b 1
if not defined VSCMD_VER (
  for /f "usebackq tokens=*" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do call "%%i\VC\Auxiliary\Build\vcvars64.bat"
)
cl /nologo /EHsc /std:c++17 /O2 testing\dnd\filter_test.cpp /Fo"%DPGS_DND_TEST_DIR%\filter_test.obj" /Fe"%DPGS_DND_TEST_DIR%\filter_test.exe" /link shell32.lib || exit /b 1
"%DPGS_DND_TEST_DIR%\filter_test.exe" || exit /b 1
cl /nologo /std:c++17 /EHsc /O2 /LD testing\dnd\source.cpp /Fo"%DPGS_DND_TEST_DIR%\source.obj" /Fe"%DPGS_DND_TEST_DIR%\source.dll" /link ole32.lib user32.lib uuid.lib || exit /b 1
cl /nologo /std:c++17 /EHsc /O2 /LD testing\dnd\shell_source.cpp /Fo"%DPGS_DND_TEST_DIR%\shell_source.obj" /Fe"%DPGS_DND_TEST_DIR%\shell_source.dll" /link ole32.lib user32.lib shell32.lib uuid.lib || exit /b 1
