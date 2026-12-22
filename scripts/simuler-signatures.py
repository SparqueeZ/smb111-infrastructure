#!/usr/bin/env python3
"""Séance de démonstration : N élèves signent en même temps dans Émarge (D-18).

Rejoue le parcours réel, par l'API publique d'Émarge (Traefik) et Keycloak :
  1. connexion Keycloak de demo-admin (gestionnaire, code TOTP), de demo-formateur et
     des élèves eleve01 à eleveNN (client emarge, code d'autorisation avec PKCE) ;
  2. demo-admin crée au besoin le groupe « Démo soutenance », y inscrit les élèves et
     planifie une séance de 5 minutes qui commence maintenant (salle DEMO) ;
  3. demo-formateur ouvre l'émargement et affiche le QR code ;
  4. tous les élèves scannent le QR puis signent en même temps.
Chaque signature acceptée incrémente emarge_signatures_total : KEDA en déduit le nombre
de pods de l'API.

Usage (lancé sur Odin par ansible/27_keda.yml --tags demo-signatures) :
    KC_ADMIN_PASSWORD=... KC_ADMIN_TOTP_SECRET=... KC_FORMATEUR_PASSWORD=... \\
    KC_ELEVES_PASSWORD=... python3 simuler-signatures.py --eleves 5

Les mots de passe sont lus dans l'environnement, jamais en argument. Le certificat
d'Émarge et de Keycloak est vérifié avec le magasin du système (racine Asgard).
Sortie : un objet JSON (séance, signatures acceptées, refus). Code retour 0 si tous les
élèves ont signé, 1 sinon.
"""

import argparse
import base64
import concurrent.futures
import datetime
import hashlib
import hmac
import html
import http.cookiejar
import json
import os
import re
import secrets
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from zoneinfo import ZoneInfo

GROUPE = "Démo soutenance"
SALLE = "DEMO"
DUREE_MINUTES = 5


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def totp(secret_b32: str) -> str:
    """Code TOTP RFC 6238 (SHA-1, 6 chiffres, 30 s), comme verifier-oidc.py."""
    clean = secret_b32.replace(" ", "").upper()
    key = base64.b32decode(clean + "=" * (-len(clean) % 8))
    digest = hmac.new(key, struct.pack(">Q", int(time.time() // 30)), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def form_action(page: str, form_id: str) -> str | None:
    tag = re.search(rf'<form\b[^>]*\bid="{form_id}"[^>]*>', page)
    action = re.search(r'\baction="([^"]+)"', tag.group(0)) if tag else None
    return html.unescape(action.group(1)) if action else None


def jeton(issuer: str, redirect_uri: str, username: str, password: str, totp_secret: str = "") -> str:
    """Jeton d'accès du client emarge, par le même chemin qu'un navigateur."""
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), NoRedirect)
    verifier = b64url(secrets.token_bytes(32))
    state = b64url(secrets.token_bytes(16))
    page = opener.open(f"{issuer}/protocol/openid-connect/auth?" + urllib.parse.urlencode({
        "client_id": "emarge", "redirect_uri": redirect_uri, "response_type": "code",
        "scope": "openid", "state": state,
        "code_challenge": b64url(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
    }), timeout=15).read().decode()
    action = form_action(page, "kc-form-login")
    if not action:
        raise RuntimeError(f"{username} : formulaire de connexion introuvable")
    location = ""
    try:
        page = opener.open(action, data=urllib.parse.urlencode(
            {"username": username, "password": password, "credentialId": ""}).encode(), timeout=15).read().decode()
        otp_action = form_action(page, "kc-otp-login-form")
        if not otp_action or not totp_secret:
            raise RuntimeError(f"{username} : connexion refusée ou code TOTP demandé sans secret")
        opener.open(otp_action, data=urllib.parse.urlencode(
            {"otp": totp(totp_secret), "login": "Connexion"}).encode(), timeout=15)
        raise RuntimeError(f"{username} : code TOTP refusé")
    except urllib.error.HTTPError as err:
        if err.code not in (301, 302, 303):
            raise RuntimeError(f"{username} : HTTP {err.code} à la connexion") from None
        location = err.headers.get("Location", "")
    query = urllib.parse.parse_qs(urllib.parse.urlparse(location).query)
    if query.get("state", [""])[0] != state or "code" not in query:
        raise RuntimeError(f"{username} : redirection sans code")
    tokens = json.loads(urllib.request.urlopen(f"{issuer}/protocol/openid-connect/token", data=urllib.parse.urlencode({
        "grant_type": "authorization_code", "client_id": "emarge", "code": query["code"][0],
        "redirect_uri": redirect_uri, "code_verifier": verifier,
    }).encode(), timeout=15).read())
    return tokens["access_token"]


class Api:
    delai = 20  # secondes avant d'abandonner un appel

    def __init__(self, base: str, token: str):
        self.base = base.rstrip("/") + "/api"
        self.token = token

    def appel(self, methode: str, chemin: str, corps: dict | None = None):
        req = urllib.request.Request(
            self.base + chemin, method=methode,
            data=json.dumps(corps).encode() if corps is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.delai) as rep:
                contenu = rep.read()
                return rep.status, json.loads(contenu) if contenu else None
        except urllib.error.HTTPError as err:
            contenu = err.read()
            try:
                return err.code, json.loads(contenu)
            except ValueError:
                return err.code, {"erreur": contenu[:200].decode(errors="replace")}


def signature_png() -> str:
    """Petit trait noir sur fond blanc (PNG 120 x 40, niveaux de gris), en data URL."""
    largeur, hauteur = 120, 40
    lignes = b""
    for y in range(hauteur):
        ligne = bytearray([255] * largeur)
        for x in range(10, 110):
            if abs(y - (20 + int(10 * ((x % 40) - 20) / 20))) <= 1:
                ligne[x] = 0
        lignes += b"\x00" + bytes(ligne)

    def bloc(type_: bytes, donnees: bytes) -> bytes:
        return struct.pack(">I", len(donnees)) + type_ + donnees + struct.pack(">I", zlib.crc32(type_ + donnees))

    png = (b"\x89PNG\r\n\x1a\n" + bloc(b"IHDR", struct.pack(">IIBBBBB", largeur, hauteur, 8, 0, 0, 0, 0))
           + bloc(b"IDAT", zlib.compress(lignes)) + bloc(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode()


def exiger(statut: int, corps, attendu: tuple, etape: str):
    if statut not in attendu:
        raise RuntimeError(f"{etape} : HTTP {statut} {json.dumps(corps, ensure_ascii=False)[:300]}")
    return corps


def preparer_seance(admin: Api, formateur: Api, eleves: list[str], fuseau: str, duree: int = DUREE_MINUTES):
    """Groupe, inscriptions et séance qui commence maintenant. Renvoie (séance, début, fin)."""
    # /me rattache demo-formateur à son compte Émarge.
    exiger(*formateur.appel("GET", "/me"), (200,), "profil du formateur")
    formations = exiger(*admin.appel("GET", "/formations"), (200,), "formations")
    formation = next((f for f in formations if f["modules"]), None)
    if not formation:
        raise RuntimeError("aucune formation avec un module : charger le jeu de démonstration (20_emarge_demo.yml)")
    groupes = exiger(*admin.appel("GET", f"/groupes?formationId={formation['id']}"), (200,), "groupes")
    groupe = next((g for g in groupes if g.get("libelle") == GROUPE), None)
    maintenant = datetime.datetime.now(ZoneInfo(fuseau))
    if not groupe:
        groupe = exiger(*admin.appel("POST", "/groupes", {
            "formationId": formation["id"], "libelle": GROUPE, "annee": maintenant.year}), (201,), "création du groupe")
    for eleve in eleves:
        exiger(*admin.appel("POST", f"/groupes/{groupe['id']}/inscriptions", {
            "identifiant": eleve, "prenom": "Élève", "nom": eleve[-2:],
            "dateEntree": maintenant.date().isoformat()}), (201,), f"inscription de {eleve}")
    formateurs = exiger(*admin.appel("GET", "/utilisateurs?profil=formateur"), (200,), "formateurs")
    formateur_id = next(u["id"] for u in formateurs if u["identifiant"] == "demo-formateur")
    fin = maintenant + datetime.timedelta(minutes=duree)
    statut, seance = admin.appel("POST", "/seances", {
        "moduleId": formation["modules"][0]["id"], "groupeId": groupe["id"], "formateurId": formateur_id,
        "salle": SALLE, "date": maintenant.date().isoformat(),
        "debut": maintenant.strftime("%H:%M"), "fin": fin.strftime("%H:%M")})
    if statut == 409:
        raise RuntimeError(f"séance précédente encore en cours : relancer après sa fin "
                           f"({json.dumps(seance, ensure_ascii=False)})")
    exiger(statut, seance, (201,), "planification de la séance")
    return seance, maintenant, fin


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--eleves", type=int, default=5, help="nombre d'élèves qui signent (1 à 10)")
    parser.add_argument("--emarge", default="https://emarge.asgard.internal")
    parser.add_argument("--issuer", default="https://auth.asgard.internal/realms/asgard")
    parser.add_argument("--fuseau", default="Europe/Paris", help="fuseau des heures de séance d'Émarge")
    args = parser.parse_args()
    if not 1 <= args.eleves <= 10:
        parser.error("--eleves : de 1 à 10 (comptes eleve01 à eleve10)")
    env = {k: os.environ.get(k, "") for k in
           ("KC_ADMIN_PASSWORD", "KC_ADMIN_TOTP_SECRET", "KC_FORMATEUR_PASSWORD", "KC_ELEVES_PASSWORD")}
    manquants = [k for k, v in env.items() if not v]
    if manquants:
        print(f"Variables absentes : {', '.join(manquants)}", file=sys.stderr)
        return 1
    redirect_uri = args.emarge.rstrip("/") + "/"
    eleves = [f"eleve{i:02d}" for i in range(1, args.eleves + 1)]

    # 1. Connexions Keycloak (les élèves en parallèle).
    admin = Api(args.emarge, jeton(args.issuer, redirect_uri, "demo-admin",
                                   env["KC_ADMIN_PASSWORD"], env["KC_ADMIN_TOTP_SECRET"]))
    formateur = Api(args.emarge, jeton(args.issuer, redirect_uri, "demo-formateur", env["KC_FORMATEUR_PASSWORD"]))
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(eleves)) as pool:
        jetons = dict(zip(eleves, pool.map(
            lambda u: jeton(args.issuer, redirect_uri, u, env["KC_ELEVES_PASSWORD"]), eleves)))

    # 2. Préparation par le gestionnaire.
    seance, maintenant, fin = preparer_seance(admin, formateur, eleves, args.fuseau)

    # 3. Le formateur ouvre l'émargement et affiche le QR code (valable 30 s).
    exiger(*formateur.appel("POST", f"/seances/{seance['id']}/ouverture"), (200,), "ouverture")
    qr = exiger(*formateur.appel("GET", f"/seances/{seance['id']}/qr"), (200,), "QR code")["token"]

    # 4. Tous les élèves scannent puis signent en même temps.
    dessin = signature_png()

    def signer(eleve: str):
        api = Api(args.emarge, jetons[eleve])
        statut, scan = api.appel("POST", "/scans", {"token": qr})
        if statut != 200:
            return eleve, f"scan HTTP {statut} {scan.get('code', '') if isinstance(scan, dict) else ''}"
        statut, rep = api.appel("POST", "/emargements", {"ticket": scan["ticket"], "signature": dessin})
        return eleve, rep["statut"] if statut == 201 else f"signature HTTP {statut}"

    debut = datetime.datetime.now(datetime.timezone.utc)
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(eleves)) as pool:
        resultats = dict(pool.map(signer, eleves))
    acceptees = {e: s for e, s in resultats.items() if s in ("present", "en_retard")}
    print(json.dumps({
        "seance": seance["id"], "groupe": GROUPE,
        "creneau": f"{maintenant:%H:%M}-{fin:%H:%M} ({args.fuseau})",
        "heure_utc": debut.strftime("%H:%M:%S"),
        "duree_s": round((datetime.datetime.now(datetime.timezone.utc) - debut).total_seconds(), 1),
        "signatures": len(acceptees), "eleves": len(eleves),
        "refus": {e: s for e, s in resultats.items() if e not in acceptees},
    }, ensure_ascii=False))
    return 0 if len(acceptees) == len(eleves) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as err:
        print(str(err), file=sys.stderr)
        sys.exit(1)
