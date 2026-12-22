#!/usr/bin/env python3
"""Une session Keycloak ouverte survit-elle à la perte des pods ? (D-19)

Lancé depuis le poste de contrôle par ansible/14_keycloak.yml --tags demo-session.
  1. demo-formateur se connecte (client emarge) : cookies de session et refresh token.
  2. Un élève affiche le formulaire de connexion, sans l'envoyer.
  3. Chaque pod Keycloak est supprimé brutalement, l'un après l'autre. Pendant ce temps,
     chaque seconde : renouvellement du jeton, puis reconnexion par les cookies (SSO).
  4. L'élève envoie son mot de passe après la première suppression.
À la fin, aucun des pods du départ n'existe : la session vient forcément du cache partagé
ou de la base.

Avec --sans-suppression, aucun pod n'est touché : la session est seulement contrôlée 20 fois,
les requêtes étant réparties par Traefik entre les deux pods.

Mots de passe lus dans l'environnement (KC_FORMATEUR_PASSWORD, KC_ELEVES_PASSWORD) ; aucun
jeton n'est affiché. Code retour 0 si la session a survécu et si l'élève a pu se connecter.
"""

import datetime
import hashlib
import http.cookiejar
import importlib.util
import json
import os
import pathlib
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ISSUER = "https://auth.asgard.internal/realms/asgard"
RETOUR = "https://emarge.asgard.internal/"
DELAI = 5  # secondes avant d'abandonner une requête

_spec = importlib.util.spec_from_file_location(
    "simuler", pathlib.Path(__file__).with_name("simuler-signatures.py"))
simuler = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(simuler)


def heure() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S")


def kubectl(*args: str) -> str:
    return subprocess.run(["kubectl", "-n", "identity", *args], check=True, capture_output=True, text=True).stdout


def pods() -> list[str]:
    return kubectl("get", "pods", "-l", "app.kubernetes.io/name=keycloak",
                   "-o", "jsonpath={.items[*].metadata.name}").split()


def jetons(**champs) -> dict:
    corps = urllib.parse.urlencode({"client_id": "emarge", **champs}).encode()
    return json.loads(urllib.request.urlopen(
        f"{ISSUER}/protocol/openid-connect/token", data=corps, timeout=DELAI).read())


class Navigateur:
    """Un navigateur : ses cookies, et le client emarge (code d'autorisation avec PKCE)."""

    def __init__(self):
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), simuler.NoRedirect)
        self.verifier = ""

    def _envoyer(self, url, donnees):
        try:
            return self.opener.open(url, data=donnees, timeout=DELAI).read().decode(), None
        except urllib.error.HTTPError as err:
            if err.code not in (302, 303):
                raise
            lieu = urllib.parse.parse_qs(urllib.parse.urlparse(err.headers.get("Location", "")).query)
            return None, lieu.get("code", [None])[0]

    def ouvrir(self):
        """Renvoie (page, code) : une page de connexion, ou un code si la session est reconnue."""
        self.verifier = simuler.b64url(secrets.token_bytes(32))
        return self._envoyer(f"{ISSUER}/protocol/openid-connect/auth?" + urllib.parse.urlencode({
            "client_id": "emarge", "redirect_uri": RETOUR, "response_type": "code", "scope": "openid",
            "state": "x", "code_challenge_method": "S256",
            "code_challenge": simuler.b64url(hashlib.sha256(self.verifier.encode()).digest())}), None)

    def connecter(self, page: str, utilisateur: str, mot_de_passe: str) -> dict:
        _, code = self._envoyer(simuler.form_action(page, "kc-form-login"), urllib.parse.urlencode(
            {"username": utilisateur, "password": mot_de_passe, "credentialId": ""}).encode())
        if not code:
            raise RuntimeError(f"{utilisateur} : connexion refusée")
        return jetons(grant_type="authorization_code", code=code, redirect_uri=RETOUR, code_verifier=self.verifier)


def main() -> int:
    formateur, eleve = Navigateur(), Navigateur()
    jeton = formateur.connecter(formateur.ouvrir()[0], "demo-formateur", os.environ["KC_FORMATEUR_PASSWORD"])
    page_eleve = eleve.ouvrir()[0]
    depart = pods()
    print(f"{heure()} demo-formateur connecté ; formulaire de l'élève affiché ; pods : {' '.join(depart)}")
    bilan = {"essais": 0, "echecs": 0}
    refus = False  # la session elle-même refusée (et non une requête perdue)

    def verifier():
        nonlocal jeton, refus
        bilan["essais"] += 1
        try:
            jeton = jetons(grant_type="refresh_token", refresh_token=jeton["refresh_token"])
            if not formateur.ouvrir()[1]:
                refus = True
                print(f"{heure()} KO : session SSO non reconnue, mot de passe redemandé")
        except (OSError, ValueError) as err:  # URLError, HTTPError et délai dépassé
            bilan["echecs"] += 1
            refus = refus or getattr(err, "code", 0) in (400, 401)
            print(f"{heure()} KO : {type(err).__name__} {getattr(err, 'code', '') or getattr(err, 'reason', '')}")

    if "--sans-suppression" in sys.argv[1:]:
        for _ in range(20):
            verifier()
        eleve.connecter(page_eleve, "eleve01", os.environ["KC_ELEVES_PASSWORD"])
        print(f"{heure()} {bilan['essais']} contrôles de session, {bilan['echecs']} échec(s), "
              "élève connecté, aucun pod supprimé")
        return 1 if refus or bilan["echecs"] else 0

    for rang, pod in enumerate(depart):
        kubectl("delete", "pod", pod, "--force", "--grace-period=0")
        print(f"{heure()} {pod} supprimé brutalement")
        if rang == 0:
            eleve.connecter(page_eleve, "eleve01", os.environ["KC_ELEVES_PASSWORD"])
            print(f"{heure()} l'élève envoie le formulaire affiché avant la suppression : connecté")
        fin = time.time() + 180
        while True:
            verifier()
            pret = kubectl("get", "deployment", "keycloak", "-o", "jsonpath={.status.readyReplicas}")
            if pret == "2" and pod not in pods():
                break
            if time.time() > fin:
                raise RuntimeError("deux pods prêts attendus en moins de 3 minutes")
            time.sleep(1)
        print(f"{heure()} deux pods prêts")
        time.sleep(5)  # le nouveau pod reçoit sa part du cache avant la suppression suivante
    verifier()
    restants = sorted(set(depart) & set(pods()))
    print(f"{heure()} {bilan['essais']} contrôles de session, {bilan['echecs']} requête(s) perdue(s), "
          f"pods du départ encore là : {', '.join(restants) or 'aucun'}")
    print("Session conservée : " + ("NON" if refus else "OUI"))
    return 1 if refus or restants else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError, subprocess.CalledProcessError) as err:
        print(f"ÉCHEC : {err}", file=sys.stderr)
        sys.exit(1)
