# Cree (ou supprime avec -Supprimer) la tache Windows "Recherche alternance" :
# chaque jour ouvre a 9 h, lance ".venv\Scripts\python.exe -m alternance tout".
# Ce fichier reste en ASCII (Windows PowerShell 5.1 lit un script sans BOM en ANSI).
param([switch]$Supprimer, [string]$Heure = '09:00')

$ErrorActionPreference = 'Stop'
$nom = 'Recherche alternance'
$dossier = $PSScriptRoot

if ($Supprimer) {
    Unregister-ScheduledTask -TaskName $nom -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "Tache '$nom' supprimee."
    exit 0
}

$python = Join-Path $dossier '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw "Python du projet introuvable : $python (voir docs\mise-en-route.md)." }

$action = New-ScheduledTaskAction -Execute $python -Argument '-m alternance tout' -WorkingDirectory $dossier
$jours = 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'
$declencheur = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $jours -At $Heure
$reglages = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 3) -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries
Register-ScheduledTask -TaskName $nom -Action $action -Trigger $declencheur -Settings $reglages -Description 'Candidatures automatiques (recherche-alternance)' -Force | Out-Null
Write-Output "Tache '$nom' creee : jours ouvres a $Heure. Arret des envois : creer le fichier STOP dans $dossier."
