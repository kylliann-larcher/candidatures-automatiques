"""Score de priorité d'une entreprise (les poids sont dans config.yaml)."""
from __future__ import annotations

from .util import en_float

TAILLES_20_249 = {"20 à 49", "50 à 99", "100 à 199", "200 à 249"}


def calculer(l: dict, cfg: dict) -> int:
    p, rc = cfg["score"], cfg["recherche"]
    sources = (l.get("Source") or "").split("+")
    s = 0
    if l.get("Offre") or "lba-offre" in sources:
        s += p["offre_active"]
    if "lba-recruteur" in sources:
        s += p["recruteur_lba"]
    naf = l.get("Secteur (NAF)") or ""
    if naf in rc.get("naf_coeur", []):
        s += p["naf_coeur"]
    elif naf in rc.get("naf_autres", []):
        s += p["naf_autre"]
    if l.get("Taille") in TAILLES_20_249:
        s += p["taille_20_249"]
    if l.get("Fiabilité mail") == "rh":
        s += p["mail_rh"]
    d = en_float(l.get("Distance (km)"))
    if d is not None and d > 15:
        s -= p["penalite_par_10km_apres_15"] * int((d - 15) // 10 + 1)
    return s
