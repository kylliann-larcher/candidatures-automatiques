"""Connexion Google unique (Gmail + Sheets + Drive) par client OAuth « application de bureau »."""
from __future__ import annotations

from .config import ErreurConfig, dossier_secrets

SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
]


def identifiants(interactif: bool = False):
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    dossier = dossier_secrets()
    client, jeton = dossier / "google-client.json", dossier / "google-token.json"
    creds = Credentials.from_authorized_user_file(str(jeton), SCOPES) if jeton.exists() else None
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError:
            creds = None
    if not creds or not creds.valid:
        if not interactif:
            raise ErreurConfig("Accès Google absent ou expiré : page Configuration, bouton Google "
                               "(ou `python -m alternance init`).")
        if not client.exists():
            raise ErreurConfig(f"Client OAuth absent : enregistre google-client.json dans {dossier} "
                               "(guide : docs/mise-en-route.md, étape 2).")
        import json
        contenu = json.loads(client.read_text(encoding="utf-8"))
        if not (contenu.get("installed") or {}).get("client_secret"):
            raise ErreurConfig("google-client.json n'a pas de code secret : Google ne le donne qu'à sa création. "
                               "Dans la console, page Clients, ajoute un code secret au client et télécharge "
                               "le JSON tout de suite (guide : docs/mise-en-route.md, étape 2).")
        from google_auth_oauthlib.flow import InstalledAppFlow
        try:
            creds = InstalledAppFlow.from_client_secrets_file(str(client), SCOPES).run_local_server(
                port=0, timeout_seconds=300)
        except Exception as e:  # fenêtre fermée, accès refusé ou cases décochées
            raise ErreurConfig(f"Connexion Google non terminée ({type(e).__name__}). Recommence, et coche toutes "
                               "les autorisations demandées par Google.")
    dossier.mkdir(parents=True, exist_ok=True)
    jeton.write_text(creds.to_json(), encoding="utf-8")
    return creds
