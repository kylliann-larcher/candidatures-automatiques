"""Recherche avancée : Claude Code cherche sur le web les contacts d'une entreprise (abonnement, 0 €).

Le résultat est une proposition : l'interface l'affiche avec ses sources, le candidat l'applique ou non.
"""
from __future__ import annotations

import json
import subprocess
import tempfile

import requests

from .config import RACINE
from . import score
from .enrichir import RE_MAIL, choisir_mail
from .lettre import consigne, extraire_json, trouver_claude
from .sheet import horodatage, ligne_vide
from .sources import annuaire
from .util import normaliser_tel


def invite(infos: dict, profil: dict) -> str:
    consignes = consigne("recherche-avancee", profil)
    lignes = [f"{k} : {v}" for k, v in infos.items() if v]
    return consignes + "\n\n# Entreprise à chercher\n\n" + "\n".join(lignes) + "\n\nRends uniquement le JSON demandé."


def appeler_claude_web(texte: str, modele: str, executer=subprocess.run, timeout: int = 420) -> str:
    cmd = [trouver_claude(), "-p", "--model", modele, "--output-format", "json",
           "--tools", "WebSearch,WebFetch", "--allowedTools", "WebSearch,WebFetch",
           "--strict-mcp-config", "--no-session-persistence",
           "--system-prompt", "Tu fais des recherches web factuelles et tu réponds uniquement en JSON."]
    with tempfile.TemporaryDirectory() as dossier:  # dossier vide : aucun CLAUDE.md de projet chargé
        res = executer(cmd, input=texte, capture_output=True, text=True, encoding="utf-8",
                       cwd=dossier, timeout=timeout)
    if res.returncode != 0:
        raise RuntimeError(f"claude a échoué (code {res.returncode})")
    sortie = json.loads(res.stdout)
    return sortie.get("result", "") if isinstance(sortie, dict) else str(sortie)


def nettoyer(brut: dict) -> dict:
    """Contrôle la réponse : mail bien formé, fiabilité recalculée, téléphone normalisé."""
    r = {k: str(brut.get(k) or "") for k in ("site", "mail", "fiabilite", "telephone", "page_carrieres",
                                         "linkedin", "resume", "remarque")}
    r["offres"] = [o for o in (brut.get("offres") or []) if isinstance(o, dict) and o.get("titre")][:5]
    r["sources"] = [s for s in (brut.get("sources") or []) if isinstance(s, str) and s.startswith("http")][:12]
    mail = r["mail"].strip().lower()
    if mail and not RE_MAIL.fullmatch(mail):
        mail = ""
    # Notre propre règle l'emporte sur ce que Claude annonce : une adresse hors du domaine du site
    # n'est jamais « rh » ni « générique », et les adresses ignorées (noreply, dpo…) sont écartées.
    r["mail"], r["fiabilite"] = choisir_mail([mail], r["site"], webmail_ok=bool(brut.get("site_verifie"))) \
        if mail else ("", "aucun")
    r["telephone"] = normaliser_tel(r["telephone"]) or ""
    # Site dont Claude n'a pas pu confirmer l'identité (SIREN, adresse) : son mail n'est jamais envoyé seul.
    if brut.get("site_verifie") is False and r["fiabilite"] in ("rh", "générique"):
        r["fiabilite"] = "autre"
    return r


def rechercher(ligne: dict, cfg: dict, appel=appeler_claude_web) -> dict:
    infos = {"Nom": ligne.get("Entreprise"), "Ville": ligne.get("Ville"), "Adresse": ligne.get("Adresse"),
             "SIREN": ligne.get("SIREN"), "Code NAF": ligne.get("Secteur (NAF)"), "Site connu": ligne.get("Site web"),
             "Précisions": ligne.get("_precisions")}
    resultat = nettoyer(extraire_json(appel(invite(infos, cfg["profil"]), cfg["lettre"]["modele"])))
    if resultat["resume"] and ligne.get("SIREN"):
        dossier = RACINE / "data" / "sites"
        dossier.mkdir(parents=True, exist_ok=True)
        (dossier / f"{ligne['SIREN']}.txt").write_text(resultat["resume"], encoding="utf-8")
    return resultat


def champs_a_appliquer(r: dict, ligne: dict, cfg: dict) -> dict:
    """Ce que « Appliquer » écrit dans le Sheet."""
    champs = {}
    if r["mail"]:
        champs["Mail"], champs["Fiabilité mail"] = r["mail"], r["fiabilite"]
    if r["telephone"]:
        champs["Téléphone"] = r["telephone"]
    if r["site"]:
        champs["Site web"] = r["site"]
    if r["offres"] and not ligne.get("Offre"):
        champs["Offre"], champs["Lien offre"] = r["offres"][0]["titre"], r["offres"][0].get("url", "")
    if r["fiabilite"] in cfg["envoi"]["fiabilites_envoyables"] and ligne.get("Statut") in ("à enrichir", "sans mail", "à appeler", "", None):
        champs["Statut"] = "prêt"
    return champs


def chercher_dans_annuaire(nom: str, ville: str, cfg: dict, session: requests.Session | None = None) -> list[dict]:
    """Candidats de l'annuaire officiel pour une entreprise absente du Sheet (pour obtenir son SIREN)."""
    s = session or requests.Session()
    # L'API ne sait pas chercher « nom + ville » en texte libre (0 résultat) : on cherche le nom,
    # puis on place en tête les entreprises de la ville demandée.
    rep = s.get(annuaire.URL, params={"q": nom, "per_page": 10, "etat_administratif": "A"}, timeout=20)
    if rep.status_code != 200:
        return []
    villes = cfg["recherche"]["villes"]
    out = []
    for r in rep.json().get("results", []):
        ligne = annuaire.parser_resultat(r, villes, 100000, cfg.get("exclusions", {}))
        if ligne:
            out.append(ligne)
    cle = ville.lower().replace(" ", "-")
    return sorted(out, key=lambda l: not (cle and cle in (l["Ville"] + " " + l["Adresse"]).lower().replace(" ", "-")))


def nouvelle_ligne(candidat: dict, cfg: dict) -> dict:
    """Ligne du Sheet pour une entreprise trouvée dans l'annuaire et choisie par le candidat."""
    l = ligne_vide()
    l.update({k: str(v) for k, v in candidat.items() if k in l})
    l.update({"Source": "manuel", "Statut": "à enrichir", "Mis à jour": horodatage()})
    l["Score"] = str(score.calculer(l, cfg))
    return l
