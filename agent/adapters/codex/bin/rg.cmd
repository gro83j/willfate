@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "PYTHON_BIN=%DESTINY_RG_GUARD_PYTHON%"
if not defined PYTHON_BIN set "PYTHON_BIN=python"
"%PYTHON_BIN%" "%SCRIPT_DIR%rg_guard.py" %*
exit /b %ERRORLEVEL%
