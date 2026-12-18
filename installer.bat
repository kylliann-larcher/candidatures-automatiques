@echo off
rem Premiere installation : environnement Python du projet, puis page Configuration.
cd /d "%~dp0"
set "PY="
for %%P in ("py -3" "python" "python3") do if not defined PY (
    %%~P -c "import sys; sys.exit(sys.version_info[:2] < (3, 11))" >nul 2>nul && set "PY=%%~P"
)
if not defined PY (
    echo Python introuvable, ou trop ancien ^(il faut 3.11 ou plus^).
    echo Installe-le depuis https://www.python.org/downloads/ en cochant "Add python.exe to PATH",
    echo puis relance installer.bat.
    pause
    exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    echo Creation de l environnement Python...
    %PY% -m venv .venv || goto erreur
)
echo Installation des composants, une a deux minutes...
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt || goto erreur
echo Installation terminee.
if "%~1"=="/sans-interface" exit /b 0
call "%~dp0interface.bat"
exit /b 0

:erreur
echo.
echo L installation a echoue : verifie ta connexion internet, puis relance installer.bat.
pause
exit /b 1
