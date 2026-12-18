"""Interface web locale de gestion (http://127.0.0.1:8765), réservée à ce PC.

Lit et modifie le même Google Sheet ; les boutons lancent les commandes habituelles
(`python -m alternance <commande>`), donc avec les mêmes garde-fous.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import avancee, carte, configuration, envoi, lettre
from .config import RACINE, ErreurConfig, charger, ecrire_envoi_actif, stop_actif
from .util import maintenant

PORT = 8765
PAGE = RACINE / "alternance" / "interface.html"
PAGE_CARTE = RACINE / "alternance" / "carte.html"
PAGE_CONFIG = RACINE / "alternance" / "configurer.html"
ACTIONS = {"init", "chercher", "enrichir", "avancee", "lettres", "envoyer", "relancer", "suivre", "etat"}
CHAMPS_MODIFIABLES = {"Statut", "Mail", "Fiabilité mail", "Téléphone", "Site web", "Notes", "Offre", "Lien offre"}
STATUTS = ["à enrichir", "sans mail", "à appeler", "prêt", "lettre prête", "lettre à revoir", "brouillon", "envoyé",
           "relance 1", "relance 2", "sans réponse", "réponse reçue", "entretien", "refus", "mail invalide", "exclu"]


class Tache:
    """Une seule commande à la fois, sortie gardée en mémoire pour l'affichage."""

    def __init__(self):
        self.verrou = threading.Lock()
        self.nom, self.en_cours, self.code = "", False, None
        self.sortie: deque[str] = deque(maxlen=400)

    def lancer(self, nom: str, options: list[str]) -> bool:
        with self.verrou:
            if self.en_cours:
                return False
            self.nom, self.en_cours, self.code = " ".join([nom] + options), True, None
            self.sortie.clear()
        threading.Thread(target=self._executer, args=(nom, options), daemon=True).start()
        return True

    def _executer(self, nom: str, options: list[str]) -> None:
        cmd = [sys.executable, "-m", "alternance", nom] + options
        try:
            p = subprocess.Popen(cmd, cwd=RACINE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, encoding="utf-8", errors="replace")
            for ligne in p.stdout:
                self.sortie.append(ligne.rstrip())
            self.code = p.wait()
        except Exception as e:  # affiché dans l'interface
            self.sortie.append(f"Erreur : {type(e).__name__}: {e}")
            self.code = -1
        finally:
            self.en_cours = False

    def etat(self) -> dict:
        return {"nom": self.nom, "en_cours": self.en_cours, "code": self.code, "sortie": list(self.sortie)[-200:]}


class Recherche:
    """Recherche avancée par Claude (1 à 3 min) : une à la fois, résultat gardé pour l'affichage."""

    def __init__(self):
        self.verrou = threading.Lock()
        self.siren, self.en_cours, self.resultat, self.erreur = "", False, None, ""

    def lancer(self, ligne: dict, cfg: dict) -> bool:
        with self.verrou:
            if self.en_cours:
                return False
            self.siren, self.en_cours, self.resultat, self.erreur = ligne.get("SIREN", ""), True, None, ""
        threading.Thread(target=self._executer, args=(ligne, cfg), daemon=True).start()
        return True

    def _executer(self, ligne: dict, cfg: dict) -> None:
        try:
            r = avancee.rechercher(ligne, cfg)
            r["champs"] = avancee.champs_a_appliquer(r, ligne, cfg)
            self.resultat = r
        except Exception as e:  # affiché dans l'interface
            self.erreur = f"{type(e).__name__}: {e}"
        finally:
            self.en_cours = False

    def etat(self) -> dict:
        return {"siren": self.siren, "en_cours": self.en_cours, "resultat": self.resultat, "erreur": self.erreur}


TACHE = Tache()
RECHERCHE = Recherche()
_TABLEAU = {}


def tableau():
    """Connexion au Sheet ouverte une fois, rouverte si elle tombe."""
    if "t" not in _TABLEAU:
        from .__main__ import ouvrir
        _TABLEAU["t"], _ = ouvrir(charger())
    return _TABLEAU["t"]


def etat_complet() -> dict:
    cfg = charger()
    t = tableau()
    lignes = t.lire()
    journal = t.lire_journal()
    return {
        "lignes": lignes,
        "journal": journal[-80:][::-1],
        "statuts": STATUTS,
        "actif": bool(cfg["envoi"].get("actif")),
        "stop": stop_actif(),
        "plafond": cfg["envoi"]["plafond_jour"],
        "envois_jour": envoi.envois_du_jour(journal, maintenant().date()),
        "sheet": f"https://docs.google.com/spreadsheets/d/{cfg.get('sheet_id', '')}",
        "recherche": cfg["profil"].get("recherche", ""),
        "disponibilite": cfg["profil"].get("disponibilite", ""),
        "villes": [v["nom"] for v in cfg["recherche"]["villes"]],
        "fenetre": [cfg["envoi"]["heure_debut"], cfg["envoi"]["heure_fin"]],
        "lettres": sorted(p.stem for p in lettre.DOSSIER.glob("*.json")) if lettre.DOSSIER.exists() else [],
    }


class Gestion(BaseHTTPRequestHandler):
    def log_message(self, *args):  # pas de bruit dans la console
        pass

    def _repondre(self, code: int, donnees, type_="application/json; charset=utf-8") -> None:
        corps = donnees if isinstance(donnees, bytes) else json.dumps(donnees, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", type_)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corps)

    def _hote_local(self) -> bool:
        return (self.headers.get("Host") or "").split(":")[0] in ("127.0.0.1", "localhost")

    def do_GET(self):
        if not self._hote_local():
            return self._repondre(403, {"erreur": "accès local seulement"})
        url = urlparse(self.path)
        try:
            if url.path in ("/", "/carte") and not configuration.pret():
                self.send_response(302)  # premier lancement : rien ne marche sans configuration
                self.send_header("Location", "/configurer")
                self.end_headers()
                return None
            if url.path == "/configurer":
                return self._repondre(200, PAGE_CONFIG.read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/configuration":
                return self._repondre(200, configuration.etat())
            if url.path == "/":
                return self._repondre(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/etat":
                return self._repondre(200, etat_complet())
            if url.path == "/api/tache":
                return self._repondre(200, TACHE.etat())
            if url.path == "/api/avancee":
                return self._repondre(200, RECHERCHE.etat())
            if url.path == "/api/lettre":
                siren = parse_qs(url.query).get("siren", [""])[0]
                return self._repondre(200, lettre.charger(siren) or {})
            if url.path == "/carte":
                return self._repondre(200, PAGE_CARTE.read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/zone":
                return self._repondre(200, carte.reglages(charger()))
            return self._repondre(404, {"erreur": "inconnu"})
        except ErreurConfig as e:
            return self._repondre(400, {"erreur": str(e)})
        except Exception as e:
            _TABLEAU.clear()
            return self._repondre(500, {"erreur": f"{type(e).__name__}: {e}"})

    def do_POST(self):
        # En-tête maison obligatoire : une page web tierce ne peut pas l'envoyer sans autorisation CORS.
        if not self._hote_local() or self.headers.get("X-Alternance") != "1":
            return self._repondre(403, {"erreur": "refusé"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            d = json.loads(self.rfile.read(n) or b"{}")
            chemin = urlparse(self.path).path
            if chemin == "/api/configuration":
                configuration.enregistrer(d)
                return self._repondre(200, {"ok": True})
            if chemin == "/api/configuration/cv":
                return self._repondre(200, {"texte": configuration.recevoir_cv(str(d.get("contenu") or ""))})
            if chemin == "/api/configuration/google":
                configuration.recevoir_client_google(str(d.get("contenu") or ""))
                return self._repondre(200, {"ok": True})
            if chemin == "/api/configuration/lba":
                configuration.enregistrer_cle_lba(str(d.get("cle") or ""))
                return self._repondre(200, {"ok": True})
            if chemin == "/api/ligne":
                champs = {k: str(v) for k, v in d.get("champs", {}).items() if k in CHAMPS_MODIFIABLES}
                if champs.get("Statut", STATUTS[0]) not in STATUTS:
                    return self._repondre(400, {"erreur": "statut inconnu"})
                from .sheet import horodatage
                champs["Mis à jour"] = horodatage()
                tableau().maj([(int(d["ligne"]), champs)])
                return self._repondre(200, {"ok": True})
            if chemin == "/api/lettre":
                ancienne = lettre.charger(d["siren"]) or {}
                lettre.enregistrer(d["siren"], {"objet": d["objet"], "corps": d["corps"]},
                                   ancienne.get("modele", "") + " (modifiée à la main)")
                return self._repondre(200, {"ok": True})
            if chemin == "/api/action":
                nom = d.get("nom")
                if nom not in ACTIONS:
                    return self._repondre(400, {"erreur": "action inconnue"})
                if nom == "init":
                    _TABLEAU.clear()  # le Sheet ou l'accès peut changer
                options = []
                if d.get("limite") and nom in ("enrichir", "lettres", "avancee"):
                    options += ["--limite", str(int(d["limite"]))]
                if nom in ("lettres", "envoyer") and str(d.get("siren") or "").isdigit():
                    options += ["--siren", str(d["siren"])]  # « Candidater » depuis une fiche
                if nom == "enrichir" and d.get("revoir"):
                    options.append("--revoir")
                if d.get("essai"):
                    options.append("--dry-run")
                if not TACHE.lancer(nom, options):
                    return self._repondre(409, {"erreur": "une commande tourne déjà"})
                return self._repondre(200, {"ok": True})
            if chemin == "/api/avancee":
                ligne = next((l for l in tableau().lire() if l["SIREN"] == str(d.get("siren"))), None)
                if ligne is None:
                    return self._repondre(404, {"erreur": "entreprise absente du Sheet"})
                ligne["_precisions"] = str(d.get("precisions") or "")[:500]
                if not RECHERCHE.lancer(ligne, charger()):
                    return self._repondre(409, {"erreur": "une recherche avancée tourne déjà"})
                return self._repondre(200, {"ok": True})
            if chemin == "/api/annuaire":
                nom = str(d.get("nom") or "").strip()
                if len(nom) < 2:
                    return self._repondre(400, {"erreur": "nom trop court"})
                cfg = charger()
                connus = {l["SIREN"] for l in tableau().lire()}
                candidats = avancee.chercher_dans_annuaire(nom, str(d.get("ville") or "").strip(), cfg)
                for c in candidats:
                    c["deja"] = c["SIREN"] in connus
                return self._repondre(200, {"candidats": candidats})
            if chemin == "/api/ajouter":
                cfg = charger()
                c = d.get("candidat") or {}
                if not str(c.get("SIREN", "")).isdigit():
                    return self._repondre(400, {"erreur": "SIREN manquant"})
                if any(l["SIREN"] == c["SIREN"] for l in tableau().lire()):
                    return self._repondre(409, {"erreur": "déjà dans le Sheet"})
                tableau().ajouter([avancee.nouvelle_ligne(c, cfg)])
                tableau().journaliser("ajout manuel", c.get("Entreprise", ""), "ajoutée depuis l'interface")
                return self._repondre(200, {"ok": True})
            if chemin == "/api/stop":
                f = RACINE / "STOP"
                if d.get("actif"):
                    f.write_text("Arrêt posé depuis l'interface.\n", encoding="utf-8")
                elif f.exists():
                    f.unlink()
                return self._repondre(200, {"ok": True})
            if chemin == "/api/mode":
                ecrire_envoi_actif(bool(d.get("actif")))
                return self._repondre(200, {"ok": True})
            if chemin == "/api/zone":
                try:
                    r = carte.chercher_zone(float(d["lat"]), float(d["lon"]), float(d.get("rayon") or 3), charger(),
                                            str(d.get("secteur") or "numerique"), bool(d.get("petites")),
                                            int(d.get("page") or 1))
                except (KeyError, TypeError, ValueError) as e:
                    return self._repondre(400, {"erreur": f"zone invalide ({e})"})
                return self._repondre(200, carte.marquer(r, tableau().lire()))
            return self._repondre(404, {"erreur": "inconnu"})
        except ErreurConfig as e:
            return self._repondre(400, {"erreur": str(e)})
        except Exception as e:
            _TABLEAU.clear()
            return self._repondre(500, {"erreur": f"{type(e).__name__}: {e}"})


def lancer(ouvrir_navigateur: bool = True) -> None:
    url = f"http://127.0.0.1:{PORT}/"
    try:
        serveur = ThreadingHTTPServer(("127.0.0.1", PORT), Gestion)
    except OSError:  # déjà lancée (autre fenêtre) : on ouvre juste la page
        print(f"L'interface tourne déjà : ouverture de {url}", flush=True)
        if ouvrir_navigateur:
            webbrowser.open(url)
        return
    print(f"Interface ouverte sur {url} (Ctrl+C pour l'arrêter).", flush=True)
    if ouvrir_navigateur:
        webbrowser.open(url)
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        pass
