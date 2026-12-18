"""Premier lancement chez une autre personne : dossier vierge, page Configuration, lettres à son nom."""
import base64
import json
import shutil

import pytest
import yaml

from alternance import __main__ as cli
from alternance import config, configuration, lettre


@pytest.fixture
def vierge(tmp_path, monkeypatch):
    """Copie du dépôt sans rien de personnel."""
    for f in ("config.yaml", "metiers.yaml"):
        shutil.copy(config.RACINE / f, tmp_path / f)
    monkeypatch.delenv("ALTERNANCE_SECRETS", raising=False)
    monkeypatch.setattr(config, "RACINE", tmp_path)
    monkeypatch.setattr(configuration, "RACINE", tmp_path)
    monkeypatch.setattr(configuration, "charger", lambda: config.charger(tmp_path))
    return tmp_path


def saisie(**profil):
    return {"profil": {"prenom": "Camille", "nom": "Durand", "email": "c.durand@gmail.com", "contrat": "stage",
                       "recherche": "Stage en comptabilité", "disponibilite": "avril 2027", **profil},
            "recherche": {"rayon_km": "30", "metier": "comptabilite-gestion", "naf_coeur": ["69.20z"], "naf_autres": [],
                          "romes": ["M1203"], "villes": [{"nom": "Lyon", "lat": 45.758, "lon": 4.8351, "departement": "69"}]},
            "exclusions": ["Mon Employeur", "123 456 789", ""]}


def test_depot_vierge_liste_ce_qui_manque(vierge):
    e = configuration.etat()
    assert {"prénom", "CV en PDF", "au moins une ville", "métier"} <= set(e["manques"])
    assert not configuration.pret()
    assert config.dossier_secrets() == vierge / ".secrets"


def test_secrets_dans_un_espace_parent_existant(vierge, monkeypatch):
    depot = vierge / "projets" / "depot"
    depot.mkdir(parents=True)
    (vierge / ".secrets" / "recherche-alternance").mkdir(parents=True)
    monkeypatch.setattr(config, "RACINE", depot)
    assert config.dossier_secrets() == vierge / ".secrets" / "recherche-alternance"


def test_enregistrer_puis_relire(vierge):
    configuration.enregistrer(saisie())
    c = config.charger(vierge)
    assert c["profil"]["prenom"] == "Camille" and c["recherche"]["naf_coeur"] == ["69.20Z"]
    assert c["recherche"]["villes"][0]["departement"] == "69" and c["recherche"]["rayon_km"] == 30
    assert c["exclusions"] == {"noms": ["Mon Employeur"], "siren": ["123456789"]}
    assert c["envoi"]["actif"] is False and c["envoi"]["plafond_jour"] == 12
    assert configuration.etat()["manques"] == ["CV en PDF"]


def test_enregistrer_garde_le_sheet_et_les_reglages_avances(vierge):
    configuration.enregistrer(saisie())
    config.ecrire_sheet_id("abc", vierge)
    config.ecrire_envoi_actif(True, vierge)
    f = vierge / "config.local.yaml"
    local = yaml.safe_load(f.read_text(encoding="utf-8"))
    local["envoi"]["plafond_jour"] = 5
    local["recherche"]["diplome"] = "x"
    f.write_text(yaml.safe_dump(local, allow_unicode=True), encoding="utf-8")
    configuration.enregistrer(saisie(prenom="Sacha"))
    c = config.charger(vierge)
    assert (c["profil"]["prenom"], c["sheet_id"], c["envoi"]["actif"], c["envoi"]["plafond_jour"],
            c["recherche"]["diplome"]) == ("Sacha", "abc", True, 5, "x")
    config.ecrire_envoi_actif(False, vierge)  # l'interrupteur de l'interface marche encore
    assert config.charger(vierge)["envoi"]["actif"] is False


@pytest.mark.parametrize("modif", [
    {"profil": {"contrat": "cdi"}}, {"profil": {"email": "pas un mail"}},
    {"recherche": {"naf_coeur": ["6920"]}}, {"recherche": {"villes": [{"nom": "Lyon"}]}},
])
def test_saisies_refusees_sans_rien_ecrire(vierge, modif):
    d = saisie()
    for bloc, champs in modif.items():
        d[bloc].update(champs)
    with pytest.raises(config.ErreurConfig):
        configuration.enregistrer(d)
    assert not (vierge / "config.local.yaml").exists()


def test_cv_et_acces(vierge):
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(200, 200)
    w.write(vierge / "x.pdf")
    configuration.enregistrer(saisie())
    assert configuration.recevoir_cv(base64.b64encode((vierge / "x.pdf").read_bytes()).decode()) == ""
    assert configuration.etat()["manques"] == []
    with pytest.raises(config.ErreurConfig):
        configuration.recevoir_cv(base64.b64encode(b"pas un pdf").decode())
    with pytest.raises(config.ErreurConfig):
        configuration.recevoir_client_google('{"web": {}}')
    with pytest.raises(config.ErreurConfig, match="code secret"):
        configuration.recevoir_client_google('{"installed": {"client_id": "a"}}')
    configuration.recevoir_client_google(json.dumps({"installed": {"client_id": "a", "client_secret": "SECRET"}}))
    configuration.enregistrer_cle_lba("JETON")
    e = configuration.etat()
    assert e["acces"]["google_client"] and e["acces"]["lba"]
    assert "SECRET" not in json.dumps(e) and "JETON" not in json.dumps(e)


def test_commande_refusee_si_configuration_incomplete(vierge):
    with pytest.raises(config.ErreurConfig, match="Configuration incomplète"):
        cli.executer("chercher", config.charger(vierge), None)


def test_consignes_au_nom_du_candidat():
    p = saisie(accord="féminin", style="Ton posé.")["profil"]
    texte = lettre.consignes(p).split("# Règles du humanizer")[0] + lettre.consigne("recherche-avancee", p)
    assert "Stage en comptabilité, avril 2027" in texte and "un stage" in texte and "au féminin" in texte
    assert "Ton posé." in texte and "{{" not in texte
    assert "Data" not in texte and "alternance" not in texte


def test_metiers_bien_formes():
    for cle, m in configuration.metiers().items():
        assert m["nom"] and m["naf_coeur"] and m["romes"], cle
        assert all(configuration.RE_NAF.fullmatch(c) for c in m["naf_coeur"] + m["naf_autres"]), cle
        assert all(configuration.RE_ROME.fullmatch(c) for c in m["romes"]), cle
