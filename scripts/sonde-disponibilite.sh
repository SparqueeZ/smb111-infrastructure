#!/usr/bin/env bash
# Lot 9 — sonde de disponibilité d'Émarge pendant une maintenance (EXG FCT 05).
# Interroge chaque seconde, par le load balancer et Traefik comme un utilisateur :
#   la page d'accueil (200 attendu) et l'API (/api/me : 401 attendu, preuve qu'elle répond
#   et que sa base est joignable — un pod dont /readyz échoue sort de la répartition).
#
#   scripts/sonde-disponibilite.sh [fichier-journal]     # Ctrl+C pour arrêter et voir le bilan
#
# Chaque ligne : heure, code de la page, code de l'API, durée. Bilan à l'arrêt : nombre de
# requêtes, échecs, et plages horaires sans service.
set -uo pipefail

hote="${EMARGE_HOTE:-emarge.asgard.internal}"
journal="${1:-sonde-$(date +%Y%m%d-%H%M%S).log}"
total=0; echecs=0; debut_panne=""; pannes=()

bilan() {
  [ -n "${debut_panne}" ] && pannes+=("${debut_panne} → $(date +%H:%M:%S)")
  {
    echo
    echo "Bilan : ${total} sondes, ${echecs} en échec ($(( total ? echecs * 100 / total : 0 )) %)."
    if [ ${#pannes[@]} -eq 0 ]; then echo "Aucune interruption observée."
    else printf 'Interruption : %s\n' "${pannes[@]}"; fi
  } | tee -a "${journal}"
  exit 0
}
trap bilan INT TERM

echo "Sonde de https://${hote} — journal : ${journal}" | tee "${journal}"
while true; do
  t0=$(date +%s%N)
  page=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "https://${hote}/" || true)
  api=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "https://${hote}/api/me" || true)
  ms=$(( ($(date +%s%N) - t0) / 1000000 ))
  total=$(( total + 1 ))
  if [ "${page}" = "200" ] && [ "${api}" = "401" ]; then
    etat="ok"
    if [ -n "${debut_panne}" ]; then pannes+=("${debut_panne} → $(date +%H:%M:%S)"); debut_panne=""; fi
  else
    etat="ÉCHEC"; echecs=$(( echecs + 1 ))
    [ -z "${debut_panne}" ] && debut_panne="$(date +%H:%M:%S)"
  fi
  printf '%s page=%s api=%s %5d ms %s\n' "$(date +%H:%M:%S)" "${page}" "${api}" "${ms}" "${etat}" | tee -a "${journal}"
  sleep 1
done
