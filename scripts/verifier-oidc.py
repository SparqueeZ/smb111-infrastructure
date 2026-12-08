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
(il apparaîtrait dans la liste des processus). Le certificat de Keycloak est
vérifié avec le magasin du système : la racine Asgard doit y être installée.
Code retour : 0 si la connexion aboutit, 1 sinon.
"""

import argparse
import base64
import hashlib
import html
import http.cookiejar
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request

class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Arrête les redirections : la dernière porte le code d'autorisation."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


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
    match = re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page)
    if not match:
        print("Formulaire de connexion introuvable", file=sys.stderr)
        return 1
    action = html.unescape(match.group(1))

    # 2. Envoi des identifiants : Keycloak répond par une redirection vers l'adresse de retour.
    form = urllib.parse.urlencode({"username": args.username, "password": password, "credentialId": ""})
    try:
        opener.open(action, data=form.encode(), timeout=15)
        print("Connexion refusée (pas de redirection : identifiants ou action requise)", file=sys.stderr)
        return 1
    except urllib.error.HTTPError as err:
        if err.code not in (301, 302, 303):
            print(f"Réponse inattendue : HTTP {err.code}", file=sys.stderr)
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
