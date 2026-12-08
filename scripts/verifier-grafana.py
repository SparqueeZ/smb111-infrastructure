#!/usr/bin/env python3
"""Connexion à Grafana par Keycloak, sans navigateur, et contrôle des droits (lot 8).

Rejoue le parcours d'un utilisateur : bouton « Keycloak » de Grafana, formulaire de
Keycloak (et code TOTP si le compte y est soumis), retour vers Grafana qui ouvre sa session.
Puis, avec cette session :
  - lit le rôle donné par Grafana dans l'organisation (GET /api/user/orgs) ;
  - tente d'enregistrer un tableau de bord (POST /api/dashboards/db).
    Viewer : refus attendu (403). Admin ou Editor : accepté, puis le tableau est supprimé.

Usage :
    KC_PASSWORD='...' [KC_TOTP_SECRET='...'] python3 verifier-grafana.py <utilisateur> \\
        [--grafana https://grafana.asgard.internal]

Le mot de passe et le secret TOTP sont lus dans l'environnement, jamais en argument.
Le certificat est vérifié avec le magasin du système : la racine Asgard doit y être.
Sortie : une ligne JSON (utilisateur, rôle, résultat de l'enregistrement). Aucun jeton
ni cookie n'est affiché.
Code retour : 0 si la connexion aboutit et que le droit d'écriture correspond au rôle,
2 si Keycloak s'arrête à la demande de code TOTP faute de KC_TOTP_SECRET, 1 sinon.
"""

import argparse
import base64
import hashlib
import hmac
import html
import http.cookiejar
import json
import os
import re
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


# Les trois définitions suivantes reprennent verifier-oidc.py : ansible.builtin.script ne copie
# que le script lancé, qui doit donc se suffire à lui-même.
class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Arrête les redirections : chaque étape du parcours est lue explicitement."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def totp(secret_b32: str) -> str:
    """Code TOTP RFC 6238 (politique Keycloak par défaut : SHA-1, 6 chiffres, 30 s)."""
    secret = secret_b32.replace(" ", "").upper()
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", int(time.time() // 30)), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def form_action(page: str, form_id: str) -> str | None:
    """Action du formulaire d'identifiant form_id, quel que soit l'ordre des attributs."""
    tag = re.search(rf'<form\b[^>]*\bid="{form_id}"[^>]*>', page)
    action = re.search(r'\baction="([^"]+)"', tag.group(0)) if tag else None
    return html.unescape(action.group(1)) if action else None


TITRE_TEST = "controle-droits-verifier-grafana"


def ouvrir(opener, url, data=None, headers=None):
    """Requête sans suivre les redirections : renvoie (code, Location, corps)."""
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with opener.open(req, timeout=15) as resp:
            return resp.status, "", resp.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.headers.get("Location", ""), err.read().decode(errors="replace")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("username")
    parser.add_argument("--grafana", default="https://grafana.asgard.internal")
    args = parser.parse_args()
    grafana = args.grafana.rstrip("/")

    password = os.environ.get("KC_PASSWORD")
    if not password:
        print("KC_PASSWORD absent", file=sys.stderr)
        return 1

    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)

    # 1. Grafana redirige vers Keycloak (state et PKCE gardés dans ses cookies).
    code, location, _ = ouvrir(opener, f"{grafana}/login/generic_oauth")
    if code not in (301, 302, 303) or "/protocol/openid-connect/auth" not in location:
        print(f"Grafana ne redirige pas vers Keycloak : HTTP {code} {location.split('?')[0]}", file=sys.stderr)
        return 1

    # 2. Formulaire de Keycloak.
    code, _, page = ouvrir(opener, location)
    action = form_action(page, "kc-form-login")
    if not action:
        print("Formulaire de connexion Keycloak introuvable", file=sys.stderr)
        return 1
    form = urllib.parse.urlencode({"username": args.username, "password": password, "credentialId": ""})
    code, location, page = ouvrir(opener, action, data=form.encode())

    # 3. MFA éventuelle : enrôlement demandé, ou code TOTP.
    if "/login-actions/required-action" in location:
        code, location, page = ouvrir(opener, location)
    if code == 200:
        if form_action(page, "kc-totp-settings-form"):
            print(json.dumps({"utilisateur": args.username, "mfa": "enrolement TOTP demandé"}, ensure_ascii=False))
            return 2
        otp_action = form_action(page, "kc-otp-login-form")
        if not otp_action:
            print("Connexion refusée par Keycloak (identifiants ou action requise)", file=sys.stderr)
            return 1
        secret = os.environ.get("KC_TOTP_SECRET")
        if not secret:
            print(json.dumps({"utilisateur": args.username, "mfa": "code TOTP demandé"}, ensure_ascii=False))
            return 2
        code, location, _ = ouvrir(opener, otp_action,
                                   data=urllib.parse.urlencode({"otp": totp(secret), "login": "Connexion"}).encode())

    # 4. Retour vers Grafana avec le code : Grafana l'échange et ouvre sa session.
    if not location.startswith(f"{grafana}/login/generic_oauth"):
        print(f"Keycloak ne renvoie pas vers Grafana : HTTP {code} {location.split('?')[0]}", file=sys.stderr)
        return 1
    code, location, corps = ouvrir(opener, location)
    if code not in (301, 302, 303) or "/login" in urllib.parse.urlparse(location).path:
        print(f"Grafana refuse la connexion : HTTP {code} {location} {corps[:200]}", file=sys.stderr)
        return 1

    # 5. Rôle dans l'organisation.
    code, _, corps = ouvrir(opener, f"{grafana}/api/user/orgs")
    if code != 200:
        print(f"/api/user/orgs : HTTP {code}", file=sys.stderr)
        return 1
    roles = {org["name"]: org["role"] for org in json.loads(corps)}
    role = next(iter(roles.values()), None)

    # 6. Tentative d'enregistrement d'un tableau de bord. Origin : contrôle CSRF de Grafana.
    entetes = {"Content-Type": "application/json", "Origin": grafana}
    tableau = json.dumps({"dashboard": {"title": TITRE_TEST, "panels": []}, "overwrite": True}).encode()
    code_ecriture, _, corps = ouvrir(opener, f"{grafana}/api/dashboards/db", data=tableau, headers=entetes)
    if code_ecriture == 200:
        uid = json.loads(corps).get("uid")
        req = urllib.request.Request(f"{grafana}/api/dashboards/uid/{uid}", method="DELETE", headers=entetes)
        opener.open(req, timeout=15).close()

    attendu = 403 if role == "Viewer" else 200
    print(json.dumps({
        "utilisateur": args.username,
        "organisations": roles,
        "enregistrement_tableau": code_ecriture,
        "attendu": attendu,
    }, ensure_ascii=False))
    return 0 if code_ecriture == attendu else 1


if __name__ == "__main__":
    sys.exit(main())
