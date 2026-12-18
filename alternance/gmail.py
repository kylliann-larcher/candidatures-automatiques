"""Envoi, brouillons et lecture des fils Gmail."""
from __future__ import annotations

import base64
from email.message import EmailMessage
from email.utils import parseaddr
from pathlib import Path


def service(creds):
    from googleapiclient.discovery import build
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def construire(de: str, a: str, objet: str, corps: str, piece: Path | None = None, nom_piece: str = "",
               en_reponse_a: str = "", thread_id: str = "") -> dict:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = de, a, objet
    if en_reponse_a:
        msg["In-Reply-To"] = en_reponse_a
        msg["References"] = en_reponse_a
    msg.set_content(corps)
    if piece:
        msg.add_attachment(Path(piece).read_bytes(), maintype="application", subtype="pdf",
                           filename=nom_piece or Path(piece).name)
    corps_api = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}
    if thread_id:
        corps_api["threadId"] = thread_id
    return corps_api


class Gmail:
    def __init__(self, svc):
        self.svc = svc

    def envoyer(self, message: dict) -> tuple[str, str]:
        r = self.svc.users().messages().send(userId="me", body=message).execute()
        return r["id"], r["threadId"]

    def brouillon(self, message: dict) -> tuple[str, str]:
        r = self.svc.users().drafts().create(userId="me", body={"message": message}).execute()
        return r["id"], r["message"]["threadId"]

    def fil(self, thread_id: str) -> list[dict]:
        """Messages du fil : expéditeur, date (ms), libellés, Message-ID, objet, extrait."""
        r = self.svc.users().threads().get(userId="me", id=thread_id, format="metadata",
                                           metadataHeaders=["From", "Message-ID", "Subject"]).execute()
        out = []
        for m in r.get("messages", []):
            h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
            out.append({"de": parseaddr(h.get("from", ""))[1].lower(), "date_ms": int(m.get("internalDate", 0)),
                        "libelles": m.get("labelIds", []), "message_id": h.get("message-id", ""),
                        "objet": h.get("subject", ""), "extrait": m.get("snippet", "")})
        return out

    def libeller(self, thread_id: str, nom: str) -> None:
        libs = self.svc.users().labels().list(userId="me").execute().get("labels", [])
        lid = next((l["id"] for l in libs if l["name"] == nom), None)
        if not lid:
            lid = self.svc.users().labels().create(userId="me", body={"name": nom}).execute()["id"]
        self.svc.users().threads().modify(userId="me", id=thread_id, body={"addLabelIds": [lid]}).execute()
