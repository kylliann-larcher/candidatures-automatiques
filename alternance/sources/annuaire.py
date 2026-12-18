"""Annuaire officiel des entreprises (recherche-entreprises.api.gouv.fr), sans clé."""
from __future__ import annotations

import re
import time

import requests

from ..journal import log
from ..util import en_float, haversine

URL = "https://recherche-entreprises.api.gouv.fr/search"

TAILLES = {
    "11": "10 à 19", "12": "20 à 49", "21": "50 à 99", "22": "100 à 199", "31": "200 à 249",
    "32": "250 à 499", "41": "500 à 999", "42": "1 000 à 1 999", "51": "2 000 à 4 999",
    "52": "5 000 à 9 999", "53": "10 000 et plus",
}


def est_exclue(nom: str, siren: str, exclusions: dict) -> bool:
    nom_bas = (nom or "").lower()
    if siren and siren in {str(s) for s in exclusions.get("siren") or []}:
        return True
    return any(n and n.lower() in nom_bas for n in exclusions.get("noms") or [])


def parser_resultat(r: dict, villes: list[dict], rayon_km: float, exclusions: dict,
                    exclure_opposition: bool = False) -> dict | None:
    """Une entreprise de l'API -> ligne du Sheet, ou None si elle est exclue ou trop loin."""
    if exclure_opposition and r.get("opposition_diffusion_commerciale"):
        return None
    if r.get("statut_diffusion", "O") != "O" or r.get("section_activite_principale") == "P":
        return None
    nom = r.get("nom_complet") or r.get("nom_raison_sociale") or ""
    siren = str(r.get("siren") or "")
    if not siren or est_exclue(nom, siren, exclusions):
        return None
    etabs = [e for e in (r.get("matching_etablissements") or []) if e.get("etat_administratif", "A") == "A"]
    if not etabs and r.get("siege"):
        etabs = [r["siege"]]
    meilleur, dist_min, ville_cfg = None, None, None
    for e in etabs:
        if e.get("caractere_employeur") == "N":
            continue
        lat, lon = en_float(e.get("latitude")), en_float(e.get("longitude"))
        if lat is None or lon is None:
            continue
        for v in villes:
            d = haversine(lat, lon, v["lat"], v["lon"])
            if dist_min is None or d < dist_min:
                meilleur, dist_min, ville_cfg = e, d, v
    if meilleur is None or dist_min > rayon_km:
        return None
    ville = meilleur.get("libelle_commune") or ville_cfg["nom"]
    ville = re.sub(r"\s+\d+\S*(\s+arrondissement)?$", "", ville, flags=re.I).strip().replace(" ", "-").title()
    return {
        "SIREN": siren,
        "Entreprise": nom,
        "Ville": ville,
        "Adresse": meilleur.get("adresse") or "",
        "Distance (km)": f"{dist_min:.0f}",
        "Secteur (NAF)": meilleur.get("activite_principale") or r.get("activite_principale") or "",
        "Taille": TAILLES.get(str(r.get("tranche_effectif_salarie") or ""), ""),
        "Source": "annuaire",
    }


def chercher(cfg: dict, session: requests.Session | None = None, pause: float = 0.2) -> list[dict]:
    rc = cfg["recherche"]
    s = session or requests.Session()
    departements = sorted({v["departement"] for v in rc["villes"]})
    nafs = list(rc.get("naf_coeur", [])) + list(rc.get("naf_autres", []))
    trouvees: dict[str, dict] = {}
    for dep in departements:
        villes_dep = [v for v in rc["villes"] if v["departement"] == dep]
        for naf in nafs:
            for page in range(1, int(rc.get("pages_max_par_requete", 10)) + 1):
                params = {"activite_principale": naf, "departement": dep, "etat_administratif": "A",
                          "tranche_effectif_salarie": ",".join(rc["tranches_effectif"]),
                          "per_page": 25, "page": page}
                donnees = _get(s, params, pause)
                if donnees is None:
                    break
                for r in donnees.get("results", []):
                    ligne = parser_resultat(r, villes_dep, rc["rayon_km"], cfg.get("exclusions", {}),
                                             bool(rc.get("exclure_opposition_prospection")))
                    if ligne and ligne["SIREN"] not in trouvees:
                        trouvees[ligne["SIREN"]] = ligne
                if page >= int(donnees.get("total_pages") or 1):
                    break
    log(f"Annuaire : {len(trouvees)} entreprises dans le rayon.")
    return list(trouvees.values())


def _get(s: requests.Session, params: dict, pause: float) -> dict | None:
    for essai in range(4):
        time.sleep(pause)
        try:
            rep = s.get(URL, params=params, timeout=20)
        except requests.RequestException as e:
            log(f"Annuaire : erreur réseau ({type(e).__name__}), essai {essai + 1}.")
            time.sleep(2)
            continue
        if rep.status_code == 429:
            time.sleep(2 * (essai + 1))
            continue
        if rep.status_code != 200:
            log(f"Annuaire : réponse {rep.status_code} pour NAF {params['activite_principale']}.")
            return None
        return rep.json()
    return None
