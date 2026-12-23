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
1. contrôle préalable : 3 nœuds `Ready`, Émarge complet, PostgreSQL à 2 instances. Sinon, arrêt avant de toucher quoi que ce soit ;
2. `apt upgrade` (mode `safe` : ne retire aucun paquet). Les paquets Kubernetes figés (`hold`) ne bougent pas : leur montée suit [upgrade-kubernetes.md](upgrade-kubernetes.md) ;
3. si un redémarrage est nécessaire : `kubectl drain`. Les pods sont évacués vers l'autre worker. Si le primaire PostgreSQL est sur le nœud, son rôle passe d'abord à l'autre instance (D-19) ;
4. redémarrage, puis attente : API (`/readyz`), nœud `Ready` ;
5. `kubectl uncordon`, puis attente des deux instances de PostgreSQL et d'Émarge avant de passer au nœud suivant.

Les PodDisruptionBudgets (`minAvailable: 1`) empêchent le drain de couper les deux répliques d'Émarge à la fois.

## Coupures attendues

Mesurées le 12/12/2026 (détail dans D-17), **avec l'ancienne base unique sur Thor**. À refaire avec PostgreSQL en deux instances (D-19) :

| Nœud redémarré | Effet |
|---|---|
| Thor | **API d'Émarge en erreur 503 pendant environ 50 s** : PostgreSQL est arrêté. Keycloak est touché aussi. Les pages déjà chargées restent affichées. Quelques requêtes isolées sans réponse en plus |
| Tyr | quelques requêtes isolées sans réponse pendant environ 25 s |
| Odin | `kubectl` indisponible 1 à 2 min. L'application reste servie, mais le DNS interne (dnsmasq) est coupé : quelques requêtes échouent si le nom n'est pas déjà en cache sur le poste |

Les requêtes isolées viennent du répartiteur de charge CloudStack : il met une dizaine de secondes à écarter un worker muet (mesuré le 22/12/2026, D-19).

Mesure : lancer la sonde dans un second terminal pendant la maintenance.

```bash
~/smb111-infrastructure/scripts/sonde-disponibilite.sh   # Ctrl+C à la fin : résumé des coupures
```

Le résultat est reporté dans D-17.

## Test de panne d'un worker (D-19)

`scripts/mesurer-panne-noeud.py` mesure la perte brutale d'un worker pendant une séance. Il ne coupe rien lui-même : la VM s'arrête et redémarre à la main dans CloudStack. À lancer hors séance réelle, VPN actif, après une sauvegarde (`backup.yml`).

```bash
export KUBECONFIG=~/.kube/asgard-admin.kubeconfig
cd ~/smb111-infrastructure
scripts/mesurer-panne-noeud.py thor-wk-01 --a-blanc   # répétition d'une minute, sans panne
scripts/mesurer-panne-noeud.py thor-wk-01             # le vrai test, 15 à 20 min
```

1. Le script connecte les comptes de démonstration et ouvre une séance. Il refuse de continuer si le cluster n'est pas complet.
2. Quand il affiche « ARRÊTEZ », arrêter la VM dans CloudStack : **Stop**, case **Force stop** (arrêt net ; sans elle, le système s'éteint proprement et le test est moins réaliste). La séance dure 15 minutes : couper dans les 8 minutes.
3. Dix élèves signent, dont neuf après la panne. Chacun réessaie jusqu'à être accepté.
4. Quand il affiche « RALLUMEZ », démarrer la VM (**Start**). Le script attend que tout soit de nouveau en double.
5. Le bilan donne la durée de chaque coupure et compare les signatures acceptées à celles de la base. Journal et mesures : `~/rapports-asgard/`.

6. **Rééquilibrer** : Kubernetes ne déplace pas les pods déjà lancés. Après le retour du nœud, regarder où ils sont :

```bash
kubectl -n emarge get pods -o wide
kubectl -n cnpg-system get pods -o wide
```

Si les deux pods `emarge-api`, ou les deux pods `cnpg-cloudnative-pg`, sont sur le même worker, en supprimer **un seul** : son remplaçant part sur l'autre worker, et le pod restant assure le service.

```bash
kubectl -n emarge delete pod <un-des-deux-pods-emarge-api>
kubectl -n cnpg-system delete pod <un-des-deux-pods-cnpg>
```

Résultat du 23/12/2026 : service revenu en moins d'une minute et demie, aucune signature perdue (D-19).

Avant de relancer : attendre la fin de la séance précédente (Émarge refuse deux séances en même temps pour un groupe).

## Si un nœud ne revient pas

1. Console CloudStack : la VM est-elle démarrée ? Lire sa console.
2. `ssh` sur le nœud (rebond par Odin pour les workers) : `systemctl status kubelet containerd`, `journalctl -u kubelet -b`.
3. Le nœud reste `cordoned` tant que le playbook n'a pas fini : après réparation, `kubectl uncordon <nœud>`.
4. Worker perdu : PostgreSQL continue sur l'autre instance (D-19). Reconstruire le worker, puis supprimer l'instance perdue et son volume (`kubectl -n data delete pvc/asgard-pg-<n> pod/asgard-pg-<n>`) : l'opérateur en recrée une à partir du primaire. `restore.yml` ne sert que si les deux instances sont perdues ([sauvegarde-restauration.md](sauvegarde-restauration.md)).
