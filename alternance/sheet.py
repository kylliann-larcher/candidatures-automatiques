"""Google Sheet de suivi : onglets Entreprises et Journal.

Une ligne d'entreprise est un dict dont les clés sont les en-têtes de COLONNES ;
la clé « _ligne » donne son numéro dans l'onglet (2 = première ligne de données).
"""
from __future__ import annotations

from .util import maintenant

COLONNES = [
    "SIREN", "Entreprise", "Ville", "Adresse", "Distance (km)", "Secteur (NAF)", "Taille",
    "Site web", "Mail", "Fiabilité mail", "Téléphone", "Source", "Offre", "Lien offre",
    "Score", "Statut", "Date envoi", "Relance 1", "Relance 2", "Dernière réponse",
    "Fil Gmail", "Notes", "Mis à jour",
]
COLONNES_JOURNAL = ["Date", "Heure", "Action", "Entreprise", "Résultat"]

# Statuts que le candidat pose à la main : le programme ne touche plus jamais à ces lignes.
STATUTS_PROTEGES = {"exclu", "entretien", "refus", "réponse reçue"}

COULEURS = {  # statut -> (r, g, b) entre 0 et 1
    "à appeler": (1.0, 0.93, 0.85), "prêt": (0.85, 0.92, 1.0), "lettre prête": (0.78, 0.87, 1.0), "brouillon": (1.0, 0.95, 0.8),
    "envoyé": (0.87, 0.94, 0.87), "relance 1": (0.8, 0.9, 0.8), "relance 2": (0.72, 0.86, 0.72),
    "réponse reçue": (1.0, 0.9, 0.6), "entretien": (0.6, 0.9, 0.6), "refus": (0.95, 0.8, 0.8),
    "mail invalide": (0.9, 0.9, 0.9), "sans réponse": (0.93, 0.93, 0.93), "exclu": (0.8, 0.8, 0.8),
}


def ligne_vide() -> dict:
    return {c: "" for c in COLONNES}


def horodatage() -> str:
    return maintenant().strftime("%Y-%m-%d %H:%M")


class Tableau:
    """Interface commune au vrai Sheet et au tableau en mémoire des tests."""

    def lire(self) -> list[dict]:
        raise NotImplementedError

    def ajouter(self, lignes: list[dict]) -> None:
        raise NotImplementedError

    def maj(self, changements: list[tuple[int, dict]]) -> None:
        raise NotImplementedError

    def lire_journal(self) -> list[dict]:
        raise NotImplementedError

    def journaliser(self, action: str, entreprise: str, resultat: str) -> None:
        raise NotImplementedError


class TableauMemoire(Tableau):
    def __init__(self, lignes: list[dict] | None = None, journal: list[dict] | None = None):
        self.lignes = []
        self.journal = list(journal or [])
        self.ajouter(lignes or [])

    def lire(self) -> list[dict]:
        return [dict(l, _ligne=i + 2) for i, l in enumerate(self.lignes)]

    def ajouter(self, lignes: list[dict]) -> None:
        for l in lignes:
            base = ligne_vide()
            base.update({k: v for k, v in l.items() if k in COLONNES})
            self.lignes.append(base)

    def maj(self, changements: list[tuple[int, dict]]) -> None:
        for num, champs in changements:
            self.lignes[num - 2].update({k: v for k, v in champs.items() if k in COLONNES})

    def lire_journal(self) -> list[dict]:
        return list(self.journal)

    def journaliser(self, action: str, entreprise: str, resultat: str) -> None:
        t = maintenant()
        self.journal.append({"Date": f"{t:%Y-%m-%d}", "Heure": f"{t:%H:%M}", "Action": action,
                             "Entreprise": entreprise, "Résultat": resultat})


class TableauGoogle(Tableau):
    def __init__(self, client, sheet_id: str):
        self.sh = client.open_by_key(sheet_id)
        self.ws = self.sh.worksheet("Entreprises")
        self.wj = self.sh.worksheet("Journal")

    def lire(self) -> list[dict]:
        valeurs = self.ws.get_all_values()
        if not valeurs:
            return []
        entetes = valeurs[0]
        out = []
        for i, rang in enumerate(valeurs[1:], start=2):
            l = ligne_vide()
            l.update({e: (rang[j] if j < len(rang) else "") for j, e in enumerate(entetes) if e in COLONNES})
            l["_ligne"] = i
            out.append(l)
        return out

    def ajouter(self, lignes: list[dict]) -> None:
        if lignes:
            self.ws.append_rows([[str(l.get(c, "")) for c in COLONNES] for l in lignes],
                                value_input_option="RAW")

    def maj(self, changements: list[tuple[int, dict]]) -> None:
        from gspread.utils import rowcol_to_a1
        donnees = []
        for num, champs in changements:
            for k, v in champs.items():
                if k in COLONNES:
                    donnees.append({"range": rowcol_to_a1(num, COLONNES.index(k) + 1), "values": [[str(v)]]})
        if donnees:
            self.ws.batch_update(donnees, value_input_option="RAW")

    def lire_journal(self) -> list[dict]:
        valeurs = self.wj.get_all_values()
        return [dict(zip(valeurs[0], r)) for r in valeurs[1:]] if valeurs else []

    def journaliser(self, action: str, entreprise: str, resultat: str) -> None:
        t = maintenant()
        self.wj.append_row([f"{t:%Y-%m-%d}", f"{t:%H:%M}", action, entreprise, resultat],
                           value_input_option="RAW")


def creer_sheet(client, nom: str) -> str:
    """Crée le Sheet, ses deux onglets et leur mise en forme ; rend son ID."""
    sh = client.create(nom)
    ws = sh.sheet1
    ws.update_title("Entreprises")
    ws.resize(rows=1000, cols=len(COLONNES))
    ws.update([COLONNES], "A1", value_input_option="RAW")
    wj = sh.add_worksheet("Journal", rows=1000, cols=len(COLONNES_JOURNAL))
    wj.update([COLONNES_JOURNAL], "A1", value_input_option="RAW")
    col_statut = COLONNES.index("Statut")
    requetes = [
        {"updateSheetProperties": {"properties": {"sheetId": ws.id, "gridProperties": {"frozenRowCount": 1}},
                                   "fields": "gridProperties.frozenRowCount"}},
        {"updateSheetProperties": {"properties": {"sheetId": wj.id, "gridProperties": {"frozenRowCount": 1}},
                                   "fields": "gridProperties.frozenRowCount"}},
        {"repeatCell": {"range": {"sheetId": ws.id, "startRowIndex": 0, "endRowIndex": 1},
                        "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                        "fields": "userEnteredFormat.textFormat.bold"}},
        {"setBasicFilter": {"filter": {"range": {"sheetId": ws.id, "startRowIndex": 0,
                                                 "startColumnIndex": 0, "endColumnIndex": len(COLONNES)}}}},
    ]
    for statut, (r, g, b) in COULEURS.items():
        requetes.append({"addConditionalFormatRule": {"index": 0, "rule": {
            "ranges": [{"sheetId": ws.id, "startRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": len(COLONNES)}],
            "booleanRule": {
                "condition": {"type": "CUSTOM_FORMULA",
                              "values": [{"userEnteredValue": f'=${chr(65 + col_statut)}2="{statut}"'}]},
                "format": {"backgroundColor": {"red": r, "green": g, "blue": b}}}}}})
    sh.batch_update({"requests": requetes})
    return sh.id
