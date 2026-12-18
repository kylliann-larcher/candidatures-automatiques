"""Page Configuration : lit et écrit config.local.yaml, le CV et les accès, pour démarrer sans toucher au code."""
from __future__ import annotations

import base64
import io
import json
import re
import shutil

import yaml

from .config import RACINE, ErreurConfig, charger, dossier_secrets, manques

CHAMPS_PROFIL = ("prenom", "nom", "email", "telephone", "portfolio", "contrat", "recherche", "disponibilite",
                 "rythme", "ecole", "accord", "style", "a_savoir")
CHOIX = {"contrat": ("alternance", "stage", "emploi"), "accord": ("", "masculin", "féminin")}
ENTETE = ("# Réglages personnels (jamais commités), écrits par la page Configuration.\n"
          "# Modifiable à la main : modèle commenté dans config.local.example.yaml.\n")
RE_NAF, RE_ROME = re.compile(r"\d{2}\.\d{2}[A-Z]"), re.compile(r"[A-Z]\d{4}")


def metiers() -> dict:
    return yaml.safe_load((RACINE / "metiers.yaml").read_text(encoding="utf-8"))


def _claude_present() -> bool:
    from .lettre import trouver_claude
    try:
        return bool(trouver_claude())
    except ErreurConfig:
        return False


def etat() -> dict:
    """Tout ce que la page affiche. Les secrets ne sont jamais renvoyés, seulement leur présence."""
    from .sources.lba import lire_cle
    cfg, secrets = charger(), dossier_secrets()
    cv = RACINE / "data" / "cv.md"
    r = cfg["recherche"]
    return {
        "profil": {k: str(cfg["profil"].get(k) or "") for k in CHAMPS_PROFIL},
        "recherche": {k: r.get(k) for k in ("rayon_km", "villes", "metier", "romes", "naf_coeur", "naf_autres")},
        "exclusions": [str(x) for c in ("noms", "siren") for x in cfg["exclusions"].get(c) or []],
        "metiers": metiers(),
        "cv_texte": cv.read_text(encoding="utf-8") if cv.exists() else "",
        "manques": manques(cfg),
        "acces": {"claude": _claude_present(), "google_client": (secrets / "google-client.json").exists(),
                  "google": (secrets / "google-token.json").exists() and bool(cfg.get("sheet_id")),
                  "lba": bool(lire_cle())},
    }


def pret() -> bool:
    cfg = charger()
    return not manques(cfg) and bool(cfg.get("sheet_id")) and (dossier_secrets() / "google-token.json").exists()


def _codes(brut, motif: re.Pattern, nom: str) -> list[str]:
    codes = list(dict.fromkeys(str(c).strip().upper() for c in brut or [] if str(c).strip()))
    faux = [c for c in codes if not motif.fullmatch(c)]
    if faux:
        raise ErreurConfig(f"Code {nom} mal écrit : {', '.join(faux)}.")
    return codes


def _ville(v: dict) -> dict:
    try:
        out = {"nom": str(v["nom"]).strip(), "lat": round(float(v["lat"]), 4), "lon": round(float(v["lon"]), 4),
               "departement": str(v["departement"])}
    except (KeyError, TypeError, ValueError):
        raise ErreurConfig("Ville incomplète : choisis-la dans la liste proposée.")
    if not out["nom"] or not re.fullmatch(r"\d{2,3}|2[AB]", out["departement"]):
        raise ErreurConfig("Ville incomplète : choisis-la dans la liste proposée.")
    return out


def _ecrire_local(local: dict) -> None:
    fichier = RACINE / "config.local.yaml"
    if fichier.exists():
        shutil.copy2(fichier, RACINE / "config.local.yaml.bak")
    fichier.write_text(ENTETE + yaml.safe_dump(local, allow_unicode=True, sort_keys=False, width=1000),
                       encoding="utf-8")


def _lire_local() -> dict:
    fichier = RACINE / "config.local.yaml"
    return (yaml.safe_load(fichier.read_text(encoding="utf-8")) or {}) if fichier.exists() else {}


def enregistrer(d: dict) -> None:
    """Remplace les réglages de la page et garde tous les autres (Sheet, envoi, réglages avancés)."""
    profil = {k: str((d.get("profil") or {}).get(k) or "").strip() for k in CHAMPS_PROFIL}
    for k, valeurs in CHOIX.items():
        if profil[k] not in valeurs:
            raise ErreurConfig(f"Valeur inconnue pour {k} : {profil[k]}.")
    if profil["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", profil["email"]):
        raise ErreurConfig("Adresse mail mal écrite.")
    r = d.get("recherche") or {}
    try:
        rayon = int(r.get("rayon_km") or 25)
    except (TypeError, ValueError):
        raise ErreurConfig("Rayon invalide.")
    recherche = {"rayon_km": min(100, max(1, rayon)), "villes": [_ville(v) for v in r.get("villes") or []],
                 "metier": str(r.get("metier") or ""), "romes": _codes(r.get("romes"), RE_ROME, "ROME"),
                 "naf_coeur": _codes(r.get("naf_coeur"), RE_NAF, "NAF"),
                 "naf_autres": _codes(r.get("naf_autres"), RE_NAF, "NAF")}
    exclusions: dict = {"noms": [], "siren": []}
    for x in d.get("exclusions") or []:
        x = str(x).strip()
        if x:
            chiffres = x.replace(" ", "")
            exclusions["siren" if re.fullmatch(r"\d{9}", chiffres) else "noms"].append(
                chiffres if re.fullmatch(r"\d{9}", chiffres) else x)

    local = _lire_local()
    local["profil"] = {**(local.get("profil") or {}), **profil}
    local["recherche"] = {**(local.get("recherche") or {}), **recherche}
    local["exclusions"] = exclusions
    local.setdefault("sheet_id", "")
    local["envoi"] = {"actif": False, **(local.get("envoi") or {})}
    # `actif` en premier : ecrire_envoi_actif le cherche juste sous « envoi: ».
    local["envoi"] = {"actif": bool(local["envoi"].pop("actif")), **local["envoi"]}
    _ecrire_local(local)
    if isinstance(d.get("cv_texte"), str) and d["cv_texte"].strip():
        _ecrire_cv(d["cv_texte"])


def _ecrire_cv(texte: str) -> None:
    f = RACINE / "data" / "cv.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    if f.exists() and f.read_text(encoding="utf-8") != texte:
        shutil.copy2(f, f.with_name("cv.ancien.md"))
    f.write_text(texte, encoding="utf-8")


def recevoir_cv(contenu_b64: str) -> str:
    """Range le PDF dans data/cv.pdf et rend son texte (vide si le PDF est une image)."""
    from pypdf import PdfReader
    octets = base64.b64decode(contenu_b64)
    try:
        texte = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(octets)).pages).strip()
    except Exception as e:
        raise ErreurConfig(f"Ce fichier n'est pas un PDF lisible ({type(e).__name__}).")
    pdf = RACINE / "data" / "cv.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(octets)
    local = _lire_local()
    local["profil"] = {**(local.get("profil") or {}), "cv_pdf": "data/cv.pdf"}
    _ecrire_local(local)
    if texte:
        _ecrire_cv(texte)
    return texte


def recevoir_client_google(texte: str) -> None:
    try:
        installe = (json.loads(texte) or {}).get("installed") or {}
    except (ValueError, AttributeError):
        installe = {}
    if not installe.get("client_id"):
        raise ErreurConfig("Ce n'est pas le bon fichier : il faut le JSON d'un client de type « Application de bureau ».")
    if not installe.get("client_secret"):
        raise ErreurConfig("Ce JSON n'a pas de code secret : Google ne le donne qu'à la création. Ajoute un code "
                           "secret au client et télécharge le JSON aussitôt.")
    dossier = dossier_secrets()
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / "google-client.json").write_text(texte, encoding="utf-8")


def enregistrer_cle_lba(cle: str) -> None:
    cle = cle.strip()
    if not cle or re.search(r"\s", cle):
        raise ErreurConfig("Clé vide ou mal copiée.")
    dossier = dossier_secrets()
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / "lba.env").write_text(f"LBA_API_KEY={cle}\n", encoding="utf-8")
