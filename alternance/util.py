"""Outils communs : distances, téléphones, jours ouvrés, heure de Paris."""
from __future__ import annotations

import datetime as dt
import math
import re
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")

# Jours fériés français à date fixe (mois, jour). Pâques et ses suites ne sont pas comptés.
FERIES_FIXES = {(1, 1), (5, 1), (5, 8), (7, 14), (8, 15), (11, 1), (11, 11), (12, 25)}


def maintenant() -> dt.datetime:
    return dt.datetime.now(PARIS)


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance en km entre deux points GPS."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def ville_la_plus_proche(lat: float, lon: float, villes: list[dict]) -> tuple[dict, float]:
    meilleure = min(villes, key=lambda v: haversine(lat, lon, v["lat"], v["lon"]))
    return meilleure, haversine(lat, lon, meilleure["lat"], meilleure["lon"])


def en_float(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def normaliser_tel(brut: str) -> str | None:
    """Rend un numéro français au format « 04 91 00 00 00 », ou None."""
    if not brut:
        return None
    chiffres = re.sub(r"\D", "", brut)
    if chiffres.startswith("0033"):
        chiffres = "0" + chiffres[4:]
    elif chiffres.startswith("330") and len(chiffres) == 12:  # +33 (0)4 ...
        chiffres = chiffres[2:]
    elif chiffres.startswith("33") and len(chiffres) == 11:
        chiffres = "0" + chiffres[2:]
    if len(chiffres) != 10 or not chiffres.startswith("0") or chiffres[1] == "0":
        return None
    return " ".join(chiffres[i:i + 2] for i in range(0, 10, 2))


def est_ouvre(d: dt.date) -> bool:
    return d.weekday() < 5 and (d.month, d.day) not in FERIES_FIXES


def ajouter_jours_ouvres(d: dt.date, n: int) -> dt.date:
    while n > 0:
        d += dt.timedelta(days=1)
        if est_ouvre(d):
            n -= 1
    return d


def date_iso(v: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat((v or "").strip()[:10])
    except ValueError:
        return None
