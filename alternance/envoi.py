"""Candidatures, relances et suivi des réponses, avec tous les garde-fous de la spécification."""
from __future__ import annotations

import datetime as dt
import random
import re
import time

from . import lettre as lettres
from .config import RACINE, stop_actif
from .journal import log
from .sheet import STATUTS_PROTEGES, Tableau, horodatage
from .util import PARIS, ajouter_jours_ouvres, date_iso, est_ouvre, maintenant

ACTIONS_COMPTEES = {"candidature", "relance 1", "relance 2"}
MOTS_REFUS = ("ne plus", "désinscri", "desinscri", "pas intéress", "pas interess", "stop")
EXPEDITEURS_ERREUR = ("mailer-daemon", "postmaster")
STATUTS_SUIVIS = {"brouillon", "envoyé", "relance 1", "relance 2", "sans réponse"}


def dans_fenetre(t: dt.datetime, cfg: dict) -> bool:
    e = cfg["envoi"]
    h = t.strftime("%H:%M")
    return est_ouvre(t.date()) and e["heure_debut"] <= h <= e["heure_fin"]


def envois_du_jour(journal: list[dict], jour: dt.date) -> int:
    return sum(1 for j in journal if j.get("Date") == jour.isoformat() and j.get("Action") in ACTIONS_COMPTEES
               and j.get("Résultat") in ("envoyé", "brouillon"))


def candidats(lignes: list[dict], cfg: dict) -> list[dict]:
    deja_mails = {l["Mail"].lower() for l in lignes if l.get("Date envoi") and l.get("Mail")}
    deja_siren = {l["SIREN"] for l in lignes if l.get("Date envoi") or l.get("Fil Gmail")}
    ok = [l for l in lignes if l.get("Statut") == "lettre prête" and l.get("Mail")
          and l.get("Fiabilité mail") in cfg["envoi"]["fiabilites_envoyables"]
          and l["Mail"].lower() not in deja_mails and l["SIREN"] not in deja_siren]
    vus, out = set(), []
    for l in sorted(ok, key=lambda x: -int(x.get("Score") or 0)):
        if l["Mail"].lower() not in vus:
            vus.add(l["Mail"].lower())
            out.append(l)
    return out


def relances_dues(lignes: list[dict], jour: dt.date, cfg: dict) -> list[tuple[dict, str]]:
    e, out = cfg["envoi"], []
    for l in lignes:
        envoi = date_iso(l.get("Date envoi", ""))
        if not envoi or not l.get("Fil Gmail") or l.get("Statut") in STATUTS_PROTEGES:
            continue
        if l["Statut"] == "envoyé" and jour >= ajouter_jours_ouvres(envoi, e["relance_1_jours_ouvres"]):
            out.append((l, "relance 1"))
        elif l["Statut"] == "relance 1" and jour >= ajouter_jours_ouvres(envoi, e["relance_2_jours_ouvres"]):
            out.append((l, "relance 2"))
        elif l["Statut"] == "relance 2" and jour >= ajouter_jours_ouvres(envoi, e["sans_reponse_jours_ouvres"]):
            out.append((l, "sans réponse"))
    return out


def texte_relance(genre: str, entreprise: str, date_envoi: dt.date, profil: dict) -> str:
    texte = (RACINE / "prompts" / "relance.md").read_text(encoding="utf-8")
    cle = genre.replace(" ", "_")
    m = re.search(rf"^## {cle}\s*\n(.*?)(?=^## |\Z)", texte, re.S | re.M)
    if not m:
        raise ValueError(f"section {cle} absente de prompts/relance.md")
    nom = re.sub(r"\s*\(.*?\)", "", entreprise).strip() or entreprise  # « FITECO (FITECO) » -> « FITECO »
    return m.group(1).strip().format(
        entreprise=nom, date_envoi=date_envoi.strftime("%d/%m/%Y"),
        recherche=profil.get("recherche", ""), disponibilite=profil.get("disponibilite", ""))


def _bloque(cfg: dict, dry_run: bool) -> str | None:
    if stop_actif():
        return "fichier STOP présent : aucun envoi."
    return None


def _quota_restant(tableau: Tableau, cfg: dict, t: dt.datetime) -> int:
    return max(0, int(cfg["envoi"]["plafond_jour"]) - envois_du_jour(tableau.lire_journal(), t.date()))


def envoyer_candidatures(tableau: Tableau, gmail, cfg: dict, dry_run: bool = False,
                         attendre=time.sleep, horloge=maintenant, siren: str | None = None) -> int:
    if (raison := _bloque(cfg, dry_run)):
        log(f"Envoi : {raison}")
        return 0
    actif = bool(cfg["envoi"].get("actif"))
    t = horloge()
    if actif and not dans_fenetre(t, cfg) and not dry_run:
        log(f"Envoi : hors fenêtre ({cfg['envoi']['heure_debut']}-{cfg['envoi']['heure_fin']}, jours ouvrés).")
        return 0
    profil = cfg["profil"]
    cv = profil.get("cv_pdf", "")
    restant = _quota_restant(tableau, cfg, t)
    liste = [l for l in candidats(tableau.lire(), cfg) if not siren or l["SIREN"] == siren][:restant]
    if not liste:
        log(f"Envoi : rien à envoyer (quota restant {restant}).")
        return 0
    nom_piece = f"CV_{profil.get('prenom', '')}_{profil.get('nom', '')}.pdf"
    faits = 0
    for i, l in enumerate(liste):
        lt = lettres.charger(l["SIREN"])
        if not lt:
            continue
        corps = lt["corps"].rstrip() + "\n\n" + lettres.signature(profil)
        if dry_run:
            log(f"[essai] {'envoi' if actif else 'brouillon'} à {l['Entreprise']} <{l['Mail']}> : {lt['objet']}")
            faits += 1
            continue
        if stop_actif():
            log("Envoi : STOP posé pendant le lot, arrêt.")
            break
        msg = gmail_construire(profil["email"], l["Mail"], lt["objet"], corps, cv, nom_piece)
        if actif:
            _, fil = gmail.envoyer(msg)
            statut, resultat = "envoyé", "envoyé"
        else:
            _, fil = gmail.brouillon(msg)
            statut, resultat = "brouillon", "brouillon"
        champs = {"Statut": statut, "Fil Gmail": fil, "Mis à jour": horodatage()}
        if actif:
            champs["Date envoi"] = t.date().isoformat()
        tableau.maj([(l["_ligne"], champs)])
        tableau.journaliser("candidature", l["Entreprise"], resultat)
        log(f"Candidature {resultat} : {l['Entreprise']} <{l['Mail']}>")
        faits += 1
        if actif and i < len(liste) - 1:
            attendre(random.uniform(cfg["envoi"]["pause_min_s"], cfg["envoi"]["pause_max_s"]))
    return faits


def gmail_construire(*args, **kwargs):
    from .gmail import construire
    return construire(*args, **kwargs)


def envoyer_relances(tableau: Tableau, gmail, cfg: dict, dry_run: bool = False,
                     attendre=time.sleep, horloge=maintenant) -> int:
    if (raison := _bloque(cfg, dry_run)):
        log(f"Relances : {raison}")
        return 0
    if not cfg["envoi"].get("actif"):
        log("Relances : mode validation (envoi.actif = false), aucune relance.")
        return 0
    t = horloge()
    if not dans_fenetre(t, cfg) and not dry_run:
        log("Relances : hors fenêtre d'envoi.")
        return 0
    restant = _quota_restant(tableau, cfg, t)
    faits = 0
    for l, genre in relances_dues(tableau.lire(), t.date(), cfg):
        if genre == "sans réponse":
            if not dry_run:
                tableau.maj([(l["_ligne"], {"Statut": "sans réponse", "Mis à jour": horodatage()})])
            continue
        if restant <= 0:
            break
        envoi = date_iso(l["Date envoi"])
        corps = texte_relance(genre, l["Entreprise"], envoi, cfg["profil"]) + "\n\n" + lettres.signature(cfg["profil"])
        if dry_run:
            log(f"[essai] {genre} à {l['Entreprise']} <{l['Mail']}>")
            restant -= 1
            faits += 1
            continue
        messages = gmail.fil(l["Fil Gmail"])
        premier = messages[0] if messages else {}
        objet = premier.get("objet", "Candidature")
        msg = gmail_construire(cfg["profil"]["email"], l["Mail"],
                               objet if objet.lower().startswith("re:") else "Re: " + objet, corps,
                               en_reponse_a=premier.get("message_id", ""), thread_id=l["Fil Gmail"])
        gmail.envoyer(msg)
        tableau.maj([(l["_ligne"], {"Statut": genre, genre.capitalize(): t.date().isoformat(),
                                     "Mis à jour": horodatage()})])
        tableau.journaliser(genre, l["Entreprise"], "envoyé")
        log(f"{genre.capitalize()} envoyée : {l['Entreprise']}")
        restant -= 1
        faits += 1
        attendre(random.uniform(cfg["envoi"]["pause_min_s"], cfg["envoi"]["pause_max_s"]))
    return faits


def suivre(tableau: Tableau, gmail, cfg: dict) -> int:
    """Lit les fils : brouillon parti, réponse reçue, refus, adresse invalide."""
    moi = (cfg["profil"].get("email") or "").lower()
    changements = 0
    for l in tableau.lire():
        if l.get("Statut") not in STATUTS_SUIVIS or not l.get("Fil Gmail"):
            continue
        messages = gmail.fil(l["Fil Gmail"])
        if l["Statut"] == "brouillon":
            envoyes = [m for m in messages if "SENT" in m["libelles"] and "DRAFT" not in m["libelles"]]
            if envoyes:
                jour = dt.datetime.fromtimestamp(envoyes[0]["date_ms"] / 1000, PARIS).date().isoformat()
                tableau.maj([(l["_ligne"], {"Statut": "envoyé", "Date envoi": jour, "Mis à jour": horodatage()})])
                changements += 1
            continue
        recus = [m for m in messages if m["de"] and m["de"] != moi]
        if not recus:
            continue
        dernier = recus[-1]
        if any(x in dernier["de"] for x in EXPEDITEURS_ERREUR):
            statut = "mail invalide"
        elif any(x in dernier["extrait"].lower() for x in MOTS_REFUS):
            statut = "refus"
        else:
            statut = "réponse reçue"
        jour = dt.datetime.fromtimestamp(dernier["date_ms"] / 1000, PARIS).date().isoformat()
        tableau.maj([(l["_ligne"], {"Statut": statut, "Dernière réponse": jour, "Mis à jour": horodatage()})])
        tableau.journaliser("réponse", l["Entreprise"], statut)
        if statut == "réponse reçue":
            try:
                gmail.libeller(l["Fil Gmail"], "Candidatures/Réponse")
            except Exception as e:  # le libellé est un confort, pas une étape bloquante
                log(f"Libellé Gmail impossible ({type(e).__name__}).")
        log(f"Suivi : {l['Entreprise']} -> {statut}")
        changements += 1
    return changements
