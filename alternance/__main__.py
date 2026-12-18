"""Ligne de commande : python -m alternance <commande> (voir docs/specification.md, section 8)."""
from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from collections import Counter

from . import envoi, fusion, lettre, score
from .config import RACINE, ErreurConfig, charger, ecrire_sheet_id, manques
from .journal import log
from .sheet import STATUTS_PROTEGES, horodatage
from .util import maintenant

COMMANDES = {
    "init": "connexion Google, création du Sheet, extraction du CV, vérification de la clé LBA",
    "chercher": "trouve les entreprises (annuaire + La bonne alternance) et les ajoute au Sheet",
    "enrichir": "cherche site, mail et téléphone des entreprises « à enrichir » (--revoir : reprend les autres)",
    "avancee": "recherche web par Claude pour les entreprises sans mail (1 à 3 min chacune)",
    "lettres": "écrit les lettres des entreprises « prêt » les mieux notées",
    "envoyer": "envoie les candidatures (brouillons tant que envoi.actif = false)",
    "relancer": "envoie les relances dues (J+7, J+14 ouvrés)",
    "suivre": "lit les réponses dans Gmail",
    "tout": "suivre, chercher (lundi), enrichir, lettres, relancer, envoyer",
    "etat": "résumé de la recherche",
    "interface": "ouvre l'interface de gestion dans le navigateur (http://127.0.0.1:8765)",
}


def ouvrir(cfg: dict):
    from .google_auth import identifiants
    from .gmail import Gmail, service
    from .sheet import TableauGoogle
    import gspread

    if not cfg.get("sheet_id"):
        raise ErreurConfig("Aucun Google Sheet : page Configuration, bouton Google (ou `python -m alternance init`).")
    creds = identifiants()
    return TableauGoogle(gspread.authorize(creds), cfg["sheet_id"]), Gmail(service(creds))


def cmd_init(cfg: dict, args) -> None:
    import gspread
    from .google_auth import identifiants
    from .sheet import creer_sheet

    creds = identifiants(interactif=True)
    log("Accès Google : OK.")
    from .gmail import service
    compte = service(creds).users().getProfile(userId="me").execute().get("emailAddress", "")
    if compte.lower() != cfg["profil"]["email"].lower():
        log(f"Attention : connecté au compte {compte}, mais ton profil indique {cfg['profil']['email']}.")
    if not cfg.get("sheet_id"):
        sid = creer_sheet(gspread.authorize(creds), cfg["sheet"]["nom"])
        ecrire_sheet_id(sid)
        log(f"Sheet créé : https://docs.google.com/spreadsheets/d/{sid}")
    else:
        log(f"Sheet déjà configuré : https://docs.google.com/spreadsheets/d/{cfg['sheet_id']}")
    cv_md = RACINE / "data" / "cv.md"
    if not cv_md.exists():
        from pypdf import PdfReader
        from pathlib import Path
        pdf = Path(cfg["profil"]["cv_pdf"])
        if not pdf.exists():
            raise ErreurConfig(f"CV introuvable : {pdf}")
        texte = "\n".join(p.extract_text() or "" for p in PdfReader(str(pdf)).pages)
        cv_md.parent.mkdir(parents=True, exist_ok=True)
        cv_md.write_text(texte, encoding="utf-8")
        log("CV extrait dans data/cv.md (relis-le et corrige-le si besoin).")
    from .sources import lba
    cle = lba.lire_cle()
    log("Clé La bonne alternance : " + ("trouvée." if cle else "absente (voir docs/mise-en-route.md, étape 1)."))
    for champ in ("rythme", "ecole") if cfg["profil"].get("contrat") == "alternance" else ():
        if not cfg["profil"].get(champ):
            log(f"À compléter dans la page Configuration : {champ} (rend les lettres plus précises).")


def cmd_chercher(cfg: dict, args, tableau) -> None:
    from .sources import annuaire, lba
    trouvees = fusion.fusionner(annuaire.chercher(cfg), lba.chercher(cfg, lba.lire_cle()))
    offres = RACINE / "data" / "offres"
    offres.mkdir(parents=True, exist_ok=True)
    for e in trouvees:
        if e.get("_texte_offre"):
            (offres / f"{e['SIREN']}.txt").write_text(e["_texte_offre"], encoding="utf-8")
    ajouts, changements = fusion.preparer_ecritures(tableau.lire(), trouvees)
    for a in ajouts:
        a.update({"Statut": "à enrichir", "Mis à jour": horodatage()})
        a["Score"] = str(score.calculer(a, cfg))
    if args.dry_run:
        log(f"[essai] {len(ajouts)} nouvelles entreprises, {len(changements)} complétées.")
        return
    tableau.ajouter(sorted(ajouts, key=lambda x: -int(x["Score"])))
    tableau.maj(changements)
    log(f"Recherche : {len(ajouts)} nouvelles entreprises, {len(changements)} complétées.")


def cmd_enrichir(cfg: dict, args, tableau) -> None:
    from .enrichir import enrichir_ligne
    import requests
    # --revoir : reprend aussi les lignes déjà traitées (sites devinés vérifiés, nouvelles sources).
    # Jamais les lignes en brouillon ou au-delà : la candidature est déjà partie ou prête dans Gmail.
    a_traiter = {"à enrichir"} | ({"sans mail", "à appeler", "prêt", "lettre prête"} if getattr(args, "revoir", False) else set())
    lignes = [l for l in tableau.lire() if l.get("Statut") in a_traiter]
    # Avec --revoir, les fiches déjà traitées passent d'abord, puis les mieux notées.
    lignes.sort(key=lambda l: (getattr(args, "revoir", False) and l["Statut"] == "à enrichir", -int(l.get("Score") or 0)))
    sites = RACINE / "data" / "sites"
    sites.mkdir(parents=True, exist_ok=True)
    lot, n = [], 0

    def traiter(l: dict) -> dict:
        try:
            return enrichir_ligne(l, cfg, requests.Session())
        except Exception as e:  # une entreprise ne bloque jamais le lot
            log(f"Enrichissement {l['Entreprise']} : erreur {type(e).__name__}.")
            return {} if l.get("Mail") else {"Fiabilité mail": "aucun"}

    # Huit entreprises à la fois : chacune a son propre site, donc aucun site n'est sollicité plus vite.
    cibles = lignes[: args.limite]
    pool = ThreadPoolExecutor(max_workers=8)
    for l, champs in zip(cibles, pool.map(traiter, cibles)):
        accueil, rejete = champs.pop("_accueil", ""), champs.pop("_site_rejete", False)
        if (accueil or rejete) and not args.dry_run:  # site rejeté : son texte ne doit plus servir à la lettre
            (sites / f"{l['SIREN']}.txt").write_text(accueil, encoding="utf-8")
        champs["Notes"] = ajouter_note(l.get("Notes", ""), champs.get("Notes", ""))
        if champs["Notes"] == l.get("Notes", ""):
            champs.pop("Notes")
        fusionne = dict(l, **champs)
        champs["Statut"] = statut_contact(fusionne, cfg, l.get("Statut", ""))
        champs["Score"] = str(score.calculer(fusionne, cfg))
        champs["Mis à jour"] = horodatage()
        lot.append((l["_ligne"], champs))
        n += champs["Statut"] == "prêt"
        log(f"{l['Entreprise']} : {fusionne.get('Mail') or 'pas de mail'} ({fusionne.get('Fiabilité mail')}), "
            f"tél. {fusionne.get('Téléphone') or 'aucun'} -> {champs['Statut']}"
            + (f" [{champs['Notes'].splitlines()[-1]}]" if champs.get("Notes") else ""))
        if len(lot) >= 10 and not args.dry_run:
            tableau.maj(lot)
            lot = []
    if not args.dry_run:
        tableau.maj(lot)
    log(f"Enrichissement : {n} entreprises prêtes sur {min(len(lignes), args.limite)} traitées.")


def ajouter_note(anciennes: str, nouvelle: str) -> str:
    if not nouvelle or nouvelle in (anciennes or ""):
        return anciennes or ""
    return f"{anciennes}\n{nouvelle}" if anciennes else nouvelle


def statut_contact(l: dict, cfg: dict, actuel: str) -> str:
    """prêt (mail envoyable), à appeler (téléphone seulement) ou sans mail. « lettre prête » reste tel quel
    tant que le mail est envoyable."""
    if l.get("Fiabilité mail") in cfg["envoi"]["fiabilites_envoyables"] and l.get("Mail"):
        return "lettre prête" if actuel == "lettre prête" else "prêt"
    return "à appeler" if l.get("Téléphone") else "sans mail"


def cmd_avancee(cfg: dict, args, tableau) -> None:
    """Recherche web par Claude, en lot, pour les entreprises sans mail envoyable (les mieux notées d'abord)."""
    from . import avancee
    cibles = [l for l in tableau.lire() if l.get("Statut") in ("sans mail", "à appeler")
              and "recherche avancée faite" not in (l.get("Notes") or "")]
    if args.siren:
        cibles = [l for l in tableau.lire() if l["SIREN"] == args.siren]
    cibles.sort(key=lambda l: -int(l.get("Score") or 0))
    n = 0
    for l in cibles[: args.limite]:
        log(f"Recherche avancée : {l['Entreprise']} ({l['Ville']})…")
        try:
            r = avancee.rechercher(l, cfg)
        except Exception as e:  # une entreprise ne bloque jamais le lot
            log(f"  échec : {type(e).__name__}: {e}")
            continue
        champs = avancee.champs_a_appliquer(r, l, cfg)
        notes = [f"Carrières : {r['page_carrieres']}" if r["page_carrieres"] else "",
                 f"LinkedIn : {r['linkedin']}" if r["linkedin"] else "", r["remarque"], "recherche avancée faite"]
        note = l.get("Notes", "")
        for x in notes:
            note = ajouter_note(note, x)
        champs["Notes"] = note
        fusionne = dict(l, **champs)
        champs["Statut"] = statut_contact(fusionne, cfg, l.get("Statut", ""))
        champs["Mis à jour"] = horodatage()
        n += champs["Statut"] == "prêt"
        log(f"  {fusionne.get('Mail') or 'pas de mail'} ({fusionne.get('Fiabilité mail')}), "
            f"tél. {fusionne.get('Téléphone') or 'aucun'} -> {champs['Statut']}")
        if not args.dry_run:
            tableau.maj([(l["_ligne"], champs)])
    log(f"Recherche avancée : {n} entreprises prêtes sur {min(len(cibles), args.limite)} traitées.")


def cmd_lettres(cfg: dict, args, tableau) -> None:
    cv = lettre.lire_cv()
    lignes = [l for l in tableau.lire() if l.get("Statut") == "prêt"
              and (not getattr(args, "siren", None) or l["SIREN"] == args.siren)]
    lignes.sort(key=lambda l: -int(l.get("Score") or 0))
    ok = 0
    for l in lignes[: args.limite]:
        offre = RACINE / "data" / "offres" / f"{l['SIREN']}.txt"
        site = RACINE / "data" / "sites" / f"{l['SIREN']}.txt"
        lt, pbs = lettre.generer(l, cfg, cv, offre.read_text(encoding="utf-8") if offre.exists() else "",
                                 site.read_text(encoding="utf-8") if site.exists() else "")
        if args.dry_run:
            log(f"[essai] {l['Entreprise']} : {'OK' if lt else 'à revoir (' + '; '.join(pbs) + ')'}")
            continue
        if lt:
            lettre.enregistrer(l["SIREN"], lt, cfg["lettre"]["modele"])
            champs = {"Statut": "lettre prête"}
            if not l.get("Notes"):
                champs["Notes"] = "Objet : " + lt["objet"]
            ok += 1
        else:
            champs = {"Statut": "lettre à revoir"}
            if not l.get("Notes"):
                champs["Notes"] = "; ".join(pbs)[:300]
        champs["Mis à jour"] = horodatage()
        tableau.maj([(l["_ligne"], champs)])
        log(f"Lettre {l['Entreprise']} : {'prête' if lt else 'à revoir'}")
    log(f"Lettres : {ok} prêtes.")


def cmd_etat(cfg: dict, args, tableau) -> None:
    lignes = tableau.lire()
    compte = Counter(l.get("Statut") or "(vide)" for l in lignes)
    print(f"{len(lignes)} entreprises dans le Sheet.")
    for statut, n in compte.most_common():
        print(f"  {statut} : {n}")
    jour = maintenant().date()
    print(f"Mails partis aujourd'hui : {envoi.envois_du_jour(tableau.lire_journal(), jour)} "
          f"/ {cfg['envoi']['plafond_jour']} (mode {'envoi' if cfg['envoi'].get('actif') else 'brouillons'}).")
    reponses = [l for l in lignes if l.get("Statut") in STATUTS_PROTEGES - {"exclu"}]
    for l in reponses:
        print(f"  {l['Statut']} : {l['Entreprise']} ({l.get('Dernière réponse', '')})")


def executer(commande: str, cfg: dict, args) -> None:
    if commande == "interface":  # sans configuration complète, elle s'ouvre sur la page Configuration
        from .interface import lancer
        return lancer(not args.dry_run)
    if (vides := manques(cfg)):
        raise ErreurConfig(f"Configuration incomplète ({', '.join(vides)}) : ouvre l'interface, page Configuration.")
    if commande == "init":
        return cmd_init(cfg, args)
    tableau, gmail = ouvrir(cfg)
    if commande == "chercher":
        cmd_chercher(cfg, args, tableau)
    elif commande == "enrichir":
        cmd_enrichir(cfg, args, tableau)
    elif commande == "lettres":
        cmd_lettres(cfg, args, tableau)
    elif commande == "avancee":
        cmd_avancee(cfg, args, tableau)
    elif commande == "envoyer":
        envoi.envoyer_candidatures(tableau, gmail, cfg, args.dry_run, siren=args.siren)
    elif commande == "relancer":
        envoi.envoyer_relances(tableau, gmail, cfg, args.dry_run)
    elif commande == "suivre":
        envoi.suivre(tableau, gmail, cfg)
    elif commande == "etat":
        cmd_etat(cfg, args, tableau)
    elif commande == "tout":
        etapes = [("suivre", lambda: envoi.suivre(tableau, gmail, cfg))]
        if maintenant().weekday() == 0 or not tableau.lire():
            etapes.append(("chercher", lambda: cmd_chercher(cfg, args, tableau)))
        etapes += [
            ("enrichir", lambda: cmd_enrichir(cfg, argparse.Namespace(limite=40, dry_run=args.dry_run), tableau)),
            ("lettres", lambda: cmd_lettres(cfg, argparse.Namespace(limite=15, dry_run=args.dry_run), tableau)),
            ("relancer", lambda: envoi.envoyer_relances(tableau, gmail, cfg, args.dry_run)),
            ("envoyer", lambda: envoi.envoyer_candidatures(tableau, gmail, cfg, args.dry_run)),
        ]
        for nom, f in etapes:
            try:
                f()
            except ErreurConfig:
                raise
            except Exception as e:  # une étape en échec n'empêche pas les suivantes
                log(f"Étape {nom} en échec : {type(e).__name__}: {e}")


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="python -m alternance", description="Candidatures automatiques : alternance, stage ou emploi.")
    sous = p.add_subparsers(dest="commande", required=True, metavar="commande")
    for nom, aide in COMMANDES.items():
        sp = sous.add_parser(nom, help=aide, description=aide)
        sp.add_argument("--dry-run", action="store_true", help="montre ce qui serait fait, sans rien écrire")
        if nom in ("enrichir", "lettres", "avancee"):
            sp.add_argument("--limite", type=int, default={"enrichir": 40, "lettres": 15, "avancee": 5}[nom])
        if nom == "enrichir":
            sp.add_argument("--revoir", action="store_true",
                            help="reprend aussi les lignes sans mail, à appeler, prêt et lettre prête")
        if nom in ("lettres", "envoyer", "avancee"):
            sp.add_argument("--siren", help="une seule entreprise (bouton « Candidater » de l'interface)")
    args = p.parse_args(argv)
    try:
        executer(args.commande, charger(), args)
    except ErreurConfig as e:
        print(f"Arrêt : {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
