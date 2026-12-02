# Registre des décisions d'architecture

Projet SMB111 — Émarge. Chaque décision est datée, justifiée et reliée à la tâche qui l'a produite. Une décision remplacée n'est pas effacée : elle passe au statut « remplacée par D-xx ».

| # | Décision | Date | Statut |
|---|---|---|---|
| D-01 | Structure du projet Ansible : celle du cours | 10/11/2026 | adoptée |
| D-02 | Poste de contrôle Ansible : WSL2 Ubuntu 24.04 | 10/11/2026 | adoptée |
| D-03 | Kubernetes 1.37 (v1.37.2), runtime containerd 2.2 | 10/11/2026 | adoptée |
| D-04 | CNI : Calico v3.33.0, VXLAN, BGP désactivé, MTU des pods 1400 | 11/11/2026 | adoptée |
| D-05 | PostgreSQL : StatefulSet unique, volume local-path, sauvegardes pg_dump | 01/12/2026 | adoptée |
| D-06 | DNS interne : dnsmasq sur Odin, zone `asgard.internal` | 01/12/2026 | adoptée |
| D-07 | Versions des composants de plateforme et compatibilité Kubernetes 1.37 | 01/12/2026 | adoptée |
| D-08 | ACL Heimdall : entrées et sorties du tier limitées, une plage par règle | 02/12/2026 | adoptée |

## D-01 — Structure du projet Ansible

**Décision.** On garde la structure du TP Ansible du cours : `ansible.cfg`, `inventory/hosts`, `group_vars/`, `host_vars/`, `files/`, `templates/` et les playbooks à la racine de `ansible/`. Les rôles sont autorisés dans `roles/`.

**Raisons.** Le correcteur retrouve une arborescence connue. Les rôles (`common`, `containerd`, `kubernetes`) évitent des playbooks monolithiques et se réutilisent d'un lot à l'autre.

**Conséquences.** `group_vars/all/` est un répertoire (`main.yml` en clair, `vault.yml` chiffré). Les playbooks sont numérotés (`01_base.yml`, `02_containerd.yml`, `03_kubernetes.yml`) et `site.yml` les enchaîne.

## D-02 — Poste de contrôle Ansible

**Décision.** Ansible tourne dans WSL2 (Ubuntu 24.04) sur le poste Windows. Terraform reste sous PowerShell.

**Raisons.** Ansible ne s'exécute pas nativement sous Windows. Terraform dispose d'un binaire Windows et y garde son état.

**Conséquences.**
- Le dépôt est cloné dans le système de fichiers Linux (`~/smb111-infrastructure`). Sous `/mnt/c`, les répertoires sont accessibles en écriture à tous et Ansible ignore `ansible.cfg`.
- La clé SSH est chargée dans un agent (`SSH_AUTH_SOCK=~/.ssh/agent.sock`) : elle est protégée par une phrase de passe.

## D-03 — Version de Kubernetes et du runtime

**Décision.** Kubernetes **1.37**, version exacte **1.37.2** (paquets `1.37.2-1.1` du dépôt `pkgs.k8s.io/core:/stable:/v1.37`), figés par `apt-mark hold`. Runtime : **containerd 2.2.1**, paquet Ubuntu de `noble-updates`, pilote de cgroup systemd.

Valeurs inscrites dans `ansible/group_vars/all/main.yml` (`kubernetes_version`) et `ansible/roles/containerd/defaults/main.yml`.

**Relevé du 10/11/2026.**

| Source | Constat |
|---|---|
| `dl.k8s.io/release/stable.txt` | v1.37.2, dernière version stable ; 1.38 n'est pas publiée |
| `dl.k8s.io/release/stable-1.36.txt` | v1.36.6 |
| Dépôt `pkgs.k8s.io` v1.37 | kubeadm, kubelet, kubectl 1.37.0 à 1.37.2 (`-1.1`) |
| Calico v3.33.0 (01/10/2026), page *System requirements* | testé avec Kubernetes 1.35, 1.36 et 1.37 |
| Ubuntu 24.04 `noble-updates` | containerd 2.2.1 |

**Raisons.**
- 1.37 est la dernière version mineure stable. Elle reste maintenue jusqu'à la fin du projet (janvier 2027) et au-delà. Une montée de version mineure pendant le projet n'est donc pas nécessaire.
- Le CNI retenu (Calico VXLAN, voir architecture-cible §6) est testé sur 1.37 depuis la v3.33. La 1.37 ne bloque donc pas le lot 4.
- containerd 2.x : la documentation Kubernetes (*Container Runtimes*) annonce qu'à partir de 1.38, les containerd 1.x ne fonctionneront plus avec le kubelet, faute de gérer l'appel CRI `RuntimeConfig`. Partir en 2.x évite de changer de runtime à la prochaine montée de version. Le paquet Ubuntu fournit containerd 2.2. Il suit les correctifs de sécurité d'Ubuntu, sans ajouter le dépôt Docker.
- La version exacte est figée et `unattended-upgrades` exclut les paquets Kubernetes. Les trois nœuds restent ainsi alignés. Une montée de version se fait par la procédure du lot 9.

**Alternative écartée.** 1.36.6 : plus éprouvée, mais sa fin de support arrive plus tôt. Elle n'apporte rien en compatibilité, puisque Calico 3.33 couvre les deux versions.

**À vérifier au lot 5.** La compatibilité des charts Helm (Traefik, cert-manager, kube-prometheus-stack, Keycloak) avec 1.37, au moment de leur déploiement.

**Conséquence pour le poste.** `kubectl` et `kubelogin` du poste suivent la même version mineure, à ±1 près.

## D-04 — CNI

**Décision.** **Calico v3.33.0**, installé par l'opérateur Tigera. Encapsulation **VXLAN** sur tout le trafic entre pods, **BGP désactivé**, pool `10.244.0.0/16`, **MTU des pods 1400**.

Valeurs inscrites dans `ansible/group_vars/all/main.yml` (`calico_version`, `k8s_pod_mtu`, `k8s_pod_subnet`) et appliquées par `ansible/04_control_plane.yml` (`templates/calico-installation.yaml.j2`).

**Critères.**

| Critère | Calico VXLAN | Cilium | Flannel |
|---|---|---|---|
| NetworkPolicies (lot 7, tests de sécurité du lot 10) | oui, standard Kubernetes et politiques Calico | oui, jusqu'à la couche 7 | **non** |
| Compatibilité avec le VPC CloudStack | VXLAN : seules les IP des nœuds circulent sur le tier | VXLAN possible aussi | VXLAN |
| Simplicité d'exploitation | un opérateur, une ressource `Installation` | eBPF, plus de réglages et d'outils à maîtriser | la plus simple |
| Compatibilité Kubernetes 1.37 | testée depuis la v3.33 (relevé D-03) | non relevée | non relevée |
| Consommation sur 3 nœuds | modérée | plus élevée (agent, opérateur, Hubble si activé) | faible |

**Raisons.**
- Le routeur du VPC ne connaît pas le réseau des pods et le lab n'offre pas de BGP : le routage direct est exclu. Avec VXLAN, les paquets échangés entre nœuds portent les adresses `10.35.10.0/24`.
- Les NetworkPolicies sont exigées pour cloisonner Émarge, PostgreSQL et Keycloak : Flannel est écarté.
- Cilium apporte l'observabilité et le filtrage de couche 7, non demandés par le sujet, au prix d'une prise en main plus longue.
- MTU : les interfaces du tier sont à 1450 (mesuré au lot 2). L'en-tête VXLAN prend 50 octets, d'où 1400 pour les pods. Sans ce réglage, les réponses de grande taille seraient fragmentées ou perdues.

**Conséquences.**
- Le trafic VXLAN (UDP 4789) doit rester autorisé entre les nœuds du tier : à conserver dans l'ACL Heimdall (lot 5).
- `natOutgoing` activé : les pods sortent vers Internet avec l'adresse du nœud.
- Le test de fumée réseau du lot 4 valide le MTU avec une réponse de plus de 1500 octets.

## D-05 — PostgreSQL

**Décision.** Un **StatefulSet PostgreSQL unique** dans le namespace `data`, sur un volume `local-path`, partagé par Émarge et Keycloak : une base et un compte par application, mots de passe distincts issus d'Ansible Vault. Sauvegardes logiques quotidiennes par `pg_dump` (lot 9). Décision validée par Baptiste.

**Alternatives.**

| Solution | Avis |
|---|---|
| CloudNativePG, deux instances | Option conservée si le temps le permet : bascule automatique, mais un opérateur de plus à exploiter |
| Longhorn | Écartée : complexité du stockage répliqué sur deux workers |
| Garage (stockage objet) | Écartée : complexité, sans besoin identifié |

**Raisons.** Le planning laisse peu de temps (lots 5 à 7 dus du 11 au 16 décembre) et la persistance se démontre avec un seul pod.

**Limites acceptées.**
- **Point de défaillance unique** : la panne du pod coupe Émarge et Keycloak le temps de sa recréation.
- **Volume lié à un nœud** : si ce worker est perdu, le pod ne peut pas démarrer ailleurs. Il faut restaurer la dernière sauvegarde.
- **Perte de données possible jusqu'à 24 h** (intervalle des sauvegardes quotidiennes).
- **`reclaimPolicy: Delete`** : supprimer le PVC supprime les données.
- La bascule en moins de 60 s sans perte, prévue dans les documents d'octobre, n'est pas fournie par cette architecture.

## D-06 — DNS interne

**Décision.** **dnsmasq sur Odin** (10.35.10.10) sert la zone `asgard.internal`, publiée en 53/udp sur l'IP d'administration. Les noms `emarge`, `auth` et `grafana` pointent vers l'IP applicative.

**Contexte.** La demande d'une zone à l'administrateur du lab, prévue en premier, **n'a pas été faite**. Elle ferait dépendre le planning d'une réponse extérieure. Si une zone est fournie plus tard, la bascule se limite aux enregistrements et à la configuration des postes.

**Raisons.** Solution entièrement gérée par Ansible, sans dépendance extérieure.

**Limites acceptées.**
- Odin devient un point de défaillance unique pour la résolution de la zone.
- Le port 53/udp n'est joignable qu'à travers le VPN, y compris en soutenance (constat du lot 2).
- Chaque poste a besoin d'une règle NRPT pour `.asgard.internal` (tâche dédiée).

## D-07 — Composants de plateforme et compatibilité Kubernetes 1.37

Vérification prévue par D-03, au fur et à mesure des déploiements.

| Composant | Version | Constat du 01/12/2026 |
|---|---|---|
| Traefik | chart 42.4.3 (v3.7.20) | contrainte du chart : Kubernetes 1.30 ou plus ; fonctionne |
| cert-manager | v1.21.3 | page de support : Kubernetes **1.33 à 1.36** ; la 1.37 n'y figure pas. Fonctionne (chaîne et certificats émis). La 1.22 est en alpha |
| local-path-provisioner | v0.0.37 | fonctionne |
| PostgreSQL | 18.7 | indépendant de la version de Kubernetes |
| kube-prometheus-stack, Keycloak | | à relever au déploiement (lots 6 et 8) |

**Décision.** Garder Kubernetes 1.37 et cert-manager 1.21.3. Revoir cert-manager à la publication de la 1.22.

**Alternative écartée.** Traefik chart 43.0.0 (v3.8.0), publié le 24/11/2026 : version trop récente.

## D-08 — ACL Heimdall

**Décision.** L'ACL `default_allow` du lab est remplacée par une ACL propre au tier, gérée par Terraform : entrées limitées au VPN et au réseau de l'école, API Kubernetes et DNS au VPN seul, sorties limitées à HTTP, HTTPS, NTP et au DNS du lab. Détail : [architecture-cible.md](architecture-cible.md) §7.

**Constats qui ont fixé les règles.**
- Les sources vues par les nœuds sont les vraies adresses des postes (100.126.x.x par le VPN, 10.0.40.x depuis l'école) : NetBird ne les masque pas.
- Le routeur CloudStack 4.22.1.1 compte une ligne par règle pour placer la suivante, alors qu'une règle à plusieurs plages en produit plusieurs (`CsNetfilter.py`). Un premier essai, le 02/12/2026 vers minuit, a placé le refus d'entrée avant l'autorisation SSH du VPN : connexions nouvelles coupées, retour arrière en deux minutes. Règle retenue : une plage par règle, pas de refus explicite en entrée.

**Vérification du 02/12/2026 (17:49).**

| Contrôle | Résultat |
|---|---|
| Depuis le VPN | 22 et 6443 (administration), 80 et 443 (application), 53/udp répondent ; 2379, 5432, 8080, 9100, 10250, 30000 fermés |
| Nœuds | apt, NTP, DNS du lab, registre `registry.k8s.io` : OK |
| Pods | résolution interne et publique, tirage d'image, HTTPS vers `emarge.asgard.internal` : OK |
| Témoin | Odin vers 10.0.50.31:22, ouvert avant, refusé après : l'ACL filtre bien |

**Limites.**
- Le scan de ports seul ne prouve rien : seuls les ports redirigés répondaient déjà, et le lab bloque lui-même plusieurs sorties (22, 53 et 853 vers Internet).
- Non vérifié : le filtrage par source de 80 et 443. Le load balancer tourne sur le routeur et l'ACL pourrait ne pas s'y appliquer. Aucun poste hors des plages autorisées n'a pu tester.
- L'accès depuis le réseau de l'école (10.0.40.0/23) n'a pas été retesté après l'attachement.
