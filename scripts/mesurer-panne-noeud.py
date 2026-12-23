#!/usr/bin/env python3
"""Mesure la perte d'un worker pendant une séance d'émargement (D-19). Ne coupe rien lui-même.

À lancer depuis le poste de contrôle, VPN actif, puis arrêter la VM dans CloudStack
(« Stop », case « Force stop ») quand le script le demande, et la rallumer quand il le demande.

    export KUBECONFIG=~/.kube/asgard-admin.kubeconfig
    scripts/mesurer-panne-noeud.py thor-wk-01               # le vrai test, 15 à 20 min
    scripts/mesurer-panne-noeud.py thor-wk-01 --a-blanc     # répétition d'une minute, sans panne

Pendant le test, par les adresses publiques comme un utilisateur :
  - chaque seconde : page d'Émarge, API d'Émarge avec lecture en base, nouvelle connexion
    Keycloak ; Grafana toutes les 2 s ;
  - une séance de 15 min est ouverte (attendre sa fin avant de relancer). eleve01 signe avant la panne, eleve02 à eleve10 signent
    pendant, un toutes les 10 s ; chacun réessaie jusqu'à ce que sa signature soit acceptée ;
  - état du cluster (nœud, bases, pods) et alerte, relevés sur ce qui reste en vie.
Le début de la panne est le premier ping sans réponse du nœud, envoyé depuis Odin.
À la fin, les signatures acceptées sont comptées dans la base : aucune ne doit manquer.

Mots de passe lus dans le vault (ansible-vault) et gardés en mémoire : ni eux ni les jetons ne
sont affichés ou écrits. Journal et mesures : ~/rapports-asgard/. Ctrl+C : arrêt et bilan.
"""

import argparse
import datetime
import importlib.util
import json
import pathlib
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import yaml

ICI = pathlib.Path(__file__).resolve().parent
ANSIBLE = ICI.parent / "ansible"
EMARGE = "https://emarge.asgard.internal"
GRAFANA = "https://grafana.asgard.internal"
ALERTE = "AsgardNoeudIndisponible"
DUREE_SEANCE = 15  # minutes ; un élève ne peut plus signer après la fin
DUREE_A_BLANC = 2
ELEVES = [f"eleve{i:02d}" for i in range(1, 11)]


def charger(nom: str, fichier: str):
    spec = importlib.util.spec_from_file_location(nom, ICI / fichier)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


simuler = charger("simuler", "simuler-signatures.py")
session = charger("session", "tester-session-keycloak.py")

fini = threading.Event()
verrou = threading.Lock()
chronologie: list[tuple[float, str]] = []
journal = None


ORIGINE = time.time() - time.monotonic()


def horloge() -> float:
    """Heure qui avance régulièrement : celle de WSL est recalée par à-coups de quelques secondes."""
    return ORIGINE + time.monotonic()


def hms(instant: float) -> str:
    return datetime.datetime.fromtimestamp(instant, datetime.timezone.utc).strftime("%H:%M:%S")


def noter(texte: str, instant: float | None = None):
    instant = instant or horloge()
    with verrou:
        chronologie.append((instant, texte))
        print(f"{hms(instant)}  {texte}", flush=True)
        journal.write(f"{hms(instant)}  {texte}\n")
        journal.flush()


def commande(*args: str, delai: int = 10) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=delai,
                          stdin=subprocess.DEVNULL).stdout


def kubectl_json(*args: str) -> dict:
    return json.loads(commande("kubectl", *args, "-o", "json"))


class Compte(simuler.Api):
    """Compte connecté à Émarge, dont le jeton (5 min) est renouvelé par renouveler()."""

    delai = 5

    def __init__(self, nom: str, mot_de_passe: str):
        self.nom = nom
        self.navigateur = session.Navigateur()
        self.jetons = self.navigateur.connecter(self.navigateur.ouvrir()[0], nom, mot_de_passe)
        self.renouvele = horloge()
        super().__init__(EMARGE, self.jetons["access_token"])

    def renouveler(self):
        self.jetons = session.jetons(grant_type="refresh_token", refresh_token=self.jetons["refresh_token"])
        self.token = self.jetons["access_token"]
        self.renouvele = horloge()


class Sonde(threading.Thread):
    """Répète un contrôle et garde (début, réussi, détail) de chaque essai."""

    def __init__(self, nom: str, controle, intervalle: float = 1.0):
        super().__init__(daemon=True)
        self.nom, self.controle, self.intervalle = nom, controle, intervalle
        self.essais: list[tuple[float, bool, str]] = []

    def run(self):
        while not fini.is_set():
            debut = horloge()
            try:
                self.controle()
                essai = (debut, True, "")
            except urllib.error.HTTPError as err:
                essai = (debut, False, f"HTTP {err.code}")
            except Exception as err:  # réseau, délai dépassé, réponse inattendue : un échec
                essai = (debut, False, str(getattr(err, "reason", "") or err or type(err).__name__)[:80])
            if self.essais and self.essais[-1][1] != essai[1]:
                noter(f"{self.nom} : " + ("rétabli" if essai[1] else f"échec ({essai[2]})"), debut)
            self.essais.append(essai)
            fini.wait(max(0.0, self.intervalle - (horloge() - debut)))

    def stable(self, secondes: int) -> bool:
        recents = [ok for debut, ok, _ in list(self.essais) if debut > horloge() - secondes]
        return bool(recents) and all(recents)

    def bilan(self, t0: float) -> str:
        apres = [e for e in list(self.essais) if e[0] >= t0 - 1]
        plages, debut = [], None
        for instant, ok, _ in apres:
            if not ok and debut is None:
                debut = instant
            elif ok and debut is not None:
                plages.append((debut, instant))
                debut = None
        if debut is not None:
            plages.append((debut, apres[-1][0]))
        echecs = sum(not ok for _, ok, _ in apres)
        if not plages:
            return f"{self.nom:<32} {len(apres):>5} essais, aucun échec"
        return (f"{self.nom:<32} {len(apres):>5} essais, {echecs:>3} échecs, entre {hms(plages[0][0])} et "
                f"{hms(plages[-1][1])} ({plages[-1][1] - plages[0][0]:.0f} s) ; plus longue coupure "
                f"continue {max(b - a for a, b in plages):.0f} s")


class Cluster(threading.Thread):
    """Relève l'état du cluster toutes les 2 s et note chaque changement."""

    def __init__(self, noeud: str):
        super().__init__(daemon=True)
        self.noeud = noeud
        self.etat: dict[str, str] = {}

    @staticmethod
    def _prets(espace: str, objet: str) -> str:
        return str(kubectl_json("-n", espace, "get", objet)["status"].get("readyReplicas", 0))

    def _lire(self) -> dict[str, str]:
        noeud = kubectl_json("get", "node", self.noeud)
        pret = next(c["status"] for c in noeud["status"]["conditions"] if c["type"] == "Ready")
        base = kubectl_json("-n", "data", "get", "cluster.postgresql.cnpg.io", "asgard-pg")["status"]
        return {
            f"{self.noeud} prêt": "oui" if pret == "True" else "non",
            "PostgreSQL, primaire": base.get("currentPrimary", "?"),
            "PostgreSQL, instances prêtes": str(base.get("readyInstances", 0)),
            "Keycloak, pods prêts": self._prets("identity", "deployment/keycloak"),
            "Émarge API, pods prêts": self._prets("emarge", "deployment/emarge-api"),
            "Émarge web, pods prêts": self._prets("emarge", "deployment/emarge-web"),
            "Grafana, pods prêts": self._prets("monitoring", "deployment/kps-grafana"),
            "Prometheus, pods prêts": self._prets("monitoring", "statefulset/prometheus-kps-prometheus"),
            "Alertmanager, pods prêts": self._prets("monitoring", "statefulset/alertmanager-kps-alertmanager"),
        }

    def run(self):
        while not fini.is_set():
            try:
                nouveau = self._lire()
            except (subprocess.SubprocessError, ValueError, KeyError):
                nouveau = self.etat
            for cle, valeur in nouveau.items():
                if self.etat and self.etat.get(cle) != valeur:
                    noter(f"[cluster] {cle} : {self.etat.get(cle)} → {valeur}")
            self.etat = nouveau
            fini.wait(2)

    def complet(self) -> bool:
        doubles = [v for k, v in self.etat.items() if "prêt" in k and "Grafana" not in k and k != f"{self.noeud} prêt"]
        return (self.etat.get(f"{self.noeud} prêt") == "oui" and self.etat.get("Grafana, pods prêts") == "1"
                and all(int(v) >= 2 for v in doubles))


class Alertes(threading.Thread):
    """Alerte et compteur Discord, lus dans l'Alertmanager placé hors du nœud coupé."""

    def __init__(self, noeud: str):
        super().__init__(daemon=True)
        pods = kubectl_json("-n", "monitoring", "get", "pods", "-l", "app.kubernetes.io/name=alertmanager")["items"]
        self.pod = next(p["metadata"]["name"] for p in pods if p["spec"]["nodeName"] != noeud)
        self.active = self.discord = False
        self.envois: float | None = None

    def _wget(self, chemin: str) -> str:
        return commande("kubectl", "-n", "monitoring", "exec", self.pod, "-c", "alertmanager", "--",
                        "wget", "-qO-", "-T", "5", f"http://localhost:9093{chemin}")

    def run(self):
        while not fini.is_set():
            try:
                noms = {a["labels"]["alertname"] for a in json.loads(self._wget("/api/v2/alerts?active=true"))}
                envois = sum(float(ligne.split()[-1]) for ligne in self._wget("/metrics").splitlines()
                             if ligne.startswith('alertmanager_notifications_total{integration="discord"'))
                if (ALERTE in noms) != self.active:
                    self.active = ALERTE in noms
                    noter(f"[alerte] {ALERTE} " + ("active" if self.active else "terminée"))
                if self.envois is not None and envois > self.envois:
                    noter(f"[alerte] Discord : {envois - self.envois:.0f} message(s) envoyé(s) ; actives : "
                          + (", ".join(sorted(noms - {"Watchdog", "InfoInhibitor"})) or "aucune"))
                    self.discord = self.discord or self.active
                self.envois = envois
            except (subprocess.SubprocessError, ValueError, KeyError):
                pass
            fini.wait(3)


class Ping(threading.Thread):
    """Ping du nœud chaque seconde depuis Odin. t0 : premier d'au moins 3 échecs de suite."""

    def __init__(self, odin: str, adresse: str):
        super().__init__(daemon=True)
        self.t0: float | None = None
        self.recus = 0
        self.processus = subprocess.Popen(
            ["ssh", "-o", "StrictHostKeyChecking=no", "-o", "LogLevel=ERROR", "-o", "ServerAliveInterval=5", odin,
             f"while :; do ping -c1 -W1 {adresse} >/dev/null && echo 1 || echo 0; sleep 1; done"],
            stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True)

    def run(self):
        premier, suite = 0.0, 0
        for ligne in self.processus.stdout:
            if ligne.strip() == "1":
                self.recus += 1
                suite = 0
                continue
            premier = premier if suite else horloge()
            suite += 1
            if suite == 3 and self.t0 is None:
                self.t0 = premier


class Signature(threading.Thread):
    """Un élève scanne puis signe, et réessaie jusqu'à être accepté."""

    def __init__(self, eleve: Compte, formateur: Compte, seance: str, depart: float):
        super().__init__(daemon=True)
        self.eleve, self.formateur, self.seance, self.depart = eleve, formateur, seance, depart
        self.essais, self.fin, self.resultat = 0, 0.0, ""

    def _essayer(self) -> str:
        """Renvoie "" si la signature est enregistrée, sinon la raison de l'échec."""
        statut, qr = self.formateur.appel("GET", f"/seances/{self.seance}/qr")
        if statut != 200:
            return f"QR code HTTP {statut}"
        statut, scan = self.eleve.appel("POST", "/scans", {"token": qr["token"]})
        if statut != 200:
            return f"scan HTTP {statut} {scan.get('code', '')}"
        statut, rep = self.eleve.appel("POST", "/emargements",
                                     {"ticket": scan["ticket"], "signature": simuler.signature_png()})
        return "" if statut == 201 else f"signature HTTP {statut} {rep.get('code', '')}"

    def run(self):
        fini.wait(max(0.0, self.depart - horloge()))
        raison = ""
        while not fini.is_set():
            self.essais += 1
            try:
                raison = self._essayer()
            except (OSError, ValueError, TypeError, KeyError) as err:
                raison = str(getattr(err, "reason", "") or type(err).__name__)[:60]
            # « deja_signe » après un essai sans réponse : la signature avait été enregistrée. Le compte
            # final dans la base le confirme.
            if not raison or (self.essais > 1 and raison.endswith("deja_signe")):
                self.fin = horloge()
                self.resultat = "acceptée" if not raison else "déjà enregistrée par un essai sans réponse"
                noter(f"[signature] {self.eleve.nom} : {self.resultat} en {self.fin - self.depart:.1f} s, "
                      f"{self.essais} essai(s)")
                return
            fini.wait(1)
        self.resultat = f"NON SIGNÉE ({raison or 'arrêt'})"


def renouveler_jetons(comptes: list[Compte]):
    while not fini.is_set():
        for compte in comptes:
            if horloge() - compte.renouvele > 120:
                try:
                    compte.renouveler()
                except (OSError, ValueError):
                    pass  # Keycloak indisponible : nouvel essai au tour suivant, le jeton vaut 5 min
        fini.wait(3)


def ouvrir(url: str):
    with urllib.request.urlopen(url, timeout=4) as rep:
        rep.read()


def main() -> int:
    global journal
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("noeud", choices=["thor-wk-01", "tyr-wk-02"])
    parser.add_argument("--a-blanc", action="store_true", help="répétition d'une minute, sans panne")
    args = parser.parse_args()

    dossier = pathlib.Path.home() / "rapports-asgard"
    dossier.mkdir(mode=0o700, exist_ok=True)
    nom = f"{'a-blanc' if args.a_blanc else 'panne'}-{args.noeud}-{datetime.datetime.now():%Y%m%d-%H%M%S}"
    journal = open(dossier / f"{nom}.txt", "w", encoding="utf-8")

    # Préparation : vault, connexions, séance ouverte.
    vault = yaml.safe_load(subprocess.run(
        ["ansible-vault", "view", "group_vars/all/vault.yml"], cwd=ANSIBLE, check=True, capture_output=True,
        text=True, stdin=subprocess.DEVNULL).stdout)
    demo = vault["vault_keycloak_demo_passwords"]
    hotes = json.loads(subprocess.run(["ansible-inventory", "--list"], cwd=ANSIBLE, check=True,
                                      capture_output=True, text=True).stdout)["_meta"]["hostvars"]
    # ansible-inventory rend les variables telles qu'écrites : l'adresse d'Odin est asgard_admin_ip.
    odin = f"{hotes['odin-cp-01']['ansible_user']}@{hotes['odin-cp-01']['asgard_admin_ip']}"
    adresse = next(a["address"] for a in kubectl_json("get", "node", args.noeud)["status"]["addresses"]
                   if a["type"] == "InternalIP")

    cluster = Cluster(args.noeud)
    cluster.etat = cluster._lire()
    if not cluster.complet():
        raise RuntimeError(f"le cluster n'est pas complet, test refusé : {cluster.etat}")
    alertes = Alertes(args.noeud)

    print("Connexion des comptes de démonstration et ouverture de la séance...", flush=True)
    admin = simuler.Api(EMARGE, simuler.jeton(session.ISSUER, session.RETOUR, "demo-admin", demo["demo-admin"],
                                             vault["vault_keycloak_demo_totp_secrets"]["demo-admin"]))
    formateur = Compte("demo-formateur", demo["demo-formateur"])
    comptes = [Compte(e, vault["vault_keycloak_eleves_password"]) for e in ELEVES]
    seance = simuler.preparer_seance(admin, formateur, ELEVES, "Europe/Paris",
                                     DUREE_A_BLANC if args.a_blanc else DUREE_SEANCE)[0]["id"]
    simuler.exiger(*formateur.appel("POST", f"/seances/{seance}/ouverture"), (200,), "ouverture")

    navigateur = formateur.navigateur

    def lire_en_base():
        statut, corps = formateur.appel("GET", f"/seances/{seance}/qr")
        simuler.exiger(statut, corps, (200,), "lecture")

    def se_connecter():
        if not navigateur.ouvrir()[1]:
            raise RuntimeError("session non reconnue")

    sondes = [Sonde("Page d'Émarge", lambda: ouvrir(EMARGE + "/")),
              Sonde("API d'Émarge avec la base", lire_en_base),
              Sonde("Nouvelle connexion Keycloak", se_connecter),
              Sonde("Grafana", lambda: ouvrir(GRAFANA + "/api/health"), 2)]
    ping = Ping(odin, adresse)
    signatures = [Signature(comptes[0], formateur, seance, horloge())]
    t0 = 0.0
    try:
        for fil in [*sondes, cluster, alertes, ping, signatures[0],
                    threading.Thread(target=renouveler_jetons, args=([formateur, *comptes],), daemon=True)]:
            fil.start()
        noter(f"Mesure lancée. Primaire PostgreSQL : {cluster.etat['PostgreSQL, primaire']}")
        fini.wait(15)
        if not all(s.stable(8) for s in sondes) or not signatures[0].resultat or not ping.recus:
            raise RuntimeError("les services ne répondent pas tous avant la panne, test abandonné")

        if args.a_blanc:
            t0 = horloge()
            noter("Répétition à blanc : aucune panne")
        else:
            print(f"\n>>> Tout répond. ARRÊTEZ {args.noeud} DANS CLOUDSTACK (Stop, « Force stop »). <<<\n", flush=True)
            limite = horloge() + 480
            while not ping.t0:
                if horloge() > limite:
                    raise RuntimeError("aucune panne détectée en 8 minutes, test abandonné")
                fini.wait(0.5)
            t0 = ping.t0
            noter(f"PANNE : {args.noeud} ne répond plus au ping", t0)

        ecart = 3 if args.a_blanc else 10
        nouvelles = [Signature(c, formateur, seance, t0 + ecart * i) for i, c in enumerate(comptes[1:])]
        signatures += nouvelles
        for signature in nouvelles:
            signature.start()

        if args.a_blanc:
            fini.wait(40)
        else:
            limite = t0 + 720
            while horloge() < limite and not (
                    horloge() > t0 + 180 and all(s.resultat for s in signatures) and alertes.discord
                    and all(s.stable(30) for s in sondes)):
                fini.wait(1)
            noter("Service rétabli sans le nœud, alerte reçue" if horloge() < limite
                  else "12 minutes écoulées, tout n'est pas rétabli : voir le bilan")
            print(f"\n>>> RALLUMEZ {args.noeud} DANS CLOUDSTACK (Start). <<<\n", flush=True)
            limite = horloge() + 1200
            while horloge() < limite and not cluster.complet():
                fini.wait(2)
            noter("Cluster complet : tout est de nouveau en double" if cluster.complet()
                  else "20 minutes écoulées, le cluster n'est pas complet")
            fini.wait(20)
    except KeyboardInterrupt:
        noter("Arrêt demandé")
    finally:
        fini.set()
        ping.processus.terminate()

    t0 = t0 or horloge()
    primaire = commande("kubectl", "-n", "data", "get", "pod", "-l",
                        "cnpg.io/cluster=asgard-pg,cnpg.io/instanceRole=primary",
                        "-o", "jsonpath={.items[0].metadata.name}")
    en_base = int(commande("kubectl", "-n", "data", "exec", primaire, "-c", "postgres", "--", "psql", "-U", "postgres",
                           "-d", "emarge", "-tAc", "SELECT count(*) FROM emargement WHERE signature IS NOT NULL "
                           f"AND role = 'apprenant' AND seance_id = '{seance}'"))
    signees = [s for s in signatures if s.fin]
    lignes = ["", f"BILAN — {args.noeud}, début {hms(t0)} UTC"
              + (" (répétition à blanc)" if args.a_blanc else ""), ""]
    lignes += [s.bilan(t0) for s in sondes]
    lignes += ["", f"Signatures : {len(signees)} sur {len(signatures)} acceptées ; dans la base : {en_base}"]
    lignes += [f"  {s.eleve.nom} : {s.resultat or 'NON SIGNÉE'}"
               + (f" en {s.fin - s.depart:.1f} s ({s.essais} essai(s))" if s.fin else "") for s in signatures]
    perdues = en_base < len(signees)
    lignes += ["", "Signature acceptée puis perdue : " + (f"OUI, {len(signees) - en_base}" if perdues else "aucune")]
    texte = "\n".join(lignes)
    print(texte)
    journal.write(texte + "\n")
    journal.close()
    with open(dossier / f"{nom}.csv", "w", encoding="utf-8") as mesures:
        mesures.write("sonde;heure_utc;ok;detail\n")
        for sonde in sondes:
            mesures.writelines(f"{sonde.nom};{hms(i)};{int(ok)};{d.replace(';', ',')}\n" for i, ok, d in sonde.essais)
    print(f"\nJournal : {dossier / nom}.txt (mesures : .csv)")
    return 1 if perdues or len(signees) < len(signatures) else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as err:
        print(f"ÉCHEC : {err.cmd[0]} : {(err.stderr or '').strip()[:300]}", file=sys.stderr)
        sys.exit(1)
    except (RuntimeError, OSError, subprocess.SubprocessError) as err:
        print(f"ÉCHEC : {err}", file=sys.stderr)
        sys.exit(1)
