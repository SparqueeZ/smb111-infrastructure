# Procédure — Maintenance et vérifications (lot 9)

Décision : D-17. Playbooks : `verify.yml` (contrôle de l'état), `maintenance.yml` (mises à jour système et redémarrages).

## Vérifier l'état de la plateforme

```bash
cd ~/smb111-infrastructure/ansible
ansible-playbook verify.yml
```

Aucune modification : le playbook lit l'état, puis écrit un rapport Markdown dans `~/rapports-asgard/verification-<date>.md`. Il échoue si un contrôle est KO.

| Contrôle | Attendu |
|---|---|
| Nœuds | 3 nœuds `Ready` |
| Pods | aucun pod en échec ni en attente |
| Certificats cert-manager | tous `Ready`, plus de 14 jours avant expiration |
| Certificats kubeadm | plus de 30 jours avant expiration |
| RBAC | les ClusterRoleBindings gérés par Ansible sont présents |
| Séparation des rôles (`kubectl auth can-i`) | `oidc:k8s-lecteurs` peut lister les pods mais pas les supprimer ; `oidc:k8s-admins` peut supprimer un nœud |
| Ports ouverts depuis le poste | 22, 6443, 80, 443 |
| Ports fermés depuis le poste | etcd (2379), kubelet (10250), PostgreSQL (5432), node-exporter (9100), NodePort, SSH direct sur les workers |
| DNS interne | `emarge.asgard.internal` résolu par dnsmasq |
| Émarge | `/api/me` répond 401 (application en service, authentification exigée) |
| Sauvegarde PostgreSQL | moins de 26 h |
| Instantané etcd | moins de 26 h |
| Archive rapatriée | présente sur le poste |
| Résidus | aucun dossier de travail de sauvegarde ou de restauration laissé sur Odin |

À lancer :
- avant et après toute intervention (maintenance, montée de version, restauration) ;
- au moins une fois par semaine.

## Maintenance des nœuds

```bash
ansible-playbook backup.yml        # d'abord
ansible-playbook maintenance.yml   # mises à jour, redémarrage si le système le demande
ansible-playbook verify.yml        # ensuite
```

Options :
- `-e maintenance_redemarrage=si_necessaire` (par défaut) : redémarre seulement si `/var/run/reboot-required` existe ;
- `-e maintenance_redemarrage=toujours` : redémarre chaque nœud ;
- `-e maintenance_redemarrage=jamais` : mises à jour seulement, sans drain ni redémarrage ;
- `--limit tyr-wk-02` : un seul nœud.

Déroulé, **un nœud à la fois** : les workers d'abord (Thor, puis Tyr), Odin en dernier. Pour chaque nœud :
1. contrôle préalable : 3 nœuds `Ready`, Émarge complet. Sinon, arrêt avant de toucher quoi que ce soit ;
2. `apt upgrade` (mode `safe` : ne retire aucun paquet). Les paquets Kubernetes figés (`hold`) ne bougent pas : leur montée suit [upgrade-kubernetes.md](upgrade-kubernetes.md) ;
3. si un redémarrage est nécessaire : `kubectl drain`. Les pods sont évacués vers l'autre worker, sauf PostgreSQL, dont le volume est lié à Thor ;
4. redémarrage, puis attente : API (`/readyz`), nœud `Ready` ;
5. `kubectl uncordon`, puis attente de PostgreSQL et d'Émarge avant de passer au nœud suivant.

Les PodDisruptionBudgets (`minAvailable: 1`) empêchent le drain de couper les deux répliques d'Émarge à la fois.

## Coupures attendues

| Nœud redémarré | Effet |
|---|---|
| Tyr | aucune coupure attendue : Émarge reste servi par Thor |
| Thor | **PostgreSQL arrêté** pendant le redémarrage (1 à 2 min) : Émarge et Keycloak répondent en erreur. Les pages déjà chargées restent affichées |
| Odin | **API Kubernetes coupée** (1 à 2 min) : `kubectl` indisponible. L'application continue d'être servie par les workers |

Le répartiteur de charge CloudStack n'a pas de contrôle de santé (voir D-17) : pendant le redémarrage d'un worker, une partie des requêtes peut lui être envoyée et échouer.

Mesure réelle : lancer la sonde dans un second terminal pendant la maintenance.

```bash
~/smb111-infrastructure/scripts/sonde-disponibilite.sh   # Ctrl+C à la fin : résumé des coupures
```

Le résultat est reporté dans D-17.

## Si un nœud ne revient pas

1. Console CloudStack : la VM est-elle démarrée ? Lire sa console.
2. `ssh` sur le nœud (rebond par Odin pour les workers) : `systemctl status kubelet containerd`, `journalctl -u kubelet -b`.
3. Le nœud reste `cordoned` tant que le playbook n'a pas fini : après réparation, `kubectl uncordon <nœud>`.
4. Thor perdu : PostgreSQL ne redémarre pas ailleurs (D-05). Reconstruire le worker, puis `restore.yml` ([sauvegarde-restauration.md](sauvegarde-restauration.md)).
