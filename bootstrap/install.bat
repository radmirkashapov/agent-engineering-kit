@echo off
setlocal DisableDelayedExpansion
set "PYTHONUTF8=1"
python "%~dp0install_windows.py"
exit /b %errorlevel%
