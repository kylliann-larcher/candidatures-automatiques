"""Fusion des sources par SIREN et mise à jour du Sheet sans écraser l'existant."""
from __future__ import annotations

from .sheet import COLONNES, STATUTS_PROTEGES

# Colonnes que la recherche peut remplir ; les autres appartiennent au suivi.
COLONNES_RECHERCHE = ["Entreprise", "Ville", "Adresse", "Distance (km)", "Secteur (NAF)", "Taille",
                      "Site web", "Téléphone", "Offre", "Lien offre"]


def fusionner(*listes: list[dict]) -> list[dict]:
    """La première liste (annuaire) l'emporte ; les suivantes complètent les champs vides."""
    par_siren: dict[str, dict] = {}
    for liste in listes:
        for e in liste:
            s = e["SIREN"]
            if s not in par_siren:
                par_siren[s] = dict(e)
                continue
            cible = par_siren[s]
            for k, v in e.items():
                if k == "Source":
                    sources = cible.get("Source", "").split("+")
                    if v and v not in sources:
                        cible["Source"] = "+".join(x for x in sources + [v] if x)
                elif v and not cible.get(k):
                    cible[k] = v
    return list(par_siren.values())


def preparer_ecritures(existantes: list[dict], nouvelles: list[dict]) -> tuple[list[dict], list[tuple[int, dict]]]:
    """Rend (lignes à ajouter, changements (numéro, champs) pour les lignes déjà là)."""
    par_siren = {l["SIREN"]: l for l in existantes if l.get("SIREN")}
    ajouts, changements = [], []
    for e in nouvelles:
        l = par_siren.get(e["SIREN"])
        if l is None:
            ajouts.append({k: v for k, v in e.items() if k in COLONNES})
            continue
        if l.get("Statut") in STATUTS_PROTEGES:
            continue
        champs = {k: e[k] for k in COLONNES_RECHERCHE if e.get(k) and not l.get(k)}
        sources = [x for x in l.get("Source", "").split("+") if x]
        for x in e.get("Source", "").split("+"):
            if x and x not in sources:
                sources.append(x)
        if "+".join(sources) != l.get("Source", ""):
            champs["Source"] = "+".join(sources)
        if champs:
            changements.append((l["_ligne"], champs))
    return ajouts, changements
