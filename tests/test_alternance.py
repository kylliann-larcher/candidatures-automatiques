"""Tests sans réseau : Gmail, Sheets, Claude et le web sont simulés."""
import datetime as dt
import json
from pathlib import Path

import pytest

from alternance import config, envoi, fusion, lettre, score
from alternance.enrichir import (choisir_mail, choisir_tel, deviner_site, enrichir_ligne, extraire_mails,
                                 extraire_tels, slugs)
from alternance.sheet import TableauMemoire
from alternance.sources import annuaire, lba
from alternance.util import PARIS, ajouter_jours_ouvres, haversine, normaliser_tel

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def cfg(cfg_base):
    c = cfg_base
    c["profil"] = {"prenom": "Camille", "nom": "Test", "email": "moi@gmail.com", "telephone": "06 00 00 00 00",
                   "portfolio": "https://exemple.fr", "cv_pdf": "", "recherche": "Master Data & IA en alternance",
                   "disponibilite": "rentrée 2027"}
    c["exclusions"] = {"noms": ["Employeur Actuel"], "siren": []}
    c["envoi"]["actif"] = True
    return c


@pytest.fixture(autouse=True)
def sans_stop(monkeypatch):
    monkeypatch.setattr(envoi, "stop_actif", lambda: False)
    monkeypatch.setattr(envoi, "log", lambda m: None)


# --- util ---------------------------------------------------------------------------------------

def test_haversine_marseille_aix():
    assert 25 < haversine(43.2965, 5.3698, 43.5297, 5.4474) < 28


@pytest.mark.parametrize("brut,attendu", [
    ("04.91.00.00.00", "04 91 00 00 00"), ("+33 4 91 00 00 00", "04 91 00 00 00"),
    ("+33 (0)4 91 00 00 00", "04 91 00 00 00"), ("0033491000000", "04 91 00 00 00"),
    ("12345", None), ("00 00 00 00 00", None),
])
def test_normaliser_tel(brut, attendu):
    assert normaliser_tel(brut) == attendu


def test_jours_ouvres_saute_weekend_et_feries():
    vendredi = dt.date(2027, 4, 30)               # le 1er mai et le 8 mai 2027 tombent un samedi
    assert ajouter_jours_ouvres(vendredi, 1) == dt.date(2027, 5, 3)
    veille_noel = dt.date(2026, 12, 24)           # jeudi ; 25 férié
    assert ajouter_jours_ouvres(veille_noel, 1) == dt.date(2026, 12, 28)


# --- annuaire -----------------------------------------------------------------------------------

def _annuaire():
    return json.loads((FIX / "annuaire_62.02A_13.json").read_text(encoding="utf-8"))


def test_annuaire_garde_l_etablissement_local(cfg):
    villes = [v for v in cfg["recherche"]["villes"] if v["departement"] == "13"]
    lignes = [annuaire.parser_resultat(r, villes, 25, {}) for r in _annuaire()["results"]]
    lignes = [l for l in lignes if l]
    assert lignes, "au moins une entreprise de la fixture doit passer"
    for l in lignes:
        assert len(l["SIREN"]) == 9 and float(l["Distance (km)"]) <= 25
        assert "PARIS" not in l["Adresse"].upper()  # établissement local, pas le siège parisien


def test_annuaire_opposition_prospection_reglable(cfg):
    r = dict(_annuaire()["results"][0], opposition_diffusion_commerciale=True)
    villes = cfg["recherche"]["villes"]
    assert annuaire.parser_resultat(r, villes, 25, {}) is not None
    assert annuaire.parser_resultat(r, villes, 25, {}, exclure_opposition=True) is None


def test_annuaire_exclut_ecoles_et_employeur(cfg):
    r = _annuaire()["results"][0]
    villes = cfg["recherche"]["villes"]
    assert annuaire.parser_resultat(dict(r, section_activite_principale="P"), villes, 25, {}) is None
    assert annuaire.parser_resultat(r, villes, 25, {"noms": [r["nom_complet"].split()[0]]}) is None
    assert annuaire.parser_resultat(r, villes, 25, {"siren": [r["siren"]]}) is None


def test_annuaire_trop_loin(cfg):
    r = _annuaire()["results"][0]
    loin = [{"nom": "Lille", "lat": 50.63, "lon": 3.06, "departement": "59"}]
    assert annuaire.parser_resultat(r, loin, 25, {}) is None


# --- La bonne alternance ------------------------------------------------------------------------

def test_lba_parseur_tolerant(cfg):
    ville = cfg["recherche"]["villes"][0]
    donnees = {"jobs": [{"workplace": {"siret": "12345678900011", "name": "Data Sud",
                                       "location": {"address": "1 rue X 13001 Marseille",
                                                    "geopoint": {"coordinates": [5.37, 43.30]}},
                                       "website": "https://datasud.fr"},
                         "offer": {"title": "Alternant data analyst", "description": "Python et SQL"},
                         "apply": {"url": "https://lba/offre/1", "phone": "0491000000"}}],
               "recruiters": [{"company": {"siret": "98765432100022", "name": "IA Conseil"}},
                              {"name": "Sans siret"}, "pas un dict"]}
    lignes = lba.parser_reponse(donnees, ville, {})
    assert [l["SIREN"] for l in lignes] == ["123456789", "987654321"]
    assert lignes[0]["Offre"] == "Alternant data analyst" and lignes[0]["Téléphone"] == "04 91 00 00 00"
    assert lignes[0]["Source"] == "lba-offre" and lignes[1]["Source"] == "lba-recruteur"


def test_lba_reponse_vide(cfg):
    assert lba.parser_reponse({}, cfg["recherche"]["villes"][0], {}) == []
    assert lba.chercher(cfg, None) == []


# --- fusion -------------------------------------------------------------------------------------

def test_fusion_par_siren():
    a = [{"SIREN": "111111111", "Entreprise": "A", "Adresse": "annuaire", "Source": "annuaire"}]
    b = [{"SIREN": "111111111", "Entreprise": "A bis", "Adresse": "lba", "Offre": "Data", "Source": "lba-offre"},
         {"SIREN": "222222222", "Entreprise": "B", "Source": "lba-recruteur"}]
    f = {e["SIREN"]: e for e in fusion.fusionner(a, b)}
    assert f["111111111"]["Adresse"] == "annuaire" and f["111111111"]["Offre"] == "Data"
    assert f["111111111"]["Source"] == "annuaire+lba-offre" and len(f) == 2


def test_ecritures_ne_dupliquent_pas_et_respectent_le_manuel():
    t = TableauMemoire([
        {"SIREN": "111111111", "Entreprise": "A", "Statut": "envoyé", "Téléphone": "", "Notes": "à moi"},
        {"SIREN": "222222222", "Entreprise": "B", "Statut": "entretien", "Téléphone": ""},
    ])
    nouvelles = [{"SIREN": "111111111", "Entreprise": "A2", "Téléphone": "04 91 00 00 00", "Notes": "x", "Source": "annuaire"},
                 {"SIREN": "222222222", "Téléphone": "04 91 11 11 11", "Source": "annuaire"},
                 {"SIREN": "333333333", "Entreprise": "C", "Source": "annuaire"}]
    ajouts, changements = fusion.preparer_ecritures(t.lire(), nouvelles)
    assert [a["SIREN"] for a in ajouts] == ["333333333"]
    assert changements == [(2, {"Téléphone": "04 91 00 00 00", "Source": "annuaire"})]  # nom et Notes intacts


# --- enrichissement -----------------------------------------------------------------------------

HTML_CONTACT = """<html><body><a href="mailto:contact@datasud.fr">Écrire</a>
<p>Recrutement : recrutement [at] datasud [dot] fr</p><img src="logo@2x.png">
<p>Tél. 04 91 22 33 44 ou +33 6 12 34 56 78</p><p>dpo@datasud.fr</p><p>x@sentry.io</p>
<a href="/mentions-legales">Mentions légales</a></body></html>"""


def test_extraction_mails_et_tels():
    mails = extraire_mails(HTML_CONTACT)
    assert "contact@datasud.fr" in mails and "recrutement@datasud.fr" in mails
    assert not any(m.endswith(".png") for m in mails)
    assert extraire_tels("Tél. 04 91 22 33 44 ou +33 6 12 34 56 78") == ["04 91 22 33 44", "06 12 34 56 78"]
    assert choisir_tel(["06 12 34 56 78", "04 91 22 33 44"]) == "04 91 22 33 44"


def test_choix_du_mail_par_priorite():
    site = "https://www.datasud.fr"
    assert choisir_mail(extraire_mails(HTML_CONTACT), site) == ("recrutement@datasud.fr", "rh")
    assert choisir_mail(["contact@datasud.fr", "dpo@datasud.fr"], site) == ("contact@datasud.fr", "générique")
    assert choisir_mail(["jean.dupont@datasud.fr"], site) == ("jean.dupont@datasud.fr", "autre")
    assert choisir_mail(["contact@gmail.com"], site) == ("contact@gmail.com", "autre")
    assert choisir_mail(["contact@datasud.com"], site) == ("contact@datasud.com", "générique")
    assert choisir_mail(["noreply@datasud.fr"], site) == ("", "aucun")


class FausseReponse:
    def __init__(self, texte, code=200):
        self.text, self.status_code, self.headers = texte, code, {"Content-Type": "text/html"}

    def json(self):
        return json.loads(self.text)


class FausseSession:
    def __init__(self, pages):
        self.pages, self.vues = pages, []

    def get(self, url, **kw):
        self.vues.append(url)
        return FausseReponse(self.pages.get(url.rstrip("/"), ""), 200 if url.rstrip("/") in self.pages else 404)


def test_enrichir_ligne_suit_la_page_contact(cfg):
    s = FausseSession({"https://datasud.fr": "<a href='/nous-joindre'>Contact</a> Data Sud fait de la data",
                       "https://datasud.fr/nous-joindre": HTML_CONTACT})
    champs = enrichir_ligne({"Entreprise": "Data Sud", "Site web": "https://datasud.fr"}, cfg, s, attendre=lambda x: None)
    assert champs["Mail"] == "recrutement@datasud.fr" and champs["Fiabilité mail"] == "rh"
    assert champs["Téléphone"] == "04 91 22 33 44" and "data" in champs["_accueil"]


def test_slugs():
    assert slugs("DATA SUD SAS") == ["datasud", "data-sud", "data"]
    assert slugs("AVENCOD (AVENCOD)") == ["avencod"]
    assert slugs("Société Générale & Cie")[0] == "generalecie"


def test_deviner_site_verifie_le_nom():
    s = FausseSession({"https://www.datasud.fr": "<title>Accueil</title> autre chose",
                       "https://www.datasud.com": "<title>Data Sud, conseil data</title>"})
    assert deviner_site("DATA SUD SAS", s, attendre=lambda x: None) == "https://www.datasud.com"
    assert deviner_site("Inconnue SARL", FausseSession({}), attendre=lambda x: None) == ""


# --- score --------------------------------------------------------------------------------------

def test_score(cfg):
    base = {"Source": "annuaire+lba-offre", "Offre": "Data", "Secteur (NAF)": "63.11Z", "Taille": "20 à 49",
            "Fiabilité mail": "rh", "Distance (km)": "5"}
    assert score.calculer(base, cfg) == 50 + 20 + 10 + 10
    assert score.calculer(dict(base, **{"Distance (km)": "26"}), cfg) == 90 - 20


# --- lettres ------------------------------------------------------------------------------------

def _lettre(corps_mots=150, extra=""):
    corps = "Bonjour, je candidate chez Data Sud pour la rentrée 2027. " + "mot " * corps_mots + extra
    return {"objet": "Alternance Master Data & IA, rentrée 2027", "corps": corps}


def test_verifier_lettre(cfg):
    sources = "rentrée 2027 Data Sud 15 minutes"
    assert lettre.verifier_lettre(_lettre(), "DATA SUD", sources, cfg) == []
    assert any("tiret" in p for p in lettre.verifier_lettre(_lettre(extra=" a — b"), "DATA SUD", sources, cfg))
    assert any("mots" in p for p in lettre.verifier_lettre(_lettre(corps_mots=20), "DATA SUD", sources, cfg))
    assert any("nombre" in p for p in lettre.verifier_lettre(_lettre(extra=" 40 clients"), "DATA SUD", sources, cfg))
    assert any("interdit" in p for p in lettre.verifier_lettre(_lettre(extra=" passionné"), "DATA SUD", sources, cfg))
    assert any("nom" in p for p in lettre.verifier_lettre(_lettre(), "AUTRE BOITE", sources, cfg))


def test_generer_retente_une_fois_puis_abandonne(cfg):
    appels = []

    def faux(texte, modele):
        appels.append(texte)
        return json.dumps({"objet": "x", "corps": "trop court"})
    lt, pbs = lettre.generer({"Entreprise": "Data Sud"}, cfg, "CV", appel=faux)
    assert lt is None and pbs and len(appels) == 2 and "refusée" in appels[1]


def test_generer_accepte_une_bonne_lettre(cfg):
    bonne = _lettre()
    lt, pbs = lettre.generer({"Entreprise": "Data Sud"}, cfg, "CV", appel=lambda t, m: "ok " + json.dumps(bonne))
    assert pbs == [] and lt == bonne


# --- envoi --------------------------------------------------------------------------------------

class FauxGmail:
    def __init__(self, fils=None):
        self.envoyes, self.brouillons, self.fils = [], [], fils or {}

    def envoyer(self, msg):
        self.envoyes.append(msg)
        return "m", msg.get("threadId") or f"fil{len(self.envoyes)}"

    def brouillon(self, msg):
        self.brouillons.append(msg)
        return "d", f"brouillon{len(self.brouillons)}"

    def fil(self, tid):
        return self.fils.get(tid, [])

    def libeller(self, tid, nom):
        pass


MARDI_10H = dt.datetime(2027, 3, 2, 10, 0, tzinfo=PARIS)


def _prets(n):
    return [{"SIREN": f"{i:09d}", "Entreprise": f"E{i}", "Mail": f"rh@e{i}.fr", "Fiabilité mail": "rh",
             "Statut": "lettre prête", "Score": str(i)} for i in range(1, n + 1)]


@pytest.fixture
def lettres_simulees(monkeypatch):
    monkeypatch.setattr(lettre, "charger", lambda s: {"objet": "Objet", "corps": "Corps"})
    monkeypatch.setattr(envoi, "gmail_construire", lambda *a, **k: dict(k, a=a[1]))
    monkeypatch.setattr("alternance.sheet.maintenant", lambda: MARDI_10H)


def test_plafond_et_ordre_par_score(cfg, lettres_simulees):
    cfg["envoi"]["plafond_jour"] = 3
    t, g = TableauMemoire(_prets(5)), FauxGmail()
    n = envoi.envoyer_candidatures(t, g, cfg, attendre=lambda s: None, horloge=lambda: MARDI_10H)
    assert n == 3 and [m["a"] for m in g.envoyes] == ["rh@e5.fr", "rh@e4.fr", "rh@e3.fr"]
    assert envoi.envoyer_candidatures(t, g, cfg, attendre=lambda s: None, horloge=lambda: MARDI_10H) == 0


def test_fenetre_horaire_et_weekend(cfg, lettres_simulees):
    g = FauxGmail()
    for heure in (dt.datetime(2027, 3, 2, 14, 0, tzinfo=PARIS), dt.datetime(2027, 3, 6, 10, 0, tzinfo=PARIS)):
        assert envoi.envoyer_candidatures(TableauMemoire(_prets(2)), g, cfg, horloge=lambda h=heure: h) == 0
    assert not g.envoyes


def test_mode_validation_cree_des_brouillons(cfg, lettres_simulees):
    cfg["envoi"]["actif"] = False
    t, g = TableauMemoire(_prets(2)), FauxGmail()
    envoi.envoyer_candidatures(t, g, cfg, horloge=lambda: dt.datetime(2027, 3, 6, 22, 0, tzinfo=PARIS))
    assert not g.envoyes and len(g.brouillons) == 2
    assert {l["Statut"] for l in t.lire()} == {"brouillon"} and all(not l["Date envoi"] for l in t.lire())
    assert envoi.envoyer_relances(t, g, cfg) == 0


def test_stop_bloque_tout(cfg, lettres_simulees, monkeypatch):
    monkeypatch.setattr(envoi, "stop_actif", lambda: True)
    g = FauxGmail()
    assert envoi.envoyer_candidatures(TableauMemoire(_prets(2)), g, cfg, horloge=lambda: MARDI_10H) == 0
    assert not g.envoyes


def test_un_seul_envoi_par_siren_et_par_mail(cfg):
    lignes = _prets(2) + [dict(_prets(1)[0], SIREN="999999999", Score="50"),           # même mail
                          dict(_prets(1)[0], SIREN="000000002", Mail="autre@e2.fr")]    # SIREN déjà vu
    lignes[1].update({"Statut": "envoyé", "Date envoi": "2027-03-01", "Fil Gmail": "f"})
    ids = [l["SIREN"] for l in envoi.candidats(lignes, cfg)]
    assert ids == ["999999999"]  # rh@e1.fr une seule fois, le SIREN 2 jamais deux fois


def test_mail_peu_fiable_jamais_envoye(cfg):
    lignes = [dict(_prets(1)[0], **{"Fiabilité mail": "autre"})]
    assert envoi.candidats(lignes, cfg) == []


def test_relances_dues(cfg):
    base = {"Entreprise": "E", "Mail": "rh@e.fr", "Fil Gmail": "f", "Date envoi": "2027-03-01"}
    lignes = [dict(base, Statut="envoyé"), dict(base, Statut="relance 1"), dict(base, Statut="relance 2"),
              dict(base, Statut="réponse reçue"), dict(base, Statut="entretien")]
    j7 = ajouter_jours_ouvres(dt.date(2027, 3, 1), 7)
    assert [g for _, g in envoi.relances_dues(lignes, j7, cfg)] == ["relance 1"]
    j21 = ajouter_jours_ouvres(dt.date(2027, 3, 1), 21)
    assert [g for _, g in envoi.relances_dues(lignes, j21, cfg)] == ["relance 1", "relance 2", "sans réponse"]


def test_relance_dans_le_meme_fil(cfg, monkeypatch):
    monkeypatch.setattr(envoi, "gmail_construire", lambda *a, **k: dict(k, objet=a[2], corps=a[3]))
    t = TableauMemoire([{"SIREN": "1", "Entreprise": "Data Sud", "Mail": "rh@e.fr", "Fil Gmail": "f1",
                         "Date envoi": "2027-02-01", "Statut": "envoyé"}])
    g = FauxGmail({"f1": [{"de": "moi@gmail.com", "date_ms": 0, "libelles": ["SENT"],
                           "message_id": "<id@x>", "objet": "Alternance", "extrait": ""}]})
    assert envoi.envoyer_relances(t, g, cfg, attendre=lambda s: None, horloge=lambda: MARDI_10H) == 1
    m = g.envoyes[0]
    assert m["thread_id"] == "f1" and m["en_reponse_a"] == "<id@x>" and m["objet"] == "Re: Alternance"
    assert "Data Sud" in m["corps"] and "01/02/2027" in m["corps"]
    assert t.lire()[0]["Statut"] == "relance 1" and t.lire()[0]["Relance 1"] == "2027-03-02"


def test_texte_relance_lit_les_deux_sections(cfg):
    for genre in ("relance 1", "relance 2"):
        texte = envoi.texte_relance(genre, "Data Sud (DS)", dt.date(2027, 3, 1), cfg["profil"])
        assert "Data Sud" in texte and "rentrée 2027" in texte and "(DS)" not in texte and "{" not in texte and "##" not in texte


def test_suivre_reponse_refus_et_mail_invalide(cfg):
    def msg(de, extrait="", libs=("INBOX",)):
        return {"de": de, "date_ms": 1772000000000, "libelles": list(libs), "message_id": "", "objet": "", "extrait": extrait}
    moi = msg("moi@gmail.com", libs=("SENT",))
    t = TableauMemoire([
        {"SIREN": "1", "Entreprise": "A", "Fil Gmail": "a", "Statut": "envoyé"},
        {"SIREN": "2", "Entreprise": "B", "Fil Gmail": "b", "Statut": "relance 1"},
        {"SIREN": "3", "Entreprise": "C", "Fil Gmail": "c", "Statut": "envoyé"},
        {"SIREN": "4", "Entreprise": "D", "Fil Gmail": "d", "Statut": "brouillon"},
        {"SIREN": "5", "Entreprise": "E", "Fil Gmail": "e", "Statut": "entretien"},
    ])
    g = FauxGmail({"a": [moi, msg("rh@a.fr", "Avec plaisir, appelez-moi")],
                   "b": [moi, msg("rh@b.fr", "Merci de ne plus nous écrire")],
                   "c": [moi, msg("mailer-daemon@googlemail.com", "Address not found")],
                   "d": [moi], "e": [moi, msg("rh@e.fr", "ok")]})
    envoi.suivre(t, g, cfg)
    statuts = [l["Statut"] for l in t.lire()]
    assert statuts == ["réponse reçue", "refus", "mail invalide", "envoyé", "entretien"]
    assert t.lire()[3]["Date envoi"]


def test_quota_compte_le_journal_du_jour(cfg, lettres_simulees):
    cfg["envoi"]["plafond_jour"] = 2
    journal = [{"Date": "2027-03-02", "Action": "relance 1", "Résultat": "envoyé"},
               {"Date": "2027-03-01", "Action": "candidature", "Résultat": "envoyé"}]
    g = FauxGmail()
    envoi.envoyer_candidatures(TableauMemoire(_prets(3), journal), g, cfg, attendre=lambda s: None,
                               horloge=lambda: MARDI_10H)
    assert len(g.envoyes) == 1


# --- Recherche avancée ---

from alternance import avancee  # noqa: E402


def test_avancee_nettoyer_recalcule_la_fiabilite():
    brut = {"site": "https://www.datasud.fr", "mail": "Recrutement@DataSud.fr ", "fiabilite": "autre",
            "telephone": "+33 (0)4 91 00 00 00", "offres": [{"titre": "Alternant data", "url": "https://x.fr/o"}, "bruit"],
            "sources": ["https://www.datasud.fr/contact", "pas une url"]}
    r = avancee.nettoyer(brut)
    assert r["mail"] == "recrutement@datasud.fr" and r["fiabilite"] == "rh"
    assert r["telephone"] == "04 91 00 00 00"
    assert r["offres"] == [{"titre": "Alternant data", "url": "https://x.fr/o"}]
    assert r["sources"] == ["https://www.datasud.fr/contact"]
    # Claude annonce « rh » pour une adresse hors du domaine du site : rétrogradée en « autre ».
    r = avancee.nettoyer({"site": "https://datasud.fr", "mail": "jobs@gmail.com", "fiabilite": "rh"})
    assert r["fiabilite"] == "autre"
    # Adresse mal formée ou absente : rien.
    assert avancee.nettoyer({"mail": "contact at datasud"})["fiabilite"] == "aucun"


def test_avancee_champs_a_appliquer(cfg):
    r = avancee.nettoyer({"site": "https://datasud.fr", "mail": "contact@datasud.fr", "telephone": "0491000000",
                          "offres": [{"titre": "Alternance data", "url": "https://datasud.fr/jobs/1"}]})
    champs = avancee.champs_a_appliquer(r, {"Statut": "sans mail", "Offre": ""}, cfg)
    assert champs["Statut"] == "prêt" and champs["Fiabilité mail"] == "générique"
    assert champs["Offre"] == "Alternance data" and champs["Lien offre"] == "https://datasud.fr/jobs/1"
    # Rien trouvé : on n'efface pas le mail existant et on ne touche pas au statut.
    vide = avancee.champs_a_appliquer(avancee.nettoyer({}), {"Statut": "envoyé"}, cfg)
    assert vide == {}
    # Statut avancé (déjà envoyée) : jamais remis à « prêt ».
    assert "Statut" not in avancee.champs_a_appliquer(r, {"Statut": "envoyé"}, cfg)


def test_avancee_rechercher_avec_claude_simule(cfg, tmp_path, monkeypatch):
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "recherche-avancee.md").write_text("Pour {{un_contrat}}.", encoding="utf-8")
    monkeypatch.setattr(avancee, "RACINE", tmp_path)
    monkeypatch.setattr(lettre, "RACINE", tmp_path)
    vu = {}

    def appel(texte, modele):
        vu["texte"] = texte
        return 'Voici : {"site": "https://datasud.fr", "mail": "rh@datasud.fr", "resume": "Data Sud fait de la data."}'

    r = avancee.rechercher({"SIREN": "123456789", "Entreprise": "Data Sud", "Ville": "Marseille",
                            "_precisions": "éditeur de tableaux de bord"}, cfg, appel=appel)
    assert "Pour une alternance." in vu["texte"]
    assert "Data Sud" in vu["texte"] and "éditeur de tableaux de bord" in vu["texte"]
    assert r["fiabilite"] == "rh"
    assert (tmp_path / "data" / "sites" / "123456789.txt").read_text(encoding="utf-8") == "Data Sud fait de la data."


def test_avancee_annuaire_et_nouvelle_ligne(cfg):
    class Rep:
        status_code = 200

        def json(self):
            return json.loads((FIX / "annuaire_62.02A_13.json").read_text(encoding="utf-8"))

    class Session:
        def get(self, url, params, timeout):
            assert "q" in params
            return Rep()

    candidats = avancee.chercher_dans_annuaire("Capgemini", "Marseille", cfg, session=Session())
    assert candidats and all(c["SIREN"] for c in candidats)
    l = avancee.nouvelle_ligne(candidats[0], cfg)
    assert l["Statut"] == "à enrichir" and l["Source"] == "manuel" and l["Score"].isdigit()


# --- Recherche de contacts : vérification du site et sources ouvertes ---

from alternance import __main__ as cli  # noqa: E402
from alternance.enrichir import contacts_osm, verifier_site  # noqa: E402

LIGNE_DS = {"SIREN": "123456789", "Entreprise": "DATA SUD", "Adresse": "10 rue de Rome 13001 Marseille"}


def test_mails_masques_cloudflare_et_echappes():
    # contact@datasud.fr chiffré par Cloudflare avec la clé 0x42
    code = "42" + "".join(f"{ord(c) ^ 0x42:02x}" for c in "contact@datasud.fr")
    assert extraire_mails(f'<a href="/cdn-cgi/l/email-protection#{code}">[email protected]</a>') == ["contact@datasud.fr"]
    assert extraire_mails('{"html":"\\u003ccontact.rh@naos.com\\u003e"}') == ["contact.rh@naos.com"]
    assert extraire_mails("jobs&#64;datasud.fr") == ["jobs@datasud.fr"]
    assert extraire_tels('<a href="tel:+33491223344">Appeler</a>') == ["04 91 22 33 44"]


def test_verifier_site():
    assert verifier_site("Mentions légales : SAS au capital, RCS Marseille 123 456 789", LIGNE_DS) == "confirmé"
    assert verifier_site("Nos bureaux : 13001 Marseille", LIGNE_DS) == "probable"
    assert verifier_site("Bienvenue chez Data-Sud, conseil", LIGNE_DS) == "probable"
    assert verifier_site("Data conseil à Lyon", LIGNE_DS) == "douteux"
    assert verifier_site("This domain is for sale", LIGNE_DS) == "parking"
    # Nom d'un seul mot : le nom seul ne suffit pas (ex. mairie de Piana pour l'entreprise PIANA).
    assert verifier_site("Mairie de Piana, Corse", {"SIREN": "999999999", "Entreprise": "PIANA", "Adresse": "13001 Marseille"}) == "douteux"


def test_choix_du_mail_webmail_sur_site_verifie():
    assert choisir_mail(["cabinet.durand@orange.fr"], "https://durand.fr", webmail_ok=True) == ("cabinet.durand@orange.fr", "générique")
    assert choisir_mail(["cabinet.durand@orange.fr"], "https://durand.fr") == ("cabinet.durand@orange.fr", "autre")


def test_site_devine_faux_ne_donne_ni_mail_ni_telephone(cfg):
    s = FausseSession({"https://www.datasud.fr": "<p>DataSud Lyon, une autre entreprise</p><a href='/contact'>Contact</a>",
                       "https://www.datasud.fr/contact": "<p>contact@datasud.fr, 04 72 00 00 00, 69002 Lyon</p>"})
    ligne = dict(LIGNE_DS, Entreprise="DATASUD")
    champs = enrichir_ligne(ligne, cfg, s, attendre=lambda x: None)
    assert "Mail" not in champs and "Téléphone" not in champs and "Site web" not in champs
    assert champs["Fiabilité mail"] == "aucun" and "non rattaché" in champs["Notes"] and champs["_accueil"] == ""


def test_site_confirme_par_le_siren(cfg):
    s = FausseSession({"https://www.datasud.fr": "DataSud <a href='/mentions-legales'>Mentions légales</a>",
                       "https://www.datasud.fr/mentions-legales": "<p>SIREN 123 456 789 — hello@datasud.fr — 04 91 00 00 00</p>"})
    champs = enrichir_ligne(dict(LIGNE_DS, Entreprise="DATASUD"), cfg, s, attendre=lambda x: None)
    assert champs["Site web"] == "https://www.datasud.fr" and champs["Mail"] == "hello@datasud.fr"
    assert champs["Fiabilité mail"] == "générique" and champs["Téléphone"] == "04 91 00 00 00"


def test_contacts_openstreetmap():
    s = FausseSession({
        "https://api-adresse.data.gouv.fr/search": json.dumps({"features": [{"geometry": {"coordinates": [5.37, 43.29]}}]}),
        "https://overpass-api.de/api/interpreter": json.dumps({"elements": [
            {"tags": {"name": "Data Sud", "phone": "+33 4 91 11 22 33", "email": "contact@datasud.fr", "website": "https://datasud.fr"}}]}),
    })
    assert contacts_osm(LIGNE_DS, s) == {"telephone": "04 91 11 22 33", "mail": "contact@datasud.fr", "site": "https://datasud.fr"}
    assert contacts_osm({"Entreprise": "X", "Adresse": ""}, s) == {}


def test_statut_contact(cfg):
    assert cli.statut_contact({"Mail": "a@b.fr", "Fiabilité mail": "rh"}, cfg, "sans mail") == "prêt"
    assert cli.statut_contact({"Mail": "a@b.fr", "Fiabilité mail": "générique"}, cfg, "lettre prête") == "lettre prête"
    assert cli.statut_contact({"Mail": "a@gmail.com", "Fiabilité mail": "autre", "Téléphone": "04 91 00 00 00"}, cfg, "prêt") == "à appeler"
    assert cli.statut_contact({"Fiabilité mail": "aucun"}, cfg, "à enrichir") == "sans mail"
    assert cli.ajouter_note("site injoignable", "site injoignable") == "site injoignable"
    assert cli.ajouter_note("a", "b") == "a\nb"


def test_avancee_site_non_verifie_bride_la_fiabilite():
    r = avancee.nettoyer({"site": "https://datasud.fr", "site_verifie": False, "mail": "contact@datasud.fr"})
    assert r["fiabilite"] == "autre"
    r = avancee.nettoyer({"site": "https://durand.fr", "site_verifie": True, "mail": "cabinet.durand@orange.fr"})
    assert r["fiabilite"] == "générique"


def test_site_rejete_efface_les_anciens_contacts(cfg):
    # Cas réel : PIANA avait reçu le standard de la mairie de Piana lors d'un ancien passage.
    s = FausseSession({"https://www.piana.fr": "<p>Mairie de Piana, 20115 Piana, 04 95 27 80 28, mairie.piana@orange.fr</p>"})
    ligne = {"SIREN": "999999999", "Entreprise": "PIANA", "Adresse": "1 rue X 13001 Marseille", "Site web": "https://www.piana.fr",
             "Mail": "mairie.piana@orange.fr", "Fiabilité mail": "autre", "Téléphone": "04 95 27 80 28"}
    champs = enrichir_ligne(ligne, cfg, s, attendre=lambda x: None)
    assert champs["Mail"] == "" and champs["Téléphone"] == "" and champs["Fiabilité mail"] == "aucun"
    assert champs["_site_rejete"] and cli.statut_contact(dict(ligne, **champs), cfg, "sans mail") == "sans mail"
    # Un contact saisi à la main, absent du faux site, reste en place.
    champs = enrichir_ligne(dict(ligne, Mail="rh@piana-tech.fr", **{"Téléphone": "04 91 00 00 00"}), cfg, s, attendre=lambda x: None)
    assert "Mail" not in champs and "Téléphone" not in champs


def test_telephones_jamais_pris_dans_le_code_brut():
    from alternance.enrichir import _tels_de_page
    page = '<script>var id="0487476836"; x={"telephone": "+33 4 91 22 33 44"}</script><a href="tel:0491000000">Appeler</a>'
    assert _tels_de_page(page, "Accueil") == ["04 91 00 00 00", "04 91 22 33 44"]


def test_mentions_legales_lues_avant_les_autres_liens_et_redirection_suivie(cfg):
    class Session(FausseSession):  # datasud.fr redirige vers datasud.com
        def get(self, url, **kw):
            rep = super().get(url.replace("www.datasud.fr", "www.datasud.com"), **kw)
            rep.url = url.replace("www.datasud.fr", "www.datasud.com")
            return rep
    liens = "".join(f"<a href='/equipe/{i}'>Equipe {i}</a>" for i in range(40))
    pages = {"https://www.datasud.com": liens + "<a href='/infos/mentions'>Mentions légales</a>",
             "https://www.datasud.com/infos/mentions": "SIREN 123 456 789, contact@datasud.com, 04 91 00 00 00"}
    pages |= {f"https://www.datasud.com/equipe/{i}": "équipe" for i in range(40)}
    s = Session(pages)
    champs = enrichir_ligne(dict(LIGNE_DS, **{"Entreprise": "DATASUD", "Site web": "https://www.datasud.fr"}), cfg, s, attendre=lambda x: None)
    assert champs["Mail"] == "contact@datasud.com" and champs["Fiabilité mail"] == "générique"
    assert not any("/equipe/" in u for u in s.vues)  # confirmé tout de suite : on s'arrête là


def test_siren_et_tva_ne_sont_pas_des_telephones():
    for faux in ("TVA FR04798239349", "VAT BE0477472701", "SIRET 408 478 733 00038", "n° 0123456789012", "RCS 12 04 91 22 33 44"):
        assert extraire_tels(faux) == [], faux
    assert extraire_tels("Tél.04.91.22.33.44, fax 04 91 22 33 45.") == ["04 91 22 33 44", "04 91 22 33 45"]
    # Adresse d'un bureau étranger (cas réel INFIOS) : gardée, mais jamais envoyée seule.
    assert choisir_mail(["info.sc.bdn@infios.com"], "https://infios.com")[1] == "autre"


def test_deux_telephones_dans_des_blocs_voisins(cfg):
    s = FausseSession({"https://datasud.fr": "<p>04 91 22 33 44</p><p>04 91 22 33 45</p><p>13001 Marseille</p>"})
    champs = enrichir_ligne(dict(LIGNE_DS, **{"Site web": "https://datasud.fr"}), cfg, s, attendre=lambda x: None)
    assert champs["Téléphone"] == "04 91 22 33 44"
