"""API La bonne alternance (offres et recruteurs en alternance), clé gratuite requise."""
from __future__ import annotations

import json

import requests

from ..config import RACINE
from ..journal import log
from ..util import en_float, haversine, maintenant, normaliser_tel
from .annuaire import est_exclue

URL = "https://api.apprentissage.beta.gouv.fr/api/job/v1/search"


def _get(d, *chemins):
    """Première valeur non vide parmi des chemins « a.b.c » (format de l'API non garanti)."""
    for chemin in chemins:
        v = d
        for cle in chemin.split("."):
            if isinstance(v, dict):
                v = v.get(cle)
            elif isinstance(v, list) and cle.isdigit() and int(cle) < len(v):
                v = v[int(cle)]
            else:
                v = None
                break
        if v not in (None, "", [], {}):
            return v
    return None


def parser_item(item: dict, genre: str, ville_cfg: dict, exclusions: dict) -> dict | None:
    siret = str(_get(item, "workplace.siret", "company.siret", "siret", "identifier.siret") or "")
    siren = "".join(c for c in siret if c.isdigit())[:9]
    nom = _get(item, "workplace.brand", "workplace.name", "workplace.legal_name", "company.name", "name") or ""
    if len(siren) != 9 or not nom or est_exclue(nom, siren, exclusions):
        return None
    lat = en_float(_get(item, "workplace.location.geopoint.coordinates.1", "place.latitude", "latitude"))
    lon = en_float(_get(item, "workplace.location.geopoint.coordinates.0", "place.longitude", "longitude"))
    dist = haversine(lat, lon, ville_cfg["lat"], ville_cfg["lon"]) if lat is not None and lon is not None else None
    ligne = {
        "SIREN": siren,
        "Entreprise": str(nom),
        "Ville": str(_get(item, "workplace.location.city", "place.city") or ville_cfg["nom"]),
        "Adresse": str(_get(item, "workplace.location.address", "place.fullAddress", "address") or ""),
        "Distance (km)": f"{dist:.0f}" if dist is not None else "",
        "Secteur (NAF)": str(_get(item, "workplace.domain.naf.code", "company.naf.code", "naf.code") or ""),
        "Site web": str(_get(item, "workplace.website", "company.url", "website") or ""),
        "Téléphone": normaliser_tel(str(_get(item, "apply.phone", "contact.phone", "phone") or "")) or "",
        "Source": "lba-offre" if genre == "offre" else "lba-recruteur",
    }
    if genre == "offre":
        ligne["Offre"] = str(_get(item, "offer.title", "job.title", "title") or "")
        ligne["Lien offre"] = str(_get(item, "apply.url", "url") or "")
        ligne["_texte_offre"] = str(_get(item, "offer.description", "job.description", "description") or "")[:3000]
    return ligne


def lire_cle() -> str | None:
    from ..config import dossier_secrets, lire_env
    return lire_env(dossier_secrets() / "lba.env").get("LBA_API_KEY") or None


def chercher(cfg: dict, cle: str | None, session: requests.Session | None = None) -> list[dict]:
    if not cle:
        log("Source La bonne alternance ignorée (pas de clé dans lba.env).")
        return []
    rc = cfg["recherche"]
    if cfg["profil"].get("contrat", "alternance") != "alternance" or not rc.get("romes"):
        log("Source La bonne alternance ignorée (réservée aux recherches d'alternance avec des codes ROME).")
        return []
    s = session or requests.Session()
    brut = RACINE / "data" / "brut"
    brut.mkdir(parents=True, exist_ok=True)
    out: list[dict] = []
    for v in rc["villes"]:
        params = {"latitude": v["lat"], "longitude": v["lon"], "radius": rc["rayon_km"],
                  "romes": ",".join(rc["romes"])}
        if rc.get("diplome"):
            params["diploma"] = rc["diplome"]
        try:
            rep = s.get(URL, params=params, headers={"Authorization": f"Bearer {cle}"}, timeout=30)
        except requests.RequestException as e:
            log(f"LBA {v['nom']} : erreur réseau ({type(e).__name__}).")
            continue
        if rep.status_code != 200:
            log(f"LBA {v['nom']} : réponse {rep.status_code}.")
            continue
        donnees = rep.json()
        (brut / f"lba-{v['nom']}-{maintenant():%Y-%m-%d}.json").write_text(
            json.dumps(donnees, ensure_ascii=False, indent=1), encoding="utf-8")
        out += parser_reponse(donnees, v, cfg.get("exclusions", {}))
    log(f"La bonne alternance : {len(out)} entrées (offres et recruteurs).")
    return out


def parser_reponse(donnees: dict, ville_cfg: dict, exclusions: dict) -> list[dict]:
    out = []
    for genre, cle in (("offre", "jobs"), ("recruteur", "recruiters")):
        for item in (donnees or {}).get(cle) or []:
            if isinstance(item, dict):
                ligne = parser_item(item, genre, ville_cfg, exclusions)
                if ligne:
                    out.append(ligne)
    return out
