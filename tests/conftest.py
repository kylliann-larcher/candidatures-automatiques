"""Configuration fixe des tests : jamais le config.local.yaml de la personne qui les lance."""
import shutil

import pytest
import yaml

from alternance import config


@pytest.fixture
def cfg_base(tmp_path_factory):
    d = tmp_path_factory.mktemp("config")
    shutil.copy(config.RACINE / "config.yaml", d / "config.yaml")
    data = yaml.safe_load((config.RACINE / "metiers.yaml").read_text(encoding="utf-8"))["data-ia"]
    data.pop("nom")
    villes = [{"nom": "Marseille", "lat": 43.2965, "lon": 5.3698, "departement": "13"},
              {"nom": "Aix-en-Provence", "lat": 43.5297, "lon": 5.4474, "departement": "13"},
              {"nom": "Toulon", "lat": 43.1242, "lon": 5.9280, "departement": "83"},
              {"nom": "Nice", "lat": 43.7102, "lon": 7.2620, "departement": "06"}]
    (d / "config.local.yaml").write_text(yaml.safe_dump({"recherche": dict(data, villes=villes)}), encoding="utf-8")
    return config.charger(d)
