@echo off
rem Ouvre l interface de gestion des candidatures.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    call "%~dp0installer.bat"
    exit /b
)
echo Demarrage de l interface (laisser cette fenetre ouverte, la fermer pour arreter)...
".venv\Scripts\python.exe" -m alternance interface
echo.
echo L interface s est arretee. En cas d erreur ci-dessus, voir docs\mise-en-route.md, partie Depannage.
pause
