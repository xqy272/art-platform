@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if not exist ".venv-art\Scripts\python.exe" goto :setup_required
if not exist "art_workbench\web\dist\index.html" goto :setup_required
".venv-art\Scripts\python.exe" -X utf8 -m art_workbench serve --open %*
set "workbench_exit=%errorlevel%"
popd
exit /b %workbench_exit%

:setup_required
>&2 echo Run setup.ps1 from this project directory before starting the browser client.
popd
exit /b 1
