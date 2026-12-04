@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if exist "desktop-app\ArtWorkbench.exe" goto :bundle
if not exist ".venv-art\Scripts\python.exe" goto :install
".venv-art\Scripts\python.exe" -c "import PySide6" >nul 2>&1
if errorlevel 1 goto :install
".venv-art\Scripts\python.exe" -X utf8 -m art_workbench.desktop %*
set "workbench_exit=%errorlevel%"
popd
exit /b %workbench_exit%

:bundle
start "" "%~dp0desktop-app\ArtWorkbench.exe" %*
popd
exit /b 0

:install
>&2 echo Run setup.ps1 -DesktopOnly to install the Qt desktop client.
popd
exit /b 1
