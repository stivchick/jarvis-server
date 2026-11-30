@echo off
cd /d "%~dp0"
set "PY="
for %%V in (3.14 3.13 3.12 3.11 3.10) do call :try py -%%V
call :try py -3
call :try python
if not defined PY goto nopython
echo Using: %PY%
%PY% --version
%PY% -m venv --clear .venv || goto fail
.venv\Scripts\python -m pip install -r requirements.txt || goto fail
if not exist .env copy .env.example .env
if not exist config.json copy config.example.json config.json
if not exist "%USERPROFILE%\Documents\Assistant" mkdir "%USERPROFILE%\Documents\Assistant"
echo.
echo Done. Check .env, then run start.bat
notepad .env
pause
exit /b 0

:try
if defined PY exit /b 0
%* -c "import sys, venv; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && set "PY=%*"
exit /b 0

:nopython
echo Python 3.10 or newer was not found.
echo Install Python 3.13 from https://www.python.org/downloads/
echo In the installer, tick "Add python.exe to PATH". Then run install.bat again.
pause
exit /b 1

:fail
echo.
echo Installation failed. Take a screenshot of this window.
pause
exit /b 1
