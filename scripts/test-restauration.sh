#!/usr/bin/env bash
# Lot 9 — test de restauration chronométré (EXG TEC 02, décision D-16).
# À lancer depuis le poste de contrôle (WSL), VPN connecté :
#   scripts/test-restauration.sh
#
# 1. Crée un émargement témoin dans la base emarge (marqué « temoin-restauration-<date> »).
# 2. Sauvegarde complète : ansible-playbook backup.yml.
# 3. Incident simulé : la base emarge est supprimée (DROP DATABASE).
# 4. Restauration : ansible-playbook restore.yml (durée = temps de remise en service).
# 5. Vérifie que l'émargement témoin est revenu.
#
# DESTRUCTIF pour la base emarge entre les étapes 3 et 4 : à ne pas lancer pendant une séance.
# Le témoin reste ensuite dans la base ; 20_emarge_demo.yml recharge un jeu de démonstration propre.
set -euo pipefail

racine="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export KUBECONFIG="${KUBECONFIG_SECOURS:-$HOME/.kube/asgard-admin.kubeconfig}"
temoin="temoin-restauration-$(date -u +%Y%m%dT%H%M%SZ)"

heure() { date '+%H:%M:%S'; }
etape() { printf '\n\033[1m[%s] %s\033[0m\n' "$(heure)" "$*"; }
# Instance primaire du cluster asgard-pg, relue à chaque appel : elle peut changer (D-19).
primaire() {
  kubectl -n data get pod -l cnpg.io/cluster=asgard-pg,cnpg.io/instanceRole=primary -o jsonpath='{.items[0].metadata.name}'
}
psql_emarge() {
  kubectl -n data exec "$(primaire)" -c postgres -- psql -U postgres -d emarge -v ON_ERROR_STOP=1 -tAc "$1"
}

adresse="$(kubectl -n emarge get configmap emarge-config -o jsonpath='{.data.PGHOST}')"
case "${adresse}" in
  asgard-pg-rw.*) ;;
  *) echo "Émarge lit ${adresse}, pas asgard-pg : test refusé." >&2; exit 1 ;;
esac

etape "0. État de départ"
kubectl get nodes
kubectl -n emarge get deployments
echo "Émargements en base : $(psql_emarge 'SELECT count(*) FROM emargement')"

etape "1. Création de l'émargement témoin ${temoin}"
# Un apprenant inscrit, sur la séance la plus récente où il n'a pas encore émargé.
psql_emarge "
  INSERT INTO emargement (seance_id, utilisateur_id, role, statut, horodatage, empreinte)
  SELECT s.id, i.apprenant_id, 'apprenant', 'present', now(), '${temoin}'
  FROM seance s JOIN inscription i ON i.groupe_id = s.groupe_id
  WHERE NOT EXISTS (SELECT 1 FROM emargement e WHERE e.seance_id = s.id AND e.utilisateur_id = i.apprenant_id)
  ORDER BY s.date DESC, s.debut DESC LIMIT 1
  RETURNING id" | head -1
psql_emarge "SELECT e.id, u.identifiant, s.date, e.statut, e.empreinte FROM emargement e
             JOIN utilisateur u ON u.id = e.utilisateur_id JOIN seance s ON s.id = e.seance_id
             WHERE e.empreinte = '${temoin}'"

etape "2. Sauvegarde complète (backup.yml)"
debut_sauvegarde=$(date +%s)
(cd "${racine}/ansible" && ansible-playbook backup.yml | tail -15)
fin_sauvegarde=$(date +%s)

etape "3. Incident simulé : suppression de la base emarge"
kubectl -n data exec "$(primaire)" -c postgres -- psql -U postgres -d postgres -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE emarge WITH (FORCE)"
debut_incident=$(date +%s)
if psql_emarge "SELECT 1" 2>/dev/null; then echo "ERREUR : la base existe encore"; exit 1; fi
echo "La base emarge n'existe plus. Code HTTP de l'API : $(curl -s -o /dev/null -w '%{http_code}' https://emarge.asgard.internal/api/me || true)"

etape "4. Restauration (restore.yml)"
debut_restauration=$(date +%s)
(cd "${racine}/ansible" && ansible-playbook restore.yml -e restauration_confirmee=oui | tail -12)
fin_restauration=$(date +%s)

etape "5. Vérification de l'émargement témoin"
trouve="$(psql_emarge "SELECT count(*) FROM emargement WHERE empreinte = '${temoin}'")"
psql_emarge "SELECT e.id, u.identifiant, s.date, e.statut, e.empreinte FROM emargement e
             JOIN utilisateur u ON u.id = e.utilisateur_id JOIN seance s ON s.id = e.seance_id
             WHERE e.empreinte = '${temoin}'"
echo "Émargements en base : $(psql_emarge 'SELECT count(*) FROM emargement')"
echo "Code HTTP de l'API : $(curl -s -o /dev/null -w '%{http_code}' https://emarge.asgard.internal/api/me) (401 attendu : l'API répond)"
kubectl -n emarge get pods -o wide

etape "Résultat"
if [ "${trouve}" = "1" ]; then echo "Émargement témoin retrouvé : OK"; else echo "Émargement témoin ABSENT : ÉCHEC"; exit 1; fi
printf 'Durée de la sauvegarde       : %4d s\n' $(( fin_sauvegarde - debut_sauvegarde ))
printf 'Durée de la restauration     : %4d s\n' $(( fin_restauration - debut_restauration ))
printf 'Indisponibilité de la base   : %4d s (de la suppression à la fin de la restauration)\n' $(( fin_restauration - debut_incident ))
