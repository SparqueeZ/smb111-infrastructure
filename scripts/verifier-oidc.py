#!/usr/bin/env python3
"""Connexion OIDC sans navigateur sur le realm asgard (lot 6).

Rejoue le parcours d'un utilisateur : page de connexion Keycloak, formulaire,
code d'autorisation avec PKCE, puis échange du code contre les jetons.
Affiche les revendications utiles de l'id_token (JSON sur la sortie standard).

Le client public « kubernetes » n'autorise pas le flux par mot de passe direct
(direct access grants désactivé) : ce script passe donc par le même chemin qu'un
navigateur, sans rien ouvrir de plus côté Keycloak.

Usage :
    KC_PASSWORD='...' python3 verifier-oidc.py <utilisateur> \
        [--issuer https://auth.asgard.internal/realms/asgard] [--client kubernetes] \
        [--redirect-uri http://localhost:8000] [--id-token | --access-token]

Avec --id-token, imprime le jeton brut : kubectl --token="$(...)" l'utilise directement
(contrôle de l'authentification OIDC de l'apiserver sans navigateur).

Avec --access-token, affiche les revendications du jeton d'accès au lieu de l'id_token :
c'est lui qu'une application (API Émarge) reçoit et vérifie (audience, groupes).
Pour le client emarge : --client emarge --redirect-uri https://emarge.asgard.internal/

Le mot de passe est lu dans la variable KC_PASSWORD, jamais en argument
(il apparaîtrait dans la liste des processus).

MFA (rôle mfa-obligatoire) : si Keycloak demande un code TOTP après le mot de passe,
le script le calcule à partir de KC_TOTP_SECRET (secret base32 saisi à l'enrôlement).
Sans ce secret, il s'arrête à la demande et le signale (code retour 2) : c'est la
preuve qu'un mot de passe seul ne suffit pas. Le certificat de Keycloak est
vérifié avec le magasin du système : la racine Asgard doit y être installée.
Code retour : 0 si la connexion aboutit, 2 si elle s'arrête à la demande de code TOTP
(enrôlement ou code) faute de KC_TOTP_SECRET, 1 sinon.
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
import secrets
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Arrête les redirections : la dernière porte le code d'autorisation."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def totp(secret_b32: str, at: float | None = None) -> str:
    """Code TOTP RFC 6238 (politique Keycloak par défaut : SHA-1, 6 chiffres, 30 s)."""
    key = base64.b32decode(secret_b32.replace(" ", "").upper() + "=" * (-len(secret_b32.replace(" ", "")) % 8))
    counter = int((time.time() if at is None else at) // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def form_action(page: str, form_id: str) -> str | None:
    """Action du formulaire d'identifiant form_id, quel que soit l'ordre des attributs."""
    tag = re.search(rf'<form\b[^>]*\bid="{form_id}"[^>]*>', page)
    action = re.search(r'\baction="([^"]+)"', tag.group(0)) if tag else None
    return html.unescape(action.group(1)) if action else None


def decode_jwt(token: str) -> dict:
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("username")
    parser.add_argument("--issuer", default="https://auth.asgard.internal/realms/asgard")
    parser.add_argument("--client", default="kubernetes")
    parser.add_argument("--redirect-uri", default="http://localhost:8000",
                        help="adresse de retour déclarée sur le client (localhost:8000 pour kubernetes)")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--id-token", action="store_true",
                        help="imprime l'id_token brut (pour kubectl --token) au lieu des revendications")
    output.add_argument("--access-token", action="store_true",
                        help="affiche les revendications du jeton d'accès au lieu de l'id_token")
    args = parser.parse_args()
    redirect_uri = args.redirect_uri

    password = os.environ.get("KC_PASSWORD")
    if not password:
        print("KC_PASSWORD absent", file=sys.stderr)
        return 1

    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)

    verifier = b64url(secrets.token_bytes(32))
    challenge = b64url(hashlib.sha256(verifier.encode()).digest())
    state = b64url(secrets.token_bytes(16))
    auth_url = f"{args.issuer}/protocol/openid-connect/auth?" + urllib.parse.urlencode({
        "client_id": args.client,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })

    # 1. Page de connexion : récupérer l'action du formulaire.
    page = opener.open(auth_url, timeout=15).read().decode()
    action = form_action(page, "kc-form-login")
    if not action:
        print("Formulaire de connexion introuvable", file=sys.stderr)
        return 1

    # 2. Envoi des identifiants : Keycloak répond par une redirection vers l'adresse de retour.
    # Avec la MFA, Keycloak répond d'abord par la page du code TOTP (ou de son enrôlement).
    form = urllib.parse.urlencode({"username": args.username, "password": password, "credentialId": ""})
    try:
        page = opener.open(action, data=form.encode(), timeout=15).read().decode()
    except urllib.error.HTTPError as err:
        if err.code not in (301, 302, 303):
            print(f"Réponse inattendue : HTTP {err.code}", file=sys.stderr)
            return 1
        location = err.headers.get("Location", "")
        page = None
        # Compte sans TOTP : Keycloak redirige vers l'action requise (enrôlement).
        if "/login-actions/required-action" in location:
            page = opener.open(location, timeout=15).read().decode()
    else:
        location = ""
    if page is not None:
        otp_action = form_action(page, "kc-otp-login-form")
        if form_action(page, "kc-totp-settings-form"):
            print(json.dumps({"preferred_username": args.username, "mfa": "enrolement TOTP demandé"}, ensure_ascii=False))
            return 2
        if not otp_action:
            print("Connexion refusée (pas de redirection : identifiants ou action requise)", file=sys.stderr)
            return 1
        secret = os.environ.get("KC_TOTP_SECRET")
        if not secret:
            print(json.dumps({"preferred_username": args.username, "mfa": "code TOTP demandé"}, ensure_ascii=False))
            return 2
        try:
            opener.open(otp_action, data=urllib.parse.urlencode({"otp": totp(secret), "login": "Connexion"}).encode(), timeout=15)
            print("Code TOTP refusé", file=sys.stderr)
            return 1
        except urllib.error.HTTPError as err:
            if err.code not in (301, 302, 303):
                print(f"Réponse inattendue au code TOTP : HTTP {err.code}", file=sys.stderr)
                return 1
            location = err.headers.get("Location", "")
    query = urllib.parse.parse_qs(urllib.parse.urlparse(location).query)
    if query.get("state", [""])[0] != state or "code" not in query:
        print(f"Redirection sans code : {location.split('?')[0]}", file=sys.stderr)
        return 1

    # 3. Échange du code contre les jetons (PKCE, client public).
    token_req = urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "client_id": args.client,
        "code": query["code"][0],
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
    }).encode()
    tokens = json.loads(urllib.request.urlopen(
        f"{args.issuer}/protocol/openid-connect/token", data=token_req, timeout=15).read())
    if args.id_token:
        print(tokens["id_token"])
        return 0
    if args.access_token:
        claims = decode_jwt(tokens["access_token"])
        keys = ("iss", "aud", "azp", "preferred_username", "groups")
    else:
        claims = decode_jwt(tokens["id_token"])
        keys = ("iss", "aud", "preferred_username", "groups")
    print(json.dumps({key: claims.get(key) for key in keys}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
