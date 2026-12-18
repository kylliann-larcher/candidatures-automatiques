"""Carte des entreprises : tests sans réseau sur une vraie réponse de l'API near_point (Marseille, 5 km)."""
import json
from pathlib import Path

import pytest

from alternance import avancee, carte

FIX = Path(__file__).parent / "fixtures"
MARSEILLE = (43.2965, 5.3698)


@pytest.fixture
def cfg(cfg_base):
    c = cfg_base
    c["exclusions"] = {"noms": ["Devoteam"], "siren": []}
    c["recherche"]["exclure_opposition_prospection"] = False
    return c


class Session:
    """Rend la même page enregistrée pour chaque appel, en notant les paramètres."""

    def __init__(self, total_pages=154):
        self.appels = []
        self.donnees = json.loads((FIX / "zone_marseille.json").read_text(encoding="utf-8"))
        self.donnees["total_pages"] = total_pages

    def get(self, url, params, timeout):
        self.appels.append(params)
        donnees = self.donnees

        class Rep:
            status_code = 200

            def json(self):
                return donnees
        return Rep()


def test_zone_garde_les_etablissements_ouverts_et_employeurs(cfg):
    r = carte.chercher_zone(*MARSEILLE, 5, cfg, session=Session(total_pages=1), pause=0)
    sirens = {p["SIREN"] for p in r["points"]}
    assert "419616255" in sirens            # COFIDOC : un établissement ouvert sur trois
    assert "320217144" not in sirens        # DOCAPOSTE BPO : seul établissement fermé
    assert "180089013" not in sirens        # CNRS : établissements non employeurs
    assert "402968655" not in sirens        # exclue par nom (config de test)
    assert "452225790" not in sirens        # effectif inconnu, hors des tranches choisies
    assert r["suivante"] is None
    assert [p["distance"] for p in r["points"]] == sorted(p["distance"] for p in r["points"])
    p = next(p for p in r["points"] if p["SIREN"] == "419616255")
    assert p["Ville"] == "Marseille" and p["Taille"] == "50 à 99" and p["distance"] <= 5.5
    assert all("19" not in d for d in p["dirigeants"])  # jamais d'année de naissance


def test_zone_parametres_et_pages(cfg):
    s = Session()
    r = carte.chercher_zone(*MARSEILLE, 99, cfg, secteur="coeur", session=s, pause=0)
    assert r["rayon"] == carte.RAYON_MAX_KM
    assert s.appels[0]["activite_principale"] == ",".join(cfg["recherche"]["naf_coeur"])
    assert "00" not in s.appels[0]["tranche_effectif_salarie"]
    # La même page rejouée donne les mêmes SIREN : on lit jusqu'à la limite et on indique la suite.
    assert len(s.appels) == carte.PAGES_PAR_APPEL and r["suivante"] == 1 + carte.PAGES_PAR_APPEL
    s2 = Session()
    carte.chercher_zone(*MARSEILLE, 3, cfg, secteur="tous", petites=True, session=s2, pause=0)
    assert "activite_principale" not in s2.appels[0] and s2.appels[0]["tranche_effectif_salarie"].startswith("00")


def test_zone_refuse_un_point_hors_de_france(cfg):
    with pytest.raises(ValueError):
        carte.chercher_zone(0, 0, 5, cfg, session=Session(), pause=0)


def test_marquer_et_ajout_au_sheet(cfg):
    r = carte.chercher_zone(*MARSEILLE, 5, cfg, session=Session(total_pages=1), pause=0)
    carte.marquer(r, [{"SIREN": "419616255", "Statut": "prêt"}])
    p = next(p for p in r["points"] if p["SIREN"] == "419616255")
    assert p["deja"] and p["statut"] == "prêt"
    assert not any(q["deja"] for q in r["points"] if q is not p)
    l = avancee.nouvelle_ligne(p, cfg)
    assert l["Entreprise"] == "COFIDOC" and l["Statut"] == "à enrichir" and "lat" not in l
    assert l["Distance (km)"] == "0" or l["Distance (km)"].isdigit()


def test_reglages_donne_les_villes(cfg):
    r = carte.reglages(cfg)
    assert [v["nom"] for v in r["villes"]][:1] == ["Marseille"] and set(r["villes"][0]) == {"nom", "lat", "lon"}


# --- « Candidater » sur une seule entreprise (envoyer --siren) ---

def test_envoi_cible_une_seule_entreprise(cfg, monkeypatch):
    import datetime as dt
    from alternance import envoi, lettre
    from alternance.sheet import TableauMemoire
    from alternance.util import PARIS
    from test_alternance import FauxGmail, _prets

    mardi = dt.datetime(2027, 3, 2, 10, 0, tzinfo=PARIS)
    monkeypatch.setattr(envoi, "stop_actif", lambda: False)
    monkeypatch.setattr(envoi, "log", lambda m: None)
    monkeypatch.setattr(lettre, "charger", lambda s: {"objet": "Objet", "corps": "Corps"})
    monkeypatch.setattr(envoi, "gmail_construire", lambda *a, **k: dict(k, a=a[1]))
    monkeypatch.setattr("alternance.sheet.maintenant", lambda: mardi)
    cfg["profil"] = {"prenom": "K", "nom": "T", "email": "moi@gmail.com", "cv_pdf": ""}
    cfg["envoi"]["actif"] = False  # mode brouillons : un brouillon, pour cette entreprise seulement
    t, g = TableauMemoire(_prets(4)), FauxGmail()
    assert envoi.envoyer_candidatures(t, g, cfg, horloge=lambda: mardi, siren="000000002") == 1
    assert [m["a"] for m in g.brouillons] == ["rh@e2.fr"]
    # Une entreprise qui n'est pas « lettre prête » n'est jamais envoyée, même ciblée.
    assert envoi.envoyer_candidatures(t, g, cfg, horloge=lambda: mardi, siren="000000002") == 0
    # Le STOP reste prioritaire.
    monkeypatch.setattr(envoi, "stop_actif", lambda: True)
    assert envoi.envoyer_candidatures(t, g, cfg, horloge=lambda: mardi, siren="000000003") == 0


def test_zone_par_grand_secteur(cfg):
    s = Session(total_pages=1)
    carte.chercher_zone(*MARSEILLE, 5, cfg, secteur="section:K", session=s, pause=0)
    assert s.appels[0]["section_activite_principale"] == "K" and "activite_principale" not in s.appels[0]
    s2 = Session(total_pages=1)  # une lettre inconnue n'est pas transmise telle quelle
    carte.chercher_zone(*MARSEILLE, 5, cfg, secteur="section:Z", session=s2, pause=0)
    assert "section_activite_principale" not in s2.appels[0]
    assert any(x["code"] == "K" for x in carte.reglages(cfg)["sections"])


def test_chaque_point_a_son_grand_secteur(cfg):
    r = carte.chercher_zone(*MARSEILLE, 5, cfg, secteur="tous", session=Session(total_pages=1), pause=0)
    assert r["points"] and all(p["section"] and p["section_libelle"] for p in r["points"])
