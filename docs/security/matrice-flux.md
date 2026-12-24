# Matrice des flux — Asgard

Projet SMB111 — Émarge · état au 24/12/2026 · vue d'ensemble : [schéma réseau](../schemas/schema-reseau.png)

Ce document liste les flux réseau de la plateforme : qui parle à qui, sur quel port et pourquoi. Il décrit la configuration en place, pas une intention. Sources : `terraform/environments/production/heimdall.tf` et `exposure.tf` (ACL et redirections), `kubernetes/**` (NetworkPolicies), cibles relevées dans Prometheus.

## Comment lire ce document

Deux filtres se complètent :

1. **L'ACL Heimdall**, sur le routeur du VPC, filtre ce qui entre dans le tier Asgard et ce qui en sort. Tout ce qui n'est pas listé est refusé, dans les deux sens.
2. **Les NetworkPolicies**, appliquées par Calico, filtrent les flux **entrants** des pods dans `emarge`, `identity`, `data` et `monitoring`. Tout y est refusé par défaut (`refus-entrant-par-defaut`), puis chaque flux utile est ouvert.

La colonne « Contrôle » donne la règle qui autorise le flux. « Aucun filtre » signale un flux possible sans règle dédiée : voir [Limites](#limites).

## 1. Entrées dans le tier (ACL Heimdall)

| Règle | Source | Destination | Protocole, port | Justification |
|---|---|---|---|---|
| 10 | VPN 100.64.0.0/10 | Odin, par 10.0.50.31 | TCP 22 | Administration SSH et Ansible ; rebond vers Thor et Tyr |
| 20 | École 10.0.40.0/23 | Odin, par 10.0.50.31 | TCP 22 | Même usage, depuis l'école |
| 30 | VPN 100.64.0.0/10 | Traefik (Thor, Tyr), par 10.0.50.33 | TCP 80 | Redirection vers HTTPS uniquement |
| 40 | École 10.0.40.0/23 | Traefik, par 10.0.50.33 | TCP 80 | Redirection vers HTTPS uniquement |
| 50 | Tier 10.35.10.0/24 | Traefik, par 10.0.50.33 | TCP 80 | Routeur 10.35.10.1, qui relaie le load balancer |
| 60 | VPN 100.64.0.0/10 | Traefik, par 10.0.50.33 | TCP 443 | Émarge, Keycloak et Grafana en HTTPS |
| 70 | École 10.0.40.0/23 | Traefik, par 10.0.50.33 | TCP 443 | Même usage, depuis l'école |
| 80 | Tier 10.35.10.0/24 | Traefik, par 10.0.50.33 | TCP 443 | Load balancer, et accès des pods à `auth.asgard.internal` |
| 90 | VPN 100.64.0.0/10 | Odin, par 10.0.50.31 | TCP 6443 | API Kubernetes (`kubectl`) : VPN seulement |
| 100 | VPN 100.64.0.0/10 | Odin, par 10.0.50.31 | UDP 53 | DNS interne `asgard.internal` : VPN seulement |
| — | toute autre source ou tout autre port | tier Asgard | tous | **Refusé** (DROP final du routeur) |

## 2. Sorties du tier (ACL Heimdall)

| Règle | Source | Destination | Protocole, port | Justification |
|---|---|---|---|---|
| 510 | VM et pods | Internet | TCP 80 | Dépôts apt |
| 520 | VM et pods | Internet, 10.0.50.33 | TCP 443 | Registres d'images, charts Helm, webhook Discord (Alertmanager), Keycloak par son adresse publique |
| 530 | VM | Internet | UDP 123 | Heure (NTP) : indispensable aux certificats, aux jetons et aux codes TOTP |
| 540 | VM et pods | 10.0.50.1 | UDP 53 | DNS du lab |
| 550 | VM et pods | 10.0.50.1 | TCP 53 | DNS du lab, réponses longues |
| 910 | VM et pods | toute autre destination | tous | **Refusé** |

Vues d'Internet et du lab, ces sorties portent l'adresse Source NAT (10.0.50.26).

## 3. Entre les VM du tier

Ces flux ne traversent pas le routeur : l'ACL ne les voit pas.

| Source | Destination | Protocole, port | Justification | Contrôle |
|---|---|---|---|---|
| Odin | Thor, Tyr | TCP 22 | Rebond SSH, Ansible | Clé SSH |
| les 3 nœuds | les 3 nœuds | UDP 4789 | Réseau des pods entre nœuds (Calico, VXLAN) | Aucun filtre |
| nœuds (Calico) | Typha | TCP 5473 | Distribution de la configuration réseau | TLS mutuel |
| Thor, Tyr, pods | Odin | TCP 6443 | API Kubernetes : kubelet, opérateurs | TLS et RBAC |
| Odin (API) | les 3 nœuds | TCP 10250 | kubelet : journaux, `kubectl exec` | TLS et RBAC |
| API Kubernetes | etcd (Odin, sur la même VM) | TCP 2379 | État du cluster | TLS mutuel |

## 4. Entre les pods : application et données

| Source | Destination | Protocole, port | Justification | Contrôle |
|---|---|---|---|---|
| Traefik | Émarge web | TCP 8080 | Pages du site | `emarge/traefik-vers-web` |
| Traefik | Émarge API | TCP 8000 | Requêtes `/api` | `emarge/traefik-vers-api` |
| Traefik | Keycloak | TCP 8080 | Connexions, jetons, clés publiques | `identity/traefik-vers-keycloak` |
| Traefik | Grafana | TCP 3000 | Tableaux de bord | `monitoring/traefik-vers-grafana` |
| Émarge API ; Jobs `emarge-migrate` et `emarge-seed` | PostgreSQL | TCP 5432 | Base `emarge` | `data/vers-asgard-pg` |
| Keycloak | PostgreSQL | TCP 5432 | Base `keycloak` | `data/vers-asgard-pg` |
| Sauvegarde nocturne | PostgreSQL | TCP 5432 | `pg_dump` des deux bases (D-16) | `data/vers-asgard-pg` |
| PostgreSQL | PostgreSQL (autre instance) | TCP 5432, 8000 | Réplication et contrôle mutuel de l'état (D-19) | `data/vers-asgard-pg` |
| Opérateur CloudNativePG | PostgreSQL | TCP 5432, 8000 | État des instances, bascule (D-19) | `data/vers-asgard-pg` |
| Keycloak | Keycloak (autre pod) | TCP 7800, 57800 | Sessions partagées, détection de panne (D-19) | `identity/keycloak-entre-pods` |
| Émarge API, Grafana, API Kubernetes | Traefik, par 10.0.50.33 | TCP 443 | Clés publiques et connexion Keycloak (`auth.asgard.internal`) | ACL, règles 80 et 520 |
| Tous les pods | CoreDNS | UDP et TCP 53 | Résolution des noms | Aucun filtre |

Traefik parle en HTTP aux pods : le chiffrement HTTPS s'arrête à lui. Vers PostgreSQL, Keycloak et la réplication utilisent TLS 1.3, mais **l'API d'Émarge se connecte sans chiffrement** (relevé le 24/12/2026 dans `pg_stat_ssl`).

## 5. Entre les pods : supervision

Le namespace `monitoring` peut joindre **tous les ports** des pods de `emarge`, `identity`, `data` et `monitoring` (règles `depuis-monitoring`). Les flux réellement utilisés sont ceux-ci.

| Source | Destination | Protocole, port | Justification | Contrôle |
|---|---|---|---|---|
| Prometheus | Émarge API | TCP 8081 | Métriques, dont le nombre de signatures | `emarge/depuis-monitoring` |
| Prometheus | PostgreSQL | TCP 9187 | Métriques des deux instances | `data/depuis-monitoring` |
| Prometheus | Grafana 3000, Loki 3100, Alertmanager 9093 et 8080, Prometheus 9090 et 8080, Alloy 12345, kube-state-metrics et opérateur 8080 | TCP | Métriques de la supervision | `monitoring/depuis-monitoring` |
| Prometheus | nœuds : 9100, 10249, 10250 ; Odin : 6443, 2381, 10257, 10259 | TCP | Métriques des VM et du plan de contrôle | Réseau des nœuds |
| Prometheus | CoreDNS 9153, cert-manager 9402 | TCP | Métriques | Aucun filtre |
| Prometheus | Alertmanager | TCP 9093 | Envoi des alertes | `monitoring/depuis-monitoring` |
| Alertmanager | Alertmanager (autre pod) | TCP et UDP 9094 | Un seul message par alerte (D-19) | `monitoring/depuis-monitoring` |
| Alertmanager | Discord | TCP 443 | Alertes dans `#alertes` | ACL, règle 520 |
| Alloy | Loki | TCP 3100 | Envoi des journaux | `monitoring/depuis-monitoring` |
| Grafana | Prometheus 9090, Loki 3100 | TCP | Affichage | `monitoring/depuis-monitoring` |
| KEDA (`keda-operator`) | Prometheus | TCP 9090 | Nombre de signatures, pour ajuster les pods de l'API (D-18) | `monitoring/keda-vers-prometheus` |

La règle `identity/depuis-monitoring` est en place, mais Prometheus ne collecte pas encore les métriques de Keycloak (port 9000).

## 6. Hors du tier

| Source | Destination | Protocole, port | Justification |
|---|---|---|---|
| Poste de contrôle | API CloudStack, 10.1.51.2 | TCP 8443 | Terraform. Injoignable depuis les VM |

## Limites

À dire franchement en soutenance :

- **Les sorties des pods ne sont pas filtrées** par les NetworkPolicies. Un pod compromis peut joindre Internet en 80 et 443 (règles 510 et 520).
- **Les autres namespaces n'ont pas de NetworkPolicy** : `traefik`, `cert-manager`, `cnpg-system`, `keda`, `kube-system`, `calico-system`. Leurs pods sont joignables depuis tout le cluster.
- **`depuis-monitoring` ouvre tous les ports**, y compris PostgreSQL 5432. La restreindre aux ports du tableau 5 est une amélioration simple.
- **L'API d'Émarge parle à PostgreSQL en clair**, sur le réseau des pods. La base accepte déjà TLS : il reste à l'activer dans l'application.
- **Les flux entre VM ne sont pas filtrés** : une VM compromise atteint les ports ouverts des deux autres.
- **Depuis l'école, le DNS interne et l'API Kubernetes ne sont pas joignables** : la démonstration demande le VPN.

## Prévu, pas encore en place (D-20)

| Source | Destination | Protocole, port | Justification |
|---|---|---|---|
| Sauvegarde nocturne, Odin | Mímir, 10.35.10.20 | TCP 22 | Dépôt des sauvegardes, en écriture seule |
| Alertmanager | Mímir | port à définir | Veille de l'alerte `Watchdog` |

## Vérification

- `ansible-playbook verify.yml` teste depuis un poste les ports ouverts (22, 6443, 80, 443, 53/udp) et une sélection de ports internes, qui doivent être fermés. Dernier passage : 24/12/2026, 17 contrôles OK sur 17.
- Le cloisonnement des pods a été testé le 08/12/2026 avec l'ancienne base : [lot7-networkpolicies.txt](../captures/lot7-networkpolicies.txt). À rejouer avec `asgard-pg` dans les tests de sécurité du lot 10.

Toute nouvelle règle d'ACL ou NetworkPolicy doit être ajoutée ici dans le même commit.
