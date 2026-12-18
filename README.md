# Candidatures automatiques

Trouve des entreprises autour des villes que tu choisis, les range dans un Google Sheet avec adresse, mail et téléphone, écrit pour chacune une lettre personnalisée à partir de ton CV, l'envoie depuis ton Gmail, puis relance et suit les réponses. Pour une alternance, un stage ou un emploi, en France.

## Démarrer (Windows)

Il te faut :
- [Python 3.11 ou plus](https://www.python.org/downloads/) ;
- [Claude Code](https://code.claude.com/docs/fr/setup) avec un abonnement Claude : c'est lui qui écrit les lettres ;
- un compte Gmail.

1. Récupère le dépôt : bouton « Code » puis « Download ZIP » (décompresse-le), ou `git clone`.
2. Double-clique sur `installer.bat`. Il installe le nécessaire, puis ouvre la page **Configuration** dans ton navigateur.
3. Remplis la page : profil, métier, CV, villes, accès Google. Elle te dit ce qui manque.
4. Clique sur « Connecter mon compte Google ». Ton Google Sheet est créé, et l'interface est prête.

Ensuite, double-clique sur `interface.bat` pour la rouvrir. Guide détaillé : [docs/mise-en-route.md](docs/mise-en-route.md).

Sur Mac ou Linux (pas encore testé, et sans la tâche planifiée) :

```bash
python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m alternance interface
```

## Ce qui protège tes envois

- Au départ, le programme ne crée que des **brouillons** Gmail. C'est toi qui actives l'envoi automatique, après avoir relu des lettres.
- 12 mails par jour au plus, relances comprises, les jours ouvrés de 8 h 30 à 11 h 30.
- Une seule candidature par entreprise, jamais à celles que tu as exclues.
- Le bouton « Bloquer tous les envois » arrête tout.

## Où sont tes données

Rien de personnel n'est dans le dépôt. Git ignore ces fichiers, qui restent sur ton PC :

| Fichier | Contenu |
|---|---|
| `config.local.yaml` | tes réglages, écrits par la page Configuration |
| `data/` | ton CV, tes lettres, les textes lus sur les sites |
| `.secrets/` | tes accès Google et La bonne alternance |

Pour donner l'outil à quelqu'un, partage le dépôt GitHub, **jamais une copie de ton dossier** : elle contiendrait ces fichiers.

Le programme échange avec Google (ton Gmail et ton Sheet), avec Claude (ton CV et la fiche de l'entreprise, pour écrire la lettre) et avec les annuaires publics et les sites des entreprises.

## Adapter

- **Un autre métier** : ajoute un bloc dans `metiers.yaml`, ou choisis « Autre » dans la page Configuration et saisis les codes.
- **Le texte des lettres et des relances** : `prompts/lettre.md` et `prompts/relance.md`.
- **Les réglages avancés** (plafond, horaires, délais de relance, taille des entreprises) : copie le réglage de `config.yaml` dans `config.local.yaml` et change sa valeur. Ta version l'emporte.

## En ligne de commande

```powershell
.venv\Scripts\python.exe -m alternance --help    # toutes les commandes
.venv\Scripts\python.exe -m alternance tout      # ce que lance la tâche planifiée chaque matin
.venv\Scripts\python.exe -m pytest               # tests, sans réseau
```

Fonctionnement complet : [docs/specification.md](docs/specification.md). Licence MIT. Les règles d'écriture de `prompts/humanizer.md` viennent de [humanizer](https://github.com/blader/humanizer) (MIT, voir `prompts/humanizer.LICENSE`).
