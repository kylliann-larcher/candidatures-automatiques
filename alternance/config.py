"""Chargement de config.yaml + config.local.yaml, chemins et secrets."""
from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

RACINE = Path(__file__).resolve().parent.parent


class ErreurConfig(Exception):
    """Problème de réglage ou d'accès : message clair, sans trace."""


def _fusion(base: dict, ajout: dict) -> dict:
    out = dict(base)
    for k, v in (ajout or {}).items():
        out[k] = _fusion(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def charger(racine: Path = RACINE) -> dict:
    with open(racine / "config.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    local = racine / "config.local.yaml"
    if local.exists():
        with open(local, encoding="utf-8") as f:
            cfg = _fusion(cfg, yaml.safe_load(f) or {})
    cfg.setdefault("profil", {})
    cfg.setdefault("exclusions", {"noms": [], "siren": []})
    cfg.setdefault("envoi", {}).setdefault("actif", False)
    cv = cfg["profil"].get("cv_pdf")
    if cv and not Path(cv).is_absolute():
        cfg["profil"]["cv_pdf"] = str(racine / cv)
    return cfg


def manques(cfg: dict) -> list[str]:
    """Réglages indispensables encore vides (la page Configuration les demande)."""
    p, r = cfg["profil"], cfg["recherche"]
    noms = {"prenom": "prénom", "nom": "nom", "email": "adresse Gmail", "recherche": "ce que tu cherches",
            "disponibilite": "disponibilité"}
    out = [libelle for cle, libelle in noms.items() if not p.get(cle)]
    if not p.get("cv_pdf") or not Path(p["cv_pdf"]).exists():
        out.append("CV en PDF")
    if not r.get("villes"):
        out.append("au moins une ville")
    if not r.get("naf_coeur") and not r.get("naf_autres"):
        out.append("métier")
    return out


def dossier_secrets() -> Path:
    """ALTERNANCE_SECRETS, sinon le dossier commun d'un espace de travail parent s'il existe déjà, sinon .secrets/ ici."""
    env = os.environ.get("ALTERNANCE_SECRETS")
    if env:
        return Path(env)
    for parent in RACINE.parents:
        if (parent / ".secrets" / "recherche-alternance").is_dir():
            return parent / ".secrets" / "recherche-alternance"
    return RACINE / ".secrets"


def lire_env(fichier: Path) -> dict:
    """Lit un fichier CLE=valeur. Les valeurs ne sont jamais affichées."""
    out = {}
    if fichier.exists():
        for ligne in fichier.read_text(encoding="utf-8").splitlines():
            if "=" in ligne and not ligne.lstrip().startswith("#"):
                k, v = ligne.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def stop_actif(racine: Path = RACINE) -> bool:
    return (racine / "STOP").exists()


def ecrire_sheet_id(sheet_id: str, racine: Path = RACINE) -> None:
    """Écrit l'ID du Sheet dans config.local.yaml en gardant les commentaires."""
    local = racine / "config.local.yaml"
    texte = local.read_text(encoding="utf-8") if local.exists() else ""
    if re.search(r"(?m)^sheet_id:", texte):
        texte = re.sub(r'(?m)^sheet_id:.*$', f'sheet_id: "{sheet_id}"', texte)
    else:
        texte = texte.rstrip() + f'\nsheet_id: "{sheet_id}"\n'
    local.write_text(texte, encoding="utf-8")


def ecrire_envoi_actif(actif: bool, racine: Path = RACINE) -> None:
    """Bascule envoi.actif dans config.local.yaml en gardant les commentaires."""
    local = racine / "config.local.yaml"
    texte = local.read_text(encoding="utf-8")
    nouveau, n = re.subn(r"(?m)^(envoi:[ \t]*\r?\n[ \t]+actif:)[ \t]*\w+", rf"\g<1> {'true' if actif else 'false'}", texte)
    if n != 1:
        raise ErreurConfig("config.local.yaml : bloc « envoi: / actif: » introuvable.")
    local.write_text(nouveau, encoding="utf-8")
