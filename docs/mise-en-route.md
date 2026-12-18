# Mise en route

## 1. Installer
1. Installe [Python](https://www.python.org/downloads/) (3.11 ou plus) en cochant « Add python.exe to PATH ».
2. Installe [Claude Code](https://code.claude.com/docs/fr/setup), lance `claude` une fois dans un terminal et connecte-toi.
3. Double-clique sur `installer.bat`. La page Configuration s'ouvre ; sinon, va sur http://127.0.0.1:8765/configurer.

La fenêtre noire fait tourner le programme : garde-la ouverte.

## 2. Remplir la page Configuration
Profil, recherche, CV, villes, façon d'écrire, entreprises à exclure (ton employeur actuel, par exemple). Relis le texte extrait du CV : les lettres ne s'appuient que sur lui. Clique sur « Enregistrer ».

## 3. Donner l'accès à Google (gratuit)
1. https://console.cloud.google.com : crée un projet.
2. « API et services » > « Bibliothèque » : active Gmail API, Google Sheets API, Google Drive API.
3. « Écran de consentement OAuth » : type Externe, un nom, et ton adresse Gmail comme utilisateur test.
4. « Clients » > « Créer un client » > type « Application de bureau ». Télécharge le JSON **dans la fenêtre qui s'ouvre juste après la création** : Google n'y met le code secret qu'à ce moment-là. Pour un client existant : ouvre-le, « Ajouter un code secret », et télécharge aussitôt.
5. Dans la page Configuration, donne ce fichier puis clique sur « Connecter mon compte Google ». Google affiche « application non validée » : c'est normal pour un outil personnel, clique sur « Paramètres avancés » puis « Accéder à… », et coche toutes les autorisations.

Tant que l'application Google reste en mode « Test », l'accès expire au bout de 7 jours : reviens dans la page Configuration et clique sur le bouton Google. Passer l'application « En production » (bouton « Publier l'application ») évite cette limite, si Google te le propose sans demander de page d'accueil.

## 4. La bonne alternance (facultatif, pour une alternance)
1. Crée un compte sur https://api.apprentissage.beta.gouv.fr et génère un jeton d'API.
2. Colle-le dans la page Configuration.

Sans ce jeton, le programme utilise l'annuaire officiel des entreprises, sans les offres d'alternance publiées.

## 5. Les premières lettres
Dans l'interface, dans cet ordre :
1. « Chercher des entreprises » ;
2. « Trouver les mails » (20 pour commencer) ;
3. « Écrire les lettres » (3 pour commencer) ;
4. « Envoyer les candidatures » : en mode brouillons, les mails attendent dans Gmail.

Relis les brouillons. Si une lettre ne te ressemble pas, précise « Ta façon d'écrire » dans la page Configuration et recommence.

## 6. Passer en automatique
1. Quand les lettres te vont, active l'interrupteur « Envoi automatique » de l'interface.
2. Pour que tout se lance seul les jours ouvrés à 9 h, ouvre PowerShell dans ce dossier : `powershell -ExecutionPolicy Bypass -File planifier.ps1` (ajoute `-Supprimer` pour arrêter). Le PC doit être allumé.

Arrêt immédiat : bouton « Bloquer tous les envois », ou un fichier vide nommé `STOP` dans ce dossier.

## Ce qu'il faut savoir
- Une entreprise sans adresse fiable passe en `sans mail` ou `à appeler` : son site et son téléphone restent dans le Sheet. Tu peux saisir un mail trouvé ailleurs et remettre la ligne en `prêt`.
- Une lettre refusée deux fois par le contrôle automatique passe en `lettre à revoir`, avec la raison dans Notes.
- Statuts à poser toi-même quand ça avance : `entretien`, `refus`, `exclu` (le programme ne touche plus jamais ces lignes).
- La page Configuration garde la version précédente de tes réglages dans `config.local.yaml.bak`.

## Dépannage
| Message | Que faire |
|---|---|
| « Python introuvable » | Installe Python en cochant « Add python.exe to PATH », puis relance `installer.bat` |
| « Claude Code introuvable » | Installe-le, connecte-toi avec `claude`, puis relance `interface.bat` |
| « Accès Google absent ou expiré » | Page Configuration, bouton Google |
| « n'a pas de code secret » | Ajoute un code secret au client Google et télécharge le JSON aussitôt |
| La page ne répond plus | Ferme la fenêtre noire et relance `interface.bat` |
