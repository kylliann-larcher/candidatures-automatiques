# Spécification : candidatures automatiques

Objectif : trouver chaque jour des entreprises du métier et des villes choisis, les ranger dans un Google Sheet (adresse, mail, téléphone), écrire une lettre de motivation personnalisée et passée au humanizer, l'envoyer depuis Gmail avec le CV, puis relancer et suivre les réponses. Coût : 0 €.

Langage : Python 3.12. Dépendances : `requests`, `PyYAML`, `pypdf`, `gspread`, `google-auth`, `google-auth-oauthlib`, `google-api-python-client`, `beautifulsoup4`, `pytest`. Rien d'autre sans raison écrite.

## 1. Configuration

- `config.yaml` (suivi par Git) : valeurs communes à tous (tailles d'entreprise, score, plafonds, calendrier des relances, modèle Claude). Modèle du fichier local : `config.local.example.yaml`.
- `metiers.yaml` (suivi par Git) : modèles de métiers (codes ROME et NAF) proposés par la page Configuration.
- Page Configuration (`configuration.py`, `configurer.html`, http://127.0.0.1:8765/configurer) : écrit `config.local.yaml` (ancienne version gardée en `.bak`), `data/cv.pdf`, `data/cv.md` et les fichiers de secrets, sans jamais renvoyer un secret au navigateur. L'interface s'y ouvre tant que la configuration est incomplète ; les commandes refusent alors de tourner.
- `config.local.yaml` (jamais commité) : profil (nom, mail, téléphone, portfolio, chemin du CV PDF, contrat, recherche, disponibilité, style), villes, rayon, métier et ses codes, exclusions (noms ou SIREN), ID du Google Sheet, `envoi.actif`.
- Les deux fichiers sont fusionnés au chargement, le local l'emporte.
- Secrets : dossier donné par la variable `ALTERNANCE_SECRETS`, sinon `.secrets/recherche-alternance/` d'un dossier parent s'il existe déjà, sinon `.secrets/` dans le projet (ignoré par Git). Contenu : `google-client.json` (client OAuth « application de bureau »), `google-token.json` (créé au premier `init`), `lba.env` (`LBA_API_KEY=...`). Ne jamais afficher ni journaliser ces valeurs.
- Fichier `STOP` à la racine du projet : s'il existe, aucune commande n'envoie de mail (les autres tournent).

## 2. Sources d'entreprises (`alternance/sources/`)

### 2a. La bonne alternance (`lba.py`)
- `GET https://api.apprentissage.beta.gouv.fr/api/job/v1/search` avec `latitude`, `longitude`, `radius` (km), `romes` (liste séparée par des virgules), `diploma` si configuré ; en-tête `Authorization: Bearer <LBA_API_KEY>`.
- Sans clé : journaliser « source LBA ignorée (pas de clé) » et continuer avec l'annuaire.
- La réponse contient `jobs` (offres) et `recruiters` (entreprises qui recrutent souvent en alternance). Le format exact n'est pas garanti : parseur tolérant (`dict.get` en cascade), et sauvegarde de la réponse brute dans `data/brut/lba-<ville>-<date>.json` pour pouvoir corriger le parseur.
- Champs à extraire si présents : nom, SIRET/SIREN, adresse, site web, téléphone, intitulé et lien de l'offre, code NAF.

### 2b. Annuaire des entreprises (`annuaire.py`)
- `GET https://recherche-entreprises.api.gouv.fr/search` sans clé ; paramètres `activite_principale` (codes NAF de la config, séparés par des virgules), `departement`, `tranche_effectif_salarie`, `etat_administratif=A`, `per_page=25`, `page`. Maximum 7 requêtes par seconde : attendre 0,2 s entre deux appels et réessayer avec pause sur un code 429.
- Utiliser `matching_etablissements` (l'établissement local), pas `siege` : un grand groupe a son siège à Paris mais un établissement à Aix. Garder l'établissement le plus proche d'une ville configurée et dans le rayon (distance haversine sur `latitude` / `longitude`).
- Exclure : `statut_diffusion` différent de `O`, `caractere_employeur` = `N`, section d'activité P (enseignement : ce sont des écoles), et les exclusions de la config.
- `opposition_diffusion_commerciale` : ce marqueur Sirene interdit la prospection commerciale à partir des données Sirene ; une candidature n'en est pas une. Les entreprises qui le portent (79 % de l'échantillon data/IA du 2026-12-17) sont gardées, sauf si `recherche.exclure_opposition_prospection` vaut `true`.
- Exemple réel de réponse : `tests/fixtures/annuaire_62.02A_13.json`.

### 2c. Fusion
- Clé unique : SIREN (9 chiffres). Une entreprise présente dans les deux sources garde les champs de l'annuaire (adresse, NAF) et ajoute ceux de LBA (offre, téléphone, site).
- Une entreprise déjà dans le Sheet n'est jamais recréée ; seuls les champs vides sont complétés.

## 3. Enrichissement mail et téléphone (`enrichir.py`)
1. Site web : celui de LBA ou celui saisi à la main s'il existe ; sinon le site officiel déclaré sur Wikidata pour ce SIREN ; sinon essai direct des adresses probables (`www.<nom>.fr`, `.com`, avec et sans tirets, formes juridiques retirées). Pas de moteur de recherche interrogé par le programme (interrogation automatisée refusée le 2026-12-17).
   - Vérification d'identité (ajout du 2026-12-17, après diagnostic : beaucoup de sites devinés étaient des homonymes, ex. mairie de Piana, domaines à vendre) : le site est `confirmé` si le SIREN y figure, `probable` si le code postal de l'établissement ou le nom complet (deux mots au moins) y figure, sinon `douteux`. Un site douteux ou à vendre ne fournit ni mail, ni téléphone, ni texte pour la lettre ; deviné, il n'est pas gardé ; la raison va dans Notes.
   - Lecture du site : pages contact et mentions légales, liens réels du site en priorité, plan du site (`sitemap.xml`), mails masqués par Cloudflare, échappés en JSON ou en entités HTML, liens `tel:` ; adresses d'exemple des formulaires (`nom@entreprise.fr`) ignorées. Une adresse gmail.com, orange.fr… publiée sur un site vérifié compte comme adresse générique.
   - OpenStreetMap : si le mail envoyable ou le téléphone manque, adresse de l'établissement géocodée (Base Adresse Nationale), puis lieu OSM portant le nom de l'entreprise à moins de 400 m (téléphone, mail, site).
   - Recherche web par Claude (`avancee`, à la demande ou en lot) : site, fiche Google, PagesJaunes, LinkedIn, sites d'emploi, annuaires ; chaque information avec sa source ; mail d'un site non vérifié ou hors domaine jamais envoyé automatiquement.
2. Pages lues (dans l'ordre, arrêt dès qu'un mail fiable est trouvé) : accueil, `/contact`, `/nous-contacter`, `/contactez-nous`, `/mentions-legales`, `/carrieres`, `/recrutement`, plus les liens internes dont le texte contient contact, mentions, carrière, recrutement, emploi.
3. Extraction : mails (regex, `mailto:`, forme « nom [at] domaine »), téléphones français (`0X XX XX XX XX`, `+33 X ...`), normalisés au format `04 91 00 00 00`.
4. Choix du mail, par priorité : recrutement@, rh@, jobs@, carriere(s)@, emploi@, talents@ ; puis contact@, info@, hello@, bonjour@ ; puis tout autre mail du même domaine que le site. Ignorer : noreply, no-reply, dpo, rgpd, privacy, webmaster, abuse, support technique, fichiers image (`.png@`), domaines d'hébergeur ou de constructeur de site (wix, sentry, example).
5. Colonne « Fiabilité mail » : `rh` (adresse recrutement), `générique` (contact@ du domaine), `autre`, `aucun`. Seuls `rh` et `générique` sont envoyés automatiquement.
6. Politesse : 1 requête par seconde au plus par domaine, délai 10 s, User-Agent générique `Mozilla/5.0 (compatible; recherche-alternance/1.0)`, pas plus de 8 pages par entreprise. Une erreur réseau ne bloque jamais le lot : on note « site injoignable » et on passe.

## 4. Score et ordre de contact (`score.py`)
- +50 offre d'alternance active (LBA), +25 « recruteur » LBA, +20 NAF cœur data (63.11Z, 62.01Z, 72.19Z) ; +10 autres NAF ; +10 taille 20 à 249 salariés ; +10 mail `rh` ; −10 par 10 km au-delà de 15 km de la ville. Les poids sont dans `config.yaml`.
- Les envois partent par score décroissant.

## 5. Google Sheet (`sheet.py`)
- Créé par `init` dans le Drive du candidat (nom : `sheet.nom`), ID écrit dans `config.local.yaml`.
- Onglet `Entreprises`, colonnes dans cet ordre : SIREN, Entreprise, Ville, Adresse, Distance (km), Secteur (NAF), Taille, Site web, Mail, Fiabilité mail, Téléphone, Source, Offre, Lien offre, Score, Statut, Date envoi, Relance 1, Relance 2, Dernière réponse, Fil Gmail, Notes, Mis à jour.
- Onglet `Journal` : date, heure, action, entreprise, résultat (une ligne par envoi, relance, réponse, erreur).
- Statuts : `à enrichir`, `sans mail` (aucune adresse fiable trouvée : le candidat peut en saisir une et passer la ligne en `prêt`), `à appeler` (téléphone trouvé, pas de mail envoyable), `prêt`, `lettre prête`, `lettre à revoir` (contrôle automatique échoué deux fois, raison dans Notes), `brouillon` (mode validation), `envoyé`, `relance 1`, `relance 2`, `sans réponse`, `réponse reçue`, `entretien`, `refus`, `mail invalide`, `exclu`. Le candidat peut changer un statut à la main : le code relit le Sheet avant chaque action et ne touche jamais à une ligne `exclu`, `entretien`, `refus` ou `réponse reçue`, ni à la colonne Notes.
- Écritures groupées (`batch_update`) pour rester sous les quotas de l'API.
- Mise en forme : en-tête figé, filtre, couleur par statut (mise en forme conditionnelle).

## 6. Lettres de motivation (`lettre.py`)
- Texte du CV : `init` extrait le PDF (pypdf) vers `data/cv.md` ; il se corrige dans la page Configuration.
- Génération par Claude Code en mode non interactif, avec l'abonnement (0 €) : `claude -p --model <config> --output-format json --tools "" --strict-mcp-config --no-session-persistence --system-prompt <court>`, consignes et données envoyées sur l'entrée standard (trop longues pour une ligne de commande Windows), lancé depuis un dossier temporaire pour ne charger aucun CLAUDE.md de projet. Recherche du binaire : d'abord `%USERPROFILE%\.vscode\extensions\anthropic.claude-code-*-win32-x64\resources\native-binary\claude.exe` (le plus récent), sinon `claude` dans le PATH.
- `prompts/lettre.md` et `prompts/recherche-avancee.md` contiennent des champs `{{recherche}}`, `{{disponibilite}}`, `{{un_contrat}}`, `{{style}}`, `{{a_savoir}}`, `{{accord}}`, remplis depuis le profil.
- Texte envoyé = `prompts/lettre.md` + `prompts/humanizer.md` + données : profil, CV, fiche entreprise (nom, ville, NAF, offre et son texte s'il y en a, extrait de la page d'accueil du site, 1 500 caractères au plus).
- Réponse attendue : JSON `{"objet": "...", "corps": "..."}`.
- Contrôle automatique avant d'accepter (`verifier_lettre`) : 120 à 230 mots ; aucun tiret long ou demi-cadratin ; nom de l'entreprise présent ; aucun chiffre, nom ou fait absent des données fournies (contrôle simple : chaque nombre de la lettre doit figurer dans l'invite) ; aucun mot de la liste interdite de `prompts/lettre.md`. Échec : une seule nouvelle tentative avec la raison, puis statut `lettre à revoir`.
- Lettre stockée dans `data/lettres/<SIREN>.json` (objet, corps, date, modèle), pas dans le Sheet (trop long) ; le Sheet garde l'objet dans Notes si vide.
- Signature ajoutée par le code (pas par le modèle) : prénom nom, téléphone, mail, portfolio.

## 7. Envoi et relances (`gmail.py`, `envoi.py`)
- API Gmail, scopes `gmail.modify`, `spreadsheets`, `drive.file` ; un seul client OAuth pour Gmail et Sheets.
- Garde-fous, tous obligatoires :
  - `envoi.actif` faux par défaut : `envoyer` et `relancer` créent alors des brouillons Gmail au lieu d'envoyer (mode validation) ;
  - plafond `envoi.plafond_jour` (12 par défaut) qui compte envois et relances ensemble, recompté depuis l'onglet Journal du jour ;
  - envois du lundi au vendredi entre `envoi.heure_debut` et `envoi.heure_fin` (8 h 30 à 11 h 30, heure de Paris), pause aléatoire de 90 à 300 s entre deux mails ;
  - une seule candidature par SIREN, jamais une adresse déjà utilisée ;
  - fichier `STOP` présent : aucun envoi ;
  - option `--dry-run` sur toute commande qui écrit : affiche ce qui serait fait.
- Candidature : objet de la lettre, corps + signature, CV PDF en pièce jointe, nom du fichier `CV_<Prénom>_<Nom>.pdf`. Enregistre l'ID du fil Gmail.
- Relances : réponse dans le même fil, `prompts/relance.md` (texte court fixe, pas d'appel à Claude) ; relance 1 à J+7 ouvrés, relance 2 à J+14 ouvrés, puis `sans réponse` à J+21. Les jours fériés français fixes sont exclus du calcul.
- Suivi (`suivre`) avant chaque envoi : pour chaque fil, un message reçu d'un autre expéditeur passe la ligne en `réponse reçue` (plus aucune relance) ; un retour `mailer-daemon` ou `postmaster` passe en `mail invalide`. Chaque réponse ajoute une ligne au Journal et le libellé Gmail `Candidatures/Réponse`.
- Toute réponse contenant « ne plus », « désinscri », « pas intéress » ou « stop » passe en `refus` : plus jamais de contact.

## 8. Commandes (`python -m alternance <commande>`)
| Commande | Effet |
|---|---|
| `init` | Connexion Google (navigateur), création du Sheet, extraction du CV, vérification de la clé LBA |
| `chercher` | Sources 2a et 2b, fusion, ajout au Sheet (statut `à enrichir`) |
| `enrichir [--limite N] [--revoir]` | Site, mail, téléphone (statut `prêt` si mail fiable, `à appeler` si téléphone seul, sinon `sans mail`) ; `--revoir` reprend les lignes `sans mail`, `à appeler`, `prêt` et `lettre prête` |
| `avancee [--limite N] [--siren S]` | Recherche web par Claude pour les lignes `sans mail` et `à appeler` (1 à 3 min chacune, abonnement Claude) |
| `lettres [--limite N]` | Lettres pour les lignes `prêt` les mieux notées (statut `lettre prête`) |
| `envoyer [--dry-run]` | Candidatures dans la limite du plafond |
| `relancer [--dry-run]` | Relances dues |
| `suivre` | Lecture des réponses Gmail |
| `tout` | `suivre`, `chercher` (le lundi seulement), `enrichir --limite 40`, `lettres --limite 15`, `relancer`, `envoyer` |
| `etat` | Résumé : nombre par statut, envois du jour, réponses |

- Journal texte dans `logs/AAAA-MM-JJ.log` (UTF-8), sans aucun secret.
- `planifier.ps1` : crée la tâche Windows « Recherche alternance » chaque jour ouvré à 9 h (`python -m alternance tout`), et `-Supprimer` pour l'enlever.

## 9. Tests (`pytest`, sans réseau)
Couvrir au minimum : extraction et choix des mails et téléphones (pages HTML en fixtures) ; distance et filtre de rayon ; parseur annuaire sur `tests/fixtures/annuaire_62.02A_13.json`, y compris l'exclusion `opposition_diffusion_commerciale` ; parseur LBA tolérant (fixture inventée minimale + réponse vide) ; fusion et dédoublonnage par SIREN ; calcul des dates de relance en jours ouvrés ; `verifier_lettre` (tirets, longueur, nombre inventé) ; plafond et fenêtre horaire d'envoi ; respect des statuts posés à la main. Les appels réseau, Gmail, Sheets et Claude sont simulés.

## 10. Hors périmètre
- Aucun like, message LinkedIn, ni candidature sur un site d'offres par robot.
- Aucun outil payant.
