"""Lettres de motivation : génération par Claude Code (abonnement, 0 €) puis contrôle."""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .config import RACINE, ErreurConfig
from .util import maintenant

DOSSIER = RACINE / "data" / "lettres"

INTERDITS = [
    "passionné", "dynamique", "motivé", "rigoureux", "je me permets de", "c'est avec un grand intérêt",
    "n'hésitez pas", "vivement", "valeur ajoutée", "synergie", "prestigieuse", "je suis convaincu que",
    "fort de", "en effet", "crucial", "essentiel", "incontournable", "innovant",
]


def trouver_claude() -> str:
    motif = os.path.expandvars(r"%USERPROFILE%\.vscode\extensions\anthropic.claude-code-*-win32-x64"
                               r"\resources\native-binary\claude.exe")
    candidats = sorted(glob.glob(motif), key=os.path.getmtime)
    if candidats:
        return candidats[-1]
    chemin = shutil.which("claude")
    if not chemin:
        raise ErreurConfig("Claude Code introuvable : impossible d'écrire les lettres (guide : docs/mise-en-route.md).")
    return chemin


def lire_cv() -> str:
    cv = RACINE / "data" / "cv.md"
    if not cv.exists():
        raise ErreurConfig("data/cv.md absent : lance `python -m alternance init` pour extraire le CV.")
    return cv.read_text(encoding="utf-8")


def construire_invite(l: dict, profil: dict, cv: str, texte_offre: str = "", accueil: str = "") -> str:
    lignes = [
        "## Candidat",
        f"Nom : {profil.get('prenom', '')} {profil.get('nom', '')}",
        f"Recherche : {profil.get('recherche', '')}, disponible {profil.get('disponibilite', '')}",
    ]
    if profil.get("rythme"):
        lignes.append(f"Rythme de l'alternance : {profil['rythme']}")
    if profil.get("ecole"):
        lignes.append(f"École : {profil['ecole']}")
    lignes += ["", "## CV", cv.strip(), "", "## Entreprise",
               f"Nom : {l.get('Entreprise', '')}", f"Ville : {l.get('Ville', '')}",
               f"Secteur (code NAF) : {l.get('Secteur (NAF)', '')}"]
    if l.get("Taille"):
        lignes.append(f"Taille : {l['Taille']} salariés")
    if l.get("Offre"):
        lignes.append(f"Offre publiée : {l['Offre']}")
    if texte_offre:
        lignes += ["Texte de l'offre :", texte_offre[:3000]]
    if accueil:
        lignes += ["Extrait de la page d'accueil de son site :", accueil[:1500]]
    return "\n".join(lignes)


UN_CONTRAT = {"alternance": "une alternance", "stage": "un stage", "emploi": "un emploi"}
STYLE_PAR_DEFAUT = "Vouvoiement, phrases courtes et directes, ton chaleureux sans flatterie."


def consigne(nom: str, profil: dict) -> str:
    """Lit prompts/<nom>.md et y place les réglages du candidat ({{recherche}}, {{style}}…)."""
    accord = profil.get("accord")
    valeurs = {
        "un_contrat": UN_CONTRAT.get(profil.get("contrat") or "alternance", "un emploi"),
        "recherche": profil.get("recherche") or "", "disponibilite": profil.get("disponibilite") or "",
        "style": (profil.get("style") or STYLE_PAR_DEFAUT).strip(),
        "a_savoir": (profil.get("a_savoir") or "Rien de particulier.").strip(),
        "accord": f"Accorde les adjectifs et participes qui parlent du candidat au {accord}." if accord else
                  "Le genre du candidat n'est pas précisé : choisis des tournures qui évitent de l'accorder.",
    }
    texte = (RACINE / "prompts" / f"{nom}.md").read_text(encoding="utf-8")
    return re.sub(r"\{\{(\w+)\}\}", lambda m: valeurs[m.group(1)], texte)


def consignes(profil: dict) -> str:
    return (consigne("lettre", profil) + "\n\n# Règles du humanizer\n\n"
            + (RACINE / "prompts" / "humanizer.md").read_text(encoding="utf-8"))


def _nombres(texte: str) -> set[str]:
    motif = r"\d{1,3}(?:[ \u202f\u00a0]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
    return {re.sub(r"[ \u202f\u00a0]", "", n).replace(",", ".") for n in re.findall(motif, texte)}


def verifier_lettre(lettre: dict, nom_entreprise: str, sources: str, cfg: dict) -> list[str]:
    """Rend la liste des problèmes (vide si la lettre est acceptable)."""
    pbs = []
    corps, objet = lettre.get("corps", ""), lettre.get("objet", "")
    if not corps or not objet:
        return ["objet ou corps manquant"]
    n = len(re.findall(r"\b\w+\b", corps))
    cl = cfg.get("lettre", {})
    if not cl.get("mots_min", 120) <= n <= cl.get("mots_max", 230):
        pbs.append(f"{n} mots (attendu {cl.get('mots_min', 120)} à {cl.get('mots_max', 230)})")
    if re.search("[—–]", corps + objet):
        pbs.append("tiret long ou demi-cadratin")
    mots_nom = [m for m in re.findall(r"\w+", re.sub(r"\(.*?\)", "", nom_entreprise).lower()) if len(m) >= 3]
    if mots_nom and not any(m in corps.lower() for m in mots_nom):
        pbs.append("nom de l'entreprise absent")
    bas = (corps + " " + objet).lower().replace("’", "'")
    pbs += [f"mot interdit : {m}" for m in INTERDITS if m in bas]
    inventes = _nombres(corps + " " + objet) - _nombres(sources)
    if inventes:
        pbs.append(f"nombre absent des données : {', '.join(sorted(inventes))}")
    return pbs


def extraire_json(texte: str) -> dict:
    debut, fin = texte.find("{"), texte.rfind("}")
    if debut < 0 or fin <= debut:
        raise ValueError("pas de JSON dans la réponse")
    return json.loads(texte[debut:fin + 1])


def appeler_claude(texte: str, modele: str, executer=subprocess.run) -> str:
    cmd = [trouver_claude(), "-p", "--model", modele, "--output-format", "json", "--tools", "",
           "--strict-mcp-config", "--no-session-persistence",
           "--system-prompt", "Tu rédiges des mails de candidature en français. Tu réponds uniquement en JSON."]
    with tempfile.TemporaryDirectory() as dossier:  # dossier vide : aucun CLAUDE.md de projet chargé
        res = executer(cmd, input=texte, capture_output=True, text=True, encoding="utf-8",
                       cwd=dossier, timeout=300)
    if res.returncode != 0:
        raise RuntimeError(f"claude a échoué (code {res.returncode})")
    sortie = json.loads(res.stdout)
    return sortie.get("result", "") if isinstance(sortie, dict) else str(sortie)


def generer(l: dict, cfg: dict, cv: str, texte_offre: str = "", accueil: str = "", appel=appeler_claude) -> tuple[dict | None, list[str]]:
    """Rend (lettre, problèmes). Une seule nouvelle tentative si le contrôle échoue."""
    invite = construire_invite(l, cfg["profil"], cv, texte_offre, accueil)
    regles = consignes(cfg["profil"])
    base = f"{regles}\n\n# Données\n\n{invite}\n\nRends uniquement le JSON demandé."
    sources = regles + "\n" + invite
    texte, pbs = base, []
    for _ in range(2):
        try:
            lettre = extraire_json(appel(texte, cfg["lettre"]["modele"]))
        except (ValueError, RuntimeError, subprocess.TimeoutExpired) as e:
            pbs = [f"génération impossible : {e}"]
            continue
        pbs = verifier_lettre(lettre, l.get("Entreprise", ""), sources, cfg)
        if not pbs:
            return lettre, []
        texte = base + "\n\nTa version précédente a été refusée pour : " + "; ".join(pbs) + ". Corrige ces points."
    return None, pbs


def signature(profil: dict) -> str:
    lignes = [f"{profil.get('prenom', '')} {profil.get('nom', '')}".strip(), profil.get("telephone", ""),
              profil.get("email", ""), profil.get("portfolio", "")]
    return "\n".join(x for x in lignes if x)


def enregistrer(siren: str, lettre: dict, modele: str) -> Path:
    DOSSIER.mkdir(parents=True, exist_ok=True)
    chemin = DOSSIER / f"{siren}.json"
    chemin.write_text(json.dumps(dict(lettre, date=maintenant().isoformat(timespec="minutes"), modele=modele),
                                 ensure_ascii=False, indent=1), encoding="utf-8")
    return chemin


def charger(siren: str) -> dict | None:
    chemin = DOSSIER / f"{siren}.json"
    return json.loads(chemin.read_text(encoding="utf-8")) if chemin.exists() else None
