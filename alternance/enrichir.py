"""Recherche du site, du mail et du téléphone d'une entreprise, sans moteur de recherche.

Sources, dans l'ordre : le site déjà connu, Wikidata (site officiel par SIREN), un site deviné ;
lecture du site (plan du site, pages contact, mentions légales, données structurées) ;
puis OpenStreetMap autour de l'adresse de l'établissement. Un site n'est cru que si l'on y
retrouve le SIREN, le code postal de l'établissement ou le nom complet de l'entreprise.
"""
from __future__ import annotations

import html as html_lib
import re
import threading
import time
from urllib.parse import unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from .util import normaliser_tel

UA = "Mozilla/5.0 (compatible; recherche-alternance/1.0)"

CHEMINS = ["", "/contact", "/nous-contacter", "/contactez-nous", "/fr/contact", "/mentions-legales",
           "/mentions-legales/", "/fr/mentions-legales", "/legal", "/carrieres", "/recrutement", "/rejoignez-nous"]
MOTS_LIENS = ("contact", "mention", "legal", "carri", "recrut", "emploi", "jobs", "rejoindre", "propos", "about",
              "equipe", "team", "societe", "entreprise")
MOTS_PARKING = ("domainmarket", "this domain is for sale", "domain is for sale", "buy this domain", "sedo.com",
                "afternic", "hugedomains", "parkingcrew", "ce nom de domaine est à vendre", "domaine est en vente")
WEBMAILS = ("gmail.com", "orange.fr", "wanadoo.fr", "free.fr", "hotmail.fr", "hotmail.com", "outlook.fr",
            "outlook.com", "laposte.net", "sfr.fr", "yahoo.fr", "yahoo.com", "icloud.com", "neuf.fr", "live.fr",
            "bbox.fr", "aliceadsl.fr", "club-internet.fr")
UA_API = "recherche-alternance/1.0 (outil personnel de candidature)"
# Wikidata et OpenStreetMap sont des services partagés : une seule requête à la fois, même en parallèle.
VERROU_API = threading.Lock()

PREFIXES_RH = ("recrutement", "rh", "jobs", "job", "carriere", "carrieres", "emploi", "talents",
               "talent", "careers", "hr", "candidature", "stage", "alternance")
PREFIXES_GENERIQUES = ("contact", "info", "infos", "hello", "bonjour", "accueil", "secretariat", "admin")
A_IGNORER = ("noreply", "no-reply", "nepasrepondre", "dpo", "rgpd", "privacy", "webmaster", "abuse",
             "postmaster", "mailer-daemon", "support", "sav", "facturation", "compta")
# Adresses d'exemple des formulaires (« nom@entreprise.fr ») et domaines techniques : jamais retenues.
EXEMPLES = ("nom@", "prenom", "votre", "you@", "name@", "email@", "adresse@", "mon.mail", "john.doe", "jane.doe")
DOMAINES_IGNORES = ("wix", "sentry", "example", "domain.com", "email.com", "votre", "exemple", "sentry.io",
                    "entreprise.fr", "entreprise.com", "company.com", "email.fr", "mystore.com",
                    "domainmarket", "monsite", "yourdomain", "mondomaine",
                    "godaddy", "wordpress", "squarespace", "jimdo", "o2switch", "ovh.net")

RE_MAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", re.I)
RE_MAIL_AT = re.compile(r"([a-z0-9._%+-]+)\s*[\[(]\s*(?:at|arobase)\s*[\])]\s*([a-z0-9.-]+)\s*[\[(]\s*(?:dot|point)\s*[\])]\s*([a-z]{2,})", re.I)
# Bornes strictes : un SIREN, un SIRET ou un numéro de TVA (FR04798239349) n'est pas un téléphone.
RE_TEL = re.compile(r"(?<![A-Za-z\d])(?<!\d[ \u00a0.])(?:\+33\s?\(?0?\)?\s?|0033\s?|0)[1-9](?:[\s.\-]?\d{2}){4}(?![ \u00a0.]?\d)")


def domaine(url: str) -> str:
    net = urlparse(url if "//" in url else "http://" + url).netloc.lower()
    return net[4:] if net.startswith("www.") else net


def meme_domaine(mail: str, site: str) -> bool:
    """Même domaine, sous-domaine compris, ou même nom avec une autre extension (.fr / .com)."""
    if not site:
        return False
    d_mail, d_site = mail.split("@", 1)[1].lower(), domaine(site)
    racine = ".".join(d_site.split(".")[-2:])
    if d_mail == d_site or d_mail == racine or d_mail.endswith("." + racine):
        return True
    return d_mail.split(".")[-2:-1] == d_site.split(".")[-2:-1]


def _cfemail(code: str) -> str:
    """Décode une adresse masquée par Cloudflare (data-cfemail)."""
    try:
        cle = int(code[:2], 16)
        return "".join(chr(int(code[i:i + 2], 16) ^ cle) for i in range(2, len(code), 2))
    except ValueError:
        return ""


def extraire_mails(html: str) -> list[str]:
    texte = unquote(html)
    texte = re.sub(r"\\u00([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), texte)
    texte = html_lib.unescape(texte)
    codes = re.findall(r'(?:data-cfemail="|email-protection#)([0-9a-fA-F]{4,})', texte)
    caches = [_cfemail(c) for c in codes]
    trouves = [c for c in caches if "@" in c] + RE_MAIL.findall(texte)
    trouves += [f"{a}@{b}.{c}" for a, b, c in RE_MAIL_AT.findall(texte)]
    vus, out = set(), []
    for m in trouves:
        m = m.lower().strip(".")
        if m in vus or re.search(r"@\d+x\.|\.(png|jpe?g|gif|svg|webp|css|js)$", m):
            continue
        vus.add(m)
        out.append(m)
    return out


def extraire_tels(texte: str) -> list[str]:
    out = []
    texte = re.sub(r'href=["\']tel:([^"\']+)["\']', lambda m: " " + unquote(m.group(1)) + " ", texte)
    for brut in RE_TEL.findall(texte):
        t = normaliser_tel(brut)
        if t and t not in out:
            out.append(t)
    return out


def choisir_mail(mails: list[str], site: str, webmail_ok: bool = False) -> tuple[str, str]:
    """Rend (mail, fiabilité) avec fiabilité parmi rh, générique, autre, aucun.

    webmail_ok : une adresse gmail.com, orange.fr… publiée sur le site vérifié de l'entreprise
    (courant pour les petites structures) compte comme son adresse générique.
    """
    candidats = []
    for m in mails:
        local, _, dom = m.partition("@")
        if any(x in local for x in A_IGNORER) or any(x in dom for x in DOMAINES_IGNORES) or any(m.startswith(x) for x in EXEMPLES):
            continue
        candidats.append(m)
    for prefixes, niveau in ((PREFIXES_RH, "rh"), (PREFIXES_GENERIQUES, "générique")):
        for m in candidats:
            local = m.split("@")[0]
            if any(local == p or local.startswith(p + ".") or local.startswith(p + "-") or local.startswith(p + "_")
                   for p in prefixes) and meme_domaine(m, site) and len(re.split(r"[._-]", local)) <= 2:
                return m, niveau
    if webmail_ok:
        for m in candidats:
            if m.split("@")[1] in WEBMAILS:
                return m, "générique"
    for m in candidats:
        if meme_domaine(m, site):
            return m, "autre"
    return (candidats[0], "autre") if candidats else ("", "aucun")


def choisir_tel(tels: list[str]) -> str:
    fixes = [t for t in tels if not t.startswith(("06", "07"))]
    return (fixes or tels or [""])[0]


FORMES_JURIDIQUES = {"sas", "sasu", "sarl", "eurl", "sa", "sci", "snc", "scop", "selarl", "groupe", "group",
                     "france", "societe", "ste", "et", "de", "des", "du", "la", "le", "les", "l", "d"}


def slugs(nom: str) -> list[str]:
    """Noms de domaine probables pour une entreprise : « Data Sud SAS » -> datasud, data-sud."""
    nom = re.sub(r"\(.*?\)", " ", nom.lower())
    nom = (nom.replace("é", "e").replace("è", "e").replace("ê", "e").replace("à", "a").replace("ç", "c")
              .replace("ô", "o").replace("î", "i").replace("ù", "u").replace("&", " "))
    mots = [m for m in re.findall(r"[a-z0-9]+", nom) if m not in FORMES_JURIDIQUES]
    if not mots:
        return []
    out = ["".join(mots), "-".join(mots)]
    if len(mots) > 1:
        out.append(mots[0])
    return [s for i, s in enumerate(out) if s and s not in out[:i] and len(s) >= 3]


def deviner_site(nom: str, s: requests.Session, timeout: float = 10, attendre=time.sleep) -> str:
    """Essaie les adresses probables ; garde la première dont la page cite le nom de l'entreprise."""
    mots_nom = [m for m in re.findall(r"[a-z0-9]+", nom.lower()) if len(m) >= 3 and m not in FORMES_JURIDIQUES]
    for slug in slugs(nom)[:3]:
        for ext in (".fr", ".com"):
            url = f"https://www.{slug}{ext}"
            attendre(0.5)
            try:
                rep = s.get(url, headers={"User-Agent": UA}, timeout=timeout)
            except requests.RequestException:
                continue
            if rep.status_code == 200 and any(m in rep.text[:20000].lower() for m in mots_nom):
                return url
    return ""


def _sans_accents(s: str) -> str:
    for a, b in (("é", "e"), ("è", "e"), ("ê", "e"), ("à", "a"), ("â", "a"), ("ç", "c"), ("ô", "o"), ("î", "i"),
                 ("ï", "i"), ("ù", "u"), ("û", "u")):
        s = s.replace(a, b)
    return s


def verifier_site(texte: str, l: dict) -> str:
    """Le site est-il bien celui de cette entreprise ? confirmé, probable, douteux ou parking (domaine à vendre).

    confirmé : le SIREN figure sur le site (mentions légales obligatoires).
    probable : le code postal de l'établissement, ou le nom complet de l'entreprise (au moins deux mots).
    """
    bas = _sans_accents(texte.lower())
    if any(m in bas for m in MOTS_PARKING):
        return "parking"
    siren = str(l.get("SIREN") or "")
    if len(siren) == 9 and siren in re.sub(r"[\s\u00a0.\-]", "", texte):
        return "confirmé"
    cp = re.search(r"\b(\d{5})\b", l.get("Adresse") or "")
    if cp and re.search(r"\b" + cp.group(1) + r"\b", texte):
        return "probable"
    nom = _sans_accents(re.sub(r"\(.*?\)", " ", (l.get("Entreprise") or "").lower()))
    mots = [m for m in re.findall(r"[a-z0-9]+", nom) if m not in FORMES_JURIDIQUES]
    if len(mots) >= 2 and re.search(r"[\s\-_]*".join(map(re.escape, mots)), bas):
        return "probable"
    return "douteux"


def site_wikidata(siren: str, s: requests.Session, timeout: float = 10) -> str:
    """Site officiel déclaré sur Wikidata pour ce SIREN (grandes entreprises surtout)."""
    if not re.fullmatch(r"\d{9}", siren or ""):
        return ""
    req = f'SELECT ?site WHERE {{ ?e wdt:P1616 "{siren}"; wdt:P856 ?site. }} LIMIT 1'
    try:
        with VERROU_API:
            rep = s.get("https://query.wikidata.org/sparql", params={"query": req, "format": "json"},
                        headers={"User-Agent": UA_API, "Accept": "application/sparql-results+json"}, timeout=timeout)
        lignes = rep.json()["results"]["bindings"] if rep.status_code == 200 else []
    except (requests.RequestException, ValueError, KeyError):
        return ""
    return lignes[0]["site"]["value"] if lignes else ""


def contacts_osm(l: dict, s: requests.Session, timeout: float = 20) -> dict:
    """Téléphone, mail et site d'un lieu OpenStreetMap portant le nom de l'entreprise, à moins de 400 m
    de l'adresse de l'établissement (adresse géocodée par la Base Adresse Nationale)."""
    nom = _sans_accents(re.sub(r"\(.*?\)", " ", (l.get("Entreprise") or "").lower()))
    mots = sorted((m for m in re.findall(r"[a-z0-9]+", nom) if m not in FORMES_JURIDIQUES and len(m) >= 3),
                  key=len, reverse=True)
    if not mots or not l.get("Adresse"):
        return {}
    try:
        geo = s.get("https://api-adresse.data.gouv.fr/search/", params={"q": l["Adresse"], "limit": 1},
                    headers={"User-Agent": UA_API}, timeout=timeout)
        lon, lat = geo.json()["features"][0]["geometry"]["coordinates"]
        q = f'[out:json][timeout:20];nwr(around:400,{lat},{lon})["name"~"{re.escape(mots[0])}",i];out tags 5;'
        with VERROU_API:
            rep = s.get("https://overpass-api.de/api/interpreter", params={"data": q},
                        headers={"User-Agent": UA_API}, timeout=timeout)
        elements = rep.json().get("elements", []) if rep.status_code == 200 else []
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        return {}
    for e in elements:
        tags = e.get("tags", {})
        tel = tags.get("phone") or tags.get("contact:phone") or ""
        out = {"telephone": normaliser_tel(tel.split(";")[0]) or "",
               "mail": (tags.get("email") or tags.get("contact:email") or "").split(";")[0].strip().lower(),
               "site": tags.get("website") or tags.get("contact:website") or ""}
        if any(out.values()):
            return out
    return {}


def _lire_plan(site: str, s: requests.Session, timeout: float) -> list[str]:
    """Pages utiles annoncées par le plan du site (sitemap.xml)."""
    try:
        rep = s.get(urljoin(site + "/", "sitemap.xml"), headers={"User-Agent": UA}, timeout=timeout)
    except requests.RequestException:
        return []
    if rep.status_code != 200:
        return []
    urls = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", rep.text)
    if any(u.endswith(".xml") for u in urls) and len(urls) < 30:  # index de plans : on lit le premier
        try:
            sous = s.get(next(u for u in urls if u.endswith(".xml")), headers={"User-Agent": UA}, timeout=timeout)
            urls += re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sous.text) if sous.status_code == 200 else []
        except requests.RequestException:
            pass
    return [u for u in urls if not u.endswith(".xml") and domaine(u) == domaine(site)
            and any(m in u.lower() for m in MOTS_LIENS)][:8]


def _priorite(url: str, texte_lien: str = "") -> int:
    """Mentions légales d'abord (SIREN), puis contact, puis recrutement, puis le reste."""
    s = _sans_accents((url + " " + texte_lien).lower())
    for rang, mots in enumerate((("mention", "legal"), ("contact",), ("recrut", "carri", "emploi", "jobs", "rejoi"))):
        if any(m in s for m in mots):
            return rang
    return 3


def _tels_de_page(page: str, texte: str) -> list[str]:
    """Numéros visibles, liens tel: et données structurées ; jamais le code brut (suites de chiffres techniques)."""
    liens = re.findall(r"""href=["']tel:([^"']+)["']""", page, re.I)
    structures = re.findall(r'"telephone"\s*:\s*"([^"]+)"', page)
    return extraire_tels("\n".join([unquote(x) for x in liens] + structures + [texte]))


def lire_site(site: str, cfg: dict, s: requests.Session, attendre=time.sleep, l: dict | None = None) -> dict:
    """Parcourt le site : accueil, mentions légales, contact, recrutement, puis autres liens utiles.

    S'arrête dès que le site est confirmé (SIREN) et que mail et téléphone sont trouvés.
    """
    ce = cfg["enrichissement"]
    file: dict[str, float] = {}  # adresse -> priorité (les adresses devinées passent après les vrais liens)
    lues, mails, tels, textes = set(), [], [], []
    accueil, joignable, plan_lu, ok, base = "", False, False, 0, site
    url = site + "/"
    while url and ok < ce["pages_max"] and len(lues) < 2 * ce["pages_max"]:
        lues.add(url)
        attendre(ce["delai_requete_s"])
        rep = None
        try:
            rep = s.get(url, headers={"User-Agent": UA}, timeout=ce["timeout_s"])
        except requests.RequestException:
            if len(lues) == 1:
                break
        if len(lues) == 1:  # redirection (.fr vers .com…) : on suit le site réellement servi
            finale = urlparse(getattr(rep, "url", "") or url)
            base = f"{finale.scheme}://{finale.netloc}"
            lues.add(base + "/")
            for c in CHEMINS[1:]:
                file.setdefault(urljoin(base + "/", c.lstrip("/")), _priorite(c) + 0.5)
        if rep is not None and rep.status_code == 200 and "html" in rep.headers.get("Content-Type", "html"):
            joignable, ok = True, ok + 1
            page = rep.text
            soup = BeautifulSoup(page, "html.parser")
            texte = soup.get_text(" ", strip=True)
            textes.append(texte)
            accueil = accueil or texte[:1500]
            mails += [m for m in extraire_mails(page) if m not in mails]
            tels += [x for x in _tels_de_page(page, soup.get_text("\n", strip=True)) if x not in tels]
            for a in soup.find_all("a", href=True):
                lien = urljoin(getattr(rep, "url", "") or url, a["href"]).split("#")[0]
                if domaine(lien) == domaine(base) and any(m in (a.get_text() + a["href"]).lower() for m in MOTS_LIENS):
                    file[lien] = min(file.get(lien, 9), _priorite(a["href"], a.get_text()))
            if l and choisir_mail(mails, base)[1] in ("rh", "générique") and tels \
                    and verifier_site(" ".join(textes), l) == "confirmé":
                break
        if not plan_lu and len(lues) >= 4:
            plan_lu = True
            for u in _lire_plan(base, s, ce["timeout_s"]):
                file.setdefault(u, _priorite(u) + 0.2)
        reste = [u for u in file if u not in lues]
        url = min(reste, key=file.get) if reste else ""
    return {"joignable": joignable, "mails": mails, "tels": tels, "texte": " ".join(textes), "accueil": accueil,
            "base": base}


def enrichir_ligne(l: dict, cfg: dict, s: requests.Session | None = None, attendre=time.sleep) -> dict:
    """Rend les champs à mettre à jour : Site web, Mail, Fiabilité mail, Téléphone, Notes éventuelles.

    Un site qu'on ne peut pas rattacher à l'entreprise (ni SIREN, ni code postal, ni nom complet)
    ne fournit ni mail envoyable, ni téléphone, ni texte pour la lettre : c'est souvent un homonyme.
    """
    ce = cfg["enrichissement"]
    s = s or requests.Session()
    notes: list[str] = []
    connu = l.get("Site web") or ""
    site = connu or site_wikidata(str(l.get("SIREN") or ""), s, ce["timeout_s"]) \
        or deviner_site(l["Entreprise"], s, ce["timeout_s"], attendre)
    if site and not site.startswith("http"):
        site = "https://" + site
    mail, fiab, tel, accueil = "", "aucun", "", ""
    rejetes: set[str] = set()  # mails et téléphones lus sur un site qui n'est pas celui de l'entreprise
    if site:
        lu = lire_site(site, cfg, s, attendre, l)
        verif = verifier_site(lu["texte"], l) if lu["joignable"] else "injoignable"
        if verif in ("confirmé", "probable"):
            mail, fiab = choisir_mail(lu["mails"], lu["base"], webmail_ok=True)
            siren = str(l.get("SIREN") or "-")
            tel, accueil = choisir_tel([x for x in lu["tels"] if x.replace(" ", "")[1:] != siren]), lu["accueil"]
        elif verif == "injoignable":
            notes.append("site injoignable")
        else:
            notes.append(f"site {'à vendre' if verif == 'parking' else 'non rattaché à l’entreprise'} : {site}")
            rejetes = set(lu["mails"]) | set(lu["tels"])
            if not connu:
                site = ""  # site deviné faux : on ne le garde pas
    # Ce qu'un ancien passage avait pris sur ce faux site est effacé (ex. le standard de la mairie de Piana).
    ancien_mail, ancien_tel = l.get("Mail") or "", l.get("Téléphone") or ""
    efface_mail = bool(ancien_mail) and ancien_mail in rejetes
    efface_tel = bool(ancien_tel) and (normaliser_tel(ancien_tel) or ancien_tel) in rejetes
    if efface_mail or efface_tel:
        l = dict(l, **{"Mail": "" if efface_mail else ancien_mail, "Téléphone": "" if efface_tel else ancien_tel})
    if fiab not in ("rh", "générique") or not (tel or l.get("Téléphone")):
        osm = contacts_osm(l, s)
        tel = tel or osm.get("telephone", "")
        if fiab not in ("rh", "générique") and osm.get("mail"):
            m2, f2 = choisir_mail([osm["mail"]], osm.get("site") or site, webmail_ok=True)
            if f2 in ("rh", "générique"):
                mail, fiab = m2, f2
                notes.append("mail trouvé sur OpenStreetMap")
        if osm.get("telephone") and tel == osm["telephone"]:
            notes.append("téléphone trouvé sur OpenStreetMap")
    champs: dict = {"Fiabilité mail": fiab}
    if site and site != connu:
        champs["Site web"] = site
    if mail:
        champs["Mail"] = mail
    elif connu and site == connu and l.get("Mail") and meme_domaine(l["Mail"], connu) and notes \
            and notes[0].startswith("site "):
        champs["Mail"], champs["Fiabilité mail"] = l["Mail"], "autre"  # ancien mail pris sur un site non rattaché
    elif l.get("Mail"):
        champs.pop("Fiabilité mail")  # on ne touche pas à un mail saisi ou trouvé ailleurs
    if tel and not l.get("Téléphone"):
        champs["Téléphone"] = tel
    if notes:
        champs["Notes"] = " ; ".join(notes)
    if efface_mail and "Mail" not in champs:
        champs["Mail"] = ""
    if efface_tel and "Téléphone" not in champs:
        champs["Téléphone"] = ""
    champs["_accueil"] = accueil
    champs["_site_rejete"] = any(n.startswith(("site à vendre", "site non rattaché")) for n in notes)
    return champs
