#!/usr/bin/env python3
"""Lance maintenance.yml et mesure le service pendant toute la maintenance (EXG FCT 05, D-17, D-19).

    export KUBECONFIG=~/.kube/asgard-admin.kubeconfig
    scripts/mesurer-maintenance.py --essai                  # 15 s de mesure, sans maintenance
    scripts/mesurer-maintenance.py                          # les trois nœuds
    scripts/mesurer-maintenance.py --limit thor-wk-01       # options transmises à ansible-playbook

Chaque seconde : page d'Émarge, lecture en base par l'API avec un compte connecté, nouvelle connexion
Keycloak. Refuse de commencer si le cluster n'est pas complet. Sauvegarde (backup.yml) à faire avant.
Journal, mesures et sortie d'Ansible : ~/rapports-asgard/. Ctrl+C arrête la mesure, pas la maintenance.
"""

import datetime
import importlib.util
import pathlib
import subprocess
import sys
import threading

import yaml

ICI = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("panne", ICI / "mesurer-panne-noeud.py")
panne = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(panne)
simuler = panne.simuler
NOEUDS = ["thor-wk-01", "tyr-wk-02", "odin-cp-01"]


class Cluster(panne.Cluster):
    """Ajoute l'état et la mise en maintenance (cordon) des trois nœuds."""

    def _lire(self):
        etat = super()._lire()
        for noeud in panne.kubectl_json("get", "nodes")["items"]:
            nom = noeud["metadata"]["name"]
            pret = next(c["status"] for c in noeud["status"]["conditions"] if c["type"] == "Ready")
            etat[f"{nom} joignable"] = "oui" if pret == "True" else "non"
            etat[f"{nom} en maintenance"] = "oui" if noeud["spec"].get("unschedulable") else "non"
        return etat


def main() -> int:
    options = sys.argv[1:]
    essai = "--essai" in options
    dossier = pathlib.Path.home() / "rapports-asgard"
    dossier.mkdir(mode=0o700, exist_ok=True)
    nom = f"maintenance{'-essai' if essai else ''}-{datetime.datetime.now():%Y%m%d-%H%M%S}"

    cluster = Cluster(NOEUDS[0])
    cluster.etat = cluster._lire()
    if not cluster.complet():
        raise RuntimeError(f"le cluster n'est pas complet, maintenance refusée : {cluster.etat}")
    vault = yaml.safe_load(subprocess.run(
        ["ansible-vault", "view", "group_vars/all/vault.yml"], cwd=panne.ANSIBLE, check=True,
        capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout)
    formateur = panne.Compte("demo-formateur", vault["vault_keycloak_demo_passwords"]["demo-formateur"])

    def lire_en_base():
        simuler.exiger(*formateur.appel("GET", "/me"), (200,), "lecture")

    def se_connecter():
        if not formateur.navigateur.ouvrir()[1]:
            raise RuntimeError("session non reconnue")

    sondes = [panne.Sonde("Page d'Émarge", lambda: panne.ouvrir(panne.EMARGE + "/")),
              panne.Sonde("API d'Émarge avec la base", lire_en_base),
              panne.Sonde("Nouvelle connexion Keycloak", se_connecter)]
    code = 0
    with open(dossier / f"{nom}.txt", "w", encoding="utf-8") as panne.journal:
        for fil in [*sondes, cluster, threading.Thread(target=panne.renouveler_jetons, args=([formateur],),
                                                       daemon=True)]:
            fil.start()
        panne.noter(f"Mesure lancée. Primaire PostgreSQL : {cluster.etat['PostgreSQL, primaire']}")
        panne.fini.wait(12)
        if not all(s.stable(8) for s in sondes):
            panne.fini.set()
            raise RuntimeError("les services ne répondent pas tous, maintenance non lancée")
        t0 = sondes[0].essais[0][0] if essai else panne.horloge()
        if not essai:
            panne.noter("maintenance.yml lancé")
            with open(dossier / f"{nom}-ansible.log", "w", encoding="utf-8") as sortie:
                playbook = subprocess.Popen(["ansible-playbook", "maintenance.yml", *options], cwd=panne.ANSIBLE,
                                            stdin=subprocess.DEVNULL, stdout=sortie, stderr=subprocess.STDOUT,
                                            start_new_session=True)
            try:
                code = playbook.wait()
                panne.noter(f"maintenance.yml terminé, code {code}")
                panne.fini.wait(30)
            except KeyboardInterrupt:
                panne.noter("Mesure arrêtée ; maintenance.yml continue en arrière-plan")
        fin = panne.horloge()
        panne.fini.set()
        texte = "\n".join(["", f"BILAN — {'essai sans maintenance' if essai else 'maintenance'}, "
                           f"{panne.hms(t0)} à {panne.hms(fin)} UTC ({(fin - t0) / 60:.1f} min)", "",
                           *[s.bilan(t0) for s in sondes]])
        print(texte)
        panne.journal.write(texte + "\n")
    with open(dossier / f"{nom}.csv", "w", encoding="utf-8") as mesures:
        mesures.write("sonde;heure_utc;ok;detail\n")
        for sonde in sondes:
            mesures.writelines(f"{sonde.nom};{panne.hms(i)};{int(ok)};{d.replace(';', ',')}\n"
                               for i, ok, d in sonde.essais)
    print(f"\nJournal : {dossier / nom}.txt")
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as err:
        print(f"ÉCHEC : {err.cmd[0]} : {(err.stderr or '').strip()[:300]}", file=sys.stderr)
        sys.exit(1)
    except (RuntimeError, OSError, subprocess.SubprocessError) as err:
        print(f"ÉCHEC : {err}", file=sys.stderr)
        sys.exit(1)
