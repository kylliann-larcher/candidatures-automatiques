"""Journal texte du jour dans logs/AAAA-MM-JJ.log (jamais de secret)."""
from __future__ import annotations

from .config import RACINE
from .util import maintenant


def log(message: str) -> None:
    t = maintenant()
    dossier = RACINE / "logs"
    dossier.mkdir(exist_ok=True)
    with open(dossier / f"{t:%Y-%m-%d}.log", "a", encoding="utf-8") as f:
        f.write(f"{t:%H:%M:%S} {message}\n")
    print(message, flush=True)
