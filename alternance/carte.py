"""Carte : entreprises autour d'un point (annuaire officiel, endpoint near_point, sans clé).

La page `carte.html` envoie un point et un rayon ; on rend les établissements ouverts et employeurs,
avec de quoi les placer sur la carte et les ajouter au Sheet (`avancee.nouvelle_ligne`).
"""
from __future__ import annotations

import re
import time

import requests

from .sources.annuaire import TAILLES, est_exclue
from .util import en_float, haversine, ville_la_plus_proche

URL = "https://recherche-entreprises.api.gouv.fr/near_point"
RAYON_MAX_KM = 20  # l'API accepte 50 km, mais au-delà la liste devient illisible
PAGES_PAR_APPEL = 4  # pages de 25 lues au plus par clic, pour garder une réponse en quelques secondes

# Libellés courts des codes NAF les plus probables (les autres s'affichent en code).
NAF = {
    "62.01Z": "Programmation informatique", "62.02A": "Conseil en systèmes informatiques",
    "62.02B": "Maintenance de systèmes informatiques", "62.03Z": "Gestion d'installations informatiques",
    "62.09Z": "Autres services informatiques", "63.11Z": "Traitement de données, hébergement",
    "63.12Z": "Portails internet", "58.29A": "Édition de logiciels système et de réseau",
    "58.29B": "Édition de logiciels outils de développement", "58.29C": "Édition de logiciels applicatifs",
    "72.19Z": "Recherche-développement scientifique", "70.22Z": "Conseil pour les affaires et la gestion",
    "73.20Z": "Études de marché et sondages", "71.12B": "Ingénierie, études techniques",
    "64.19Z": "Banque", "65.12Z": "Assurance", "66.19B": "Services financiers", "61.10Z": "Télécommunications",
    "26.20Z": "Fabrication d'ordinateurs", "73.11Z": "Agences de publicité", "82.99Z": "Services aux entreprises",
    "73.12Z": "Régie publicitaire", "69.20Z": "Expertise comptable", "69.10Z": "Activités juridiques",
    "71.11Z": "Architecture", "71.12A": "Géomètres", "71.20B": "Analyses, essais et inspections techniques",
    "74.90B": "Activités spécialisées diverses", "70.10Z": "Siège social", "64.20Z": "Holding",
    "64.92Z": "Crédit", "65.11Z": "Assurance vie", "66.12Z": "Courtage de valeurs", "66.22Z": "Courtage d'assurance",
    "35.11Z": "Production d'électricité", "35.14Z": "Commerce d'électricité", "35.22Z": "Distribution de gaz",
    "49.41A": "Transport routier de fret", "52.29B": "Affrètement et organisation des transports",
    "52.10B": "Entreposage", "50.20Z": "Transport maritime de fret", "51.10Z": "Transport aérien",
    "86.10Z": "Activités hospitalières", "46.51Z": "Commerce de gros informatique", "47.11F": "Hypermarchés",
    "84.11Z": "Administration publique", "30.30Z": "Construction aéronautique et spatiale",
    "21.20Z": "Fabrication de médicaments", "27.90Z": "Fabrication d'équipements électriques",
    "33.20C": "Installation d'équipements industriels", "68.20B": "Location de biens immobiliers",
    "68.31Z": "Agences immobilières", "78.10Z": "Agences de placement", "78.20Z": "Travail temporaire",
}
PETITES = ["00", "01", "02", "03"]  # 0 à 9 salariés

# Grands secteurs INSEE (sections NAF) : libellé de chaque point, et filtre `secteur = "section:K"`.
# La carte montre tous les secteurs par défaut ; le filtre se choisit dans la page.
SECTIONS = {
    "A": "Agriculture et pêche", "B": "Industries extractives", "C": "Industrie", "D": "Énergie",
    "E": "Eau, déchets, environnement", "F": "Construction", "G": "Commerce", "H": "Transport et logistique",
    "I": "Hôtellerie et restauration", "J": "Information et communication", "K": "Banque et assurance",
    "L": "Immobilier", "M": "Conseil, ingénierie, recherche", "N": "Services aux entreprises",
    "O": "Administration publique", "P": "Enseignement", "Q": "Santé et action sociale",
    "R": "Culture, sport et loisirs", "S": "Autres services", "T": "Particuliers employeurs",
    "U": "Organisations internationales",
}


def secteurs(choix: str, cfg: dict) -> list[str]:
    """« coeur » : secteurs prioritaires ; « numerique » : tous les codes NAF configurés ; « tous » ou une section : aucun code NAF."""
    rc = cfg["recherche"]
    if choix == "coeur":
        return list(rc.get("naf_coeur", []))
    if choix == "tous" or section(choix):
        return []
    return list(rc.get("naf_coeur", [])) + list(rc.get("naf_autres", []))


def section(choix: str) -> str:
    """Lettre de section pour « section:K », sinon chaîne vide."""
    lettre = choix[8:] if choix.startswith("section:") else ""
    return lettre if lettre in SECTIONS else ""


def tailles(petites: bool, cfg: dict) -> list[str]:
    t = list(cfg["recherche"]["tranches_effectif"])
    return PETITES + t if petites else t


def _ville(brut: str) -> str:
    v = re.sub(r"\s+\d+\S*(\s+arrondissement)?$", "", brut or "", flags=re.I).strip()
    return v.replace(" ", "-").title()


def _dirigeants(r: dict) -> list[str]:
    """Personnes physiques qui dirigent (nom et fonction seulement, jamais la date de naissance)."""
    out = []
    for d in r.get("dirigeants") or []:
        if d.get("type_dirigeant") != "personne physique" or "commissaire" in (d.get("qualite") or "").lower():
            continue
        prenom = (d.get("prenoms") or "").split(" ")[0].title()
        nom = " ".join(x for x in (prenom, (d.get("nom") or "").title()) if x)
        if nom:
            q = d.get("qualite") or ""
            out.append(f"{nom} ({q})" if q and q.lower() != "autre" else nom)
    return out[:3]


def parser(r: dict, lat: float, lon: float, rayon_km: float, cfg: dict, tailles_ok: list[str]) -> dict | None:
    """Une entreprise de l'API -> point de la carte, ou None (fermée, non employeuse, exclue, trop loin)."""
    rc = cfg["recherche"]
    if r.get("statut_diffusion", "O") != "O":
        return None
    if rc.get("exclure_opposition_prospection") and r.get("opposition_diffusion_commerciale"):
        return None
    nom = r.get("nom_complet") or r.get("nom_raison_sociale") or ""
    siren = str(r.get("siren") or "")
    if not siren or est_exclue(nom, siren, cfg.get("exclusions", {})):
        return None
    tranche = str(r.get("tranche_effectif_salarie") or "")
    if tailles_ok and tranche not in tailles_ok:
        return None
    meilleur, dist = None, None
    for e in r.get("matching_etablissements") or []:
        if e.get("etat_administratif", "A") != "A" or e.get("caractere_employeur") == "N":
            continue
        la, lo = en_float(e.get("latitude")), en_float(e.get("longitude"))
        if la is None or lo is None:
            continue
        d = haversine(lat, lon, la, lo)
        if dist is None or d < dist:
            meilleur, dist = e, d
    if meilleur is None or dist > rayon_km + 0.5:
        return None
    la, lo = float(meilleur["latitude"]), float(meilleur["longitude"])
    _, dist_ville = ville_la_plus_proche(la, lo, rc["villes"])
    naf = r.get("activite_principale") or meilleur.get("activite_principale") or ""
    enseignes = [x for x in [meilleur.get("nom_commercial")] + list(meilleur.get("liste_enseignes") or []) if x]
    return {
        # Clés du Sheet : reprises telles quelles par avancee.nouvelle_ligne.
        "SIREN": siren,
        "Entreprise": nom,
        "Ville": _ville(meilleur.get("libelle_commune") or ""),
        "Adresse": meilleur.get("adresse") or "",
        "Distance (km)": f"{dist_ville:.0f}",
        "Secteur (NAF)": naf,
        "Taille": TAILLES.get(tranche, ""),
        # Pour la carte et la fiche.
        "lat": la, "lon": lo, "distance": round(dist, 1),
        "naf_libelle": NAF.get(naf, ""),
        "section": r.get("section_activite_principale") or "",
        "section_libelle": SECTIONS.get(r.get("section_activite_principale") or "", "Autre"),
        "enseigne": enseignes[0].title() if enseignes and enseignes[0].lower() not in nom.lower() else "",
        "creation": (r.get("date_creation") or "")[:4],
        "categorie": r.get("categorie_entreprise") or "",
        "etablissements": r.get("nombre_etablissements_ouverts") or 0,
        "siege": bool(meilleur.get("est_siege")),
        "dirigeants": _dirigeants(r),
    }


def chercher_zone(lat: float, lon: float, rayon_km: float, cfg: dict, secteur: str = "numerique",
                  petites: bool = False, page: int = 1, session: requests.Session | None = None,
                  pause: float = 0.15) -> dict:
    """Lit jusqu'à PAGES_PAR_APPEL pages de l'API à partir de `page` ; rend les points et la page suivante."""
    if not (41 < lat < 52 and -5.5 < lon < 10):
        raise ValueError("point hors de France métropolitaine")
    rayon = max(0.5, min(float(rayon_km), RAYON_MAX_KM))
    s = session or requests.Session()
    params = {"lat": f"{lat:.5f}", "long": f"{lon:.5f}", "radius": rayon, "etat_administratif": "A", "per_page": 25}
    nafs, tailles_ok = secteurs(secteur, cfg), tailles(petites, cfg)
    if nafs:
        params["activite_principale"] = ",".join(nafs)
    if section(secteur):
        params["section_activite_principale"] = section(secteur)
    params["tranche_effectif_salarie"] = ",".join(tailles_ok)
    points, vus, total, suivante = [], set(), 0, None
    p = max(1, int(page))
    for _ in range(PAGES_PAR_APPEL):
        donnees = _get(s, dict(params, page=p), pause)
        if donnees is None:
            break
        total = int(donnees.get("total_results") or 0)
        for r in donnees.get("results") or []:
            pt = parser(r, lat, lon, rayon, cfg, tailles_ok)
            if pt and pt["SIREN"] not in vus:
                vus.add(pt["SIREN"])
                points.append(pt)
        if p >= int(donnees.get("total_pages") or 1):
            suivante = None
            break
        p += 1
        suivante = p
        if len(points) >= 20:
            break
    points.sort(key=lambda x: x["distance"])
    return {"points": points, "total": total, "suivante": suivante, "rayon": rayon}


def marquer(resultat: dict, lignes: list[dict]) -> dict:
    """Ajoute à chaque point son statut s'il est déjà dans le Sheet."""
    statuts = {l["SIREN"]: l.get("Statut") or "" for l in lignes if l.get("SIREN")}
    for pt in resultat["points"]:
        pt["deja"] = pt["SIREN"] in statuts
        pt["statut"] = statuts.get(pt["SIREN"], "")
    return resultat


def _get(s: requests.Session, params: dict, pause: float) -> dict | None:
    for essai in range(3):
        time.sleep(pause)
        try:
            rep = s.get(URL, params=params, timeout=20)
        except requests.RequestException:
            time.sleep(1.5)
            continue
        if rep.status_code == 429:
            time.sleep(1.5 * (essai + 1))
            continue
        if rep.status_code != 200:
            return None
        return rep.json()
    return None


def reglages(cfg: dict) -> dict:
    """Raccourcis de la page : les villes de la configuration."""
    return {"villes": [{k: v[k] for k in ("nom", "lat", "lon")} for v in cfg["recherche"]["villes"]],
            "rayon_max": RAYON_MAX_KM, "sections": [{"code": k, "nom": v} for k, v in SECTIONS.items()]}
