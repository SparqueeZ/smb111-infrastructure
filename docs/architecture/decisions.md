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
| D-09 | Keycloak 26.8.2 : manifeste sans chart, une réplique, realm décrit par Ansible | 03/12/2026 | adoptée |
| D-10 | Kubernetes authentifie par Keycloak : AuthenticationConfiguration, préfixe `oidc:`, RBAC par groupe | 03/12/2026 | adoptée |
| D-11 | Supervision : kube-prometheus-stack 94.6.0, métriques du control plane sur l'IP interne | 08/12/2026 | adoptée |
| D-12 | Journaux : Loki monolithique sur volume local-path, Alloy en DaemonSet | 09/12/2026 | adoptée |
| D-13 | Alertes : Alertmanager vers un salon Discord, webhook dans le vault | 09/12/2026 | adoptée |
| D-16 | Sauvegardes : pg_dump par CronJob, instantané etcd par timer, archive chiffrée rapatriée sur le poste | 12/12/2026 | adoptée |
| D-17 | Maintenance et vérifications : un nœud à la fois, contrôle de l'état par playbook | 12/12/2026 | adoptée |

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
| Keycloak | 26.8.2 (image `quay.io/keycloak/keycloak`) | relevé du 03/12/2026 : indépendant de la version de Kubernetes ; manifeste écrit à la main, sans chart (D-09) ; fonctionne |
| kube-apiserver, authentification OIDC | 1.37.2 | `AuthenticationConfiguration` en `apiserver.config.k8s.io/v1` ; fonctionne (D-10) |
| kube-prometheus-stack | chart 94.6.0 (operator v0.95.2, Prometheus 3.16.0) | relevé du 08/12/2026 : contrainte du chart : Kubernetes 1.25 ou plus ; fonctionne, 28 cibles UP (D-11) |
| Loki | chart 7.7.0 (Loki 3.6.11) | relevé du 09/12/2026 : mode monolithique ; fonctionne (D-12) |
| Alloy | chart 1.16.0 (Alloy v1.22.0) | relevé du 09/12/2026 : fonctionne sur les 3 nœuds (D-12) |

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

## D-09 — Keycloak

**Décision.** **Keycloak 26.8.2** tourne avec l'image officielle `quay.io/keycloak/keycloak`, dans le namespace `identity`.
- Déploiement : un manifeste versionné (`kubernetes/keycloak/keycloak.yaml`), appliqué par `ansible/14_keycloak.yml`.
- **Une réplique**, avec un cache local. Base `keycloak` du PostgreSQL de D-05.
- Adresse : `https://auth.asgard.internal`, publiée par Traefik. Le certificat est émis par la racine Asgard.
- Le realm `asgard` est entièrement décrit par Ansible : `ansible/15_realm.yml`, variables dans `group_vars/all/platform.yml`, secrets dans le vault. Aucun export de realm n'est versionné.

**Contenu du realm.**

| Élément | Valeur |
|---|---|
| Groupes | `k8s-admins`, `k8s-lecteurs`, `emarge-gestionnaires`, `emarge-formateurs`, `emarge-apprenants` |
| Clients | `kubernetes` : public, PKCE, retour sur `localhost:8000` et `18000`. `emarge` : public, PKCE, mapper d'audience qui place `emarge` dans `aud` du jeton d'accès (écart E6, corrigé le 08/12/2026). `grafana` : confidentiel, secret dans le vault, prêt pour le lot 8 |
| Groupes dans les jetons | revendication `groups`, noms courts sans `/` |
| Comptes de démonstration | `demo-admin` (k8s-admins, emarge-gestionnaires), `demo-lecteur` (k8s-lecteurs), `demo-gestionnaire`, `demo-formateur`, `demo-apprenant` |
| Politique | mots de passe d'au moins 12 caractères, protection contre la force brute (5 essais), inscription fermée, jetons d'accès de 5 min |
| Journal | connexions et actions d'administration, gardées 30 jours |

**Raisons.**
- Manifeste plutôt que chart : quatre objets suffisent (Deployment, Service, Certificate, IngressRoute). Le manifeste se lit en entier et ne dépend d'aucun dépôt de charts.
- Une seule réplique : PostgreSQL est déjà unique (D-05). Deux répliques demanderaient un cache distribué entre pods, sans vrai gain de disponibilité.
- Realm décrit par Ansible plutôt qu'importé : un export JSON contient des secrets et des identifiants internes. Les modules Ansible rejouent l'état voulu et corrigent les écarts.

**Protection de l'administration.**
- Le compte d'amorçage `admin` (mot de passe dans le vault) sert seulement au premier passage. Il crée le client de service `ansible` du realm master, puis il est **désactivé**. On ne le supprime pas : Keycloak le recréerait au redémarrage.
- Ensuite, les playbooks s'authentifient avec le client `ansible` (client_credentials, secret dans le vault).
- Chaque membre de l'équipe a un compte nominatif dans le realm master, avec le rôle `admin`. Son mot de passe initial est temporaire.

**Constats de mise en œuvre (03/12/2026).**
- Les modules `community.general.keycloak_*` ont quitté community.general (version 14). Ils sont maintenant dans la collection **`middleware_automation.keycloak`** (3.1.3), ajoutée à `requirements.yml`.
- Keycloak 26.8 refuse, sur l'API d'administration, tout jeton sans le scope **`kc-admin-api`** (HTTP 401 « Token is missing the required admin API scope »). `admin-cli` le reçoit d'office, pas un client de service. On l'a donc ajouté aux scopes par défaut du client `ansible`, avec `client_scopes_behavior: idempotent`. Un simple mappeur d'audience ne suffit pas.
- Sur un realm neuf, Keycloak écrit 5 attributs à la première mise à jour, donc le second passage donnait `changed=1`. Ces valeurs sont maintenant déclarées dans le playbook : `changed=0` dès le second passage.

**Vérification.** On a supprimé le namespace `identity` et la base `keycloak`, puis tout reconstruit : état identique en moins de 2 minutes. Capture : [lot6-realm-reproductible.txt](../captures/lot6-realm-reproductible.txt).

**Limites acceptées.**
- Keycloak est un point de défaillance unique pour les **nouvelles** connexions (Kubernetes, Émarge, Grafana). Les jetons déjà émis restent valables jusqu'à leur expiration.
- Pas de serveur de courriel : pas de réinitialisation de mot de passe en libre-service ni de vérification d'adresse.
- Reconstruire le realm remet les mots de passe des administrateurs nominatifs à leur valeur initiale temporaire.

## D-10 — Authentification Kubernetes par Keycloak

**Décision.** kube-apiserver accepte les jetons du realm `asgard` grâce à l'**authentification structurée**.
- Paramètre `--authentication-config`, fichier `AuthenticationConfiguration` v1 dans `/etc/kubernetes/authn/`.
- Émetteur : `https://auth.asgard.internal/realms/asgard`. Audience : le client `kubernetes`.
- Le nom d'utilisateur vient de `preferred_username` et les groupes de `groups`, tous les deux préfixés par **`oidc:`**.

Les droits sont donnés par groupe :

| Groupe Keycloak | Sujet RBAC | ClusterRole |
|---|---|---|
| `k8s-admins` | `oidc:k8s-admins` | `cluster-admin` |
| `k8s-lecteurs` | `oidc:k8s-lecteurs` | `view` |

Sur le poste, `kubectl` obtient le jeton par **kubelogin** (`kubectl oidc-login`, flux d'autorisation avec PKCE). Le kubeconfig est produit par `ansible/17_kubeconfig_oidc.yml` et ne contient aucun secret.

**Raisons.**
- Authentification structurée plutôt que les anciens paramètres `--oidc-*` :
  - l'apiserver relit le fichier à chaud, donc changer l'émetteur ou les règles ne le redémarre pas ;
  - le fichier accepte des règles de validation : un jeton sans `preferred_username` est refusé ;
  - l'autorité de certification est incluse dans le fichier.
- Préfixe `oidc:` : un compte Keycloak nommé `system:admin`, ou un groupe `system:masters`, ne peut pas se faire passer pour une identité interne du cluster.
- Droits donnés par groupe, jamais par personne : on ajoute ou on retire un membre dans Keycloak, sans toucher au cluster.

**Application sur un control plane unique.** Une erreur dans le manifeste de l'apiserver coupe l'API. `ansible/16_oidc_kubernetes.yml` procède donc ainsi :
1. Valider la configuration kubeadm. Avant l'application, le manifeste régénéré à blanc (`--dry-run`) a été comparé à l'actuel : 3 lignes seulement changent (paramètre, volume, point de montage).
2. Sauvegarder le manifeste hors de `manifests/`.
3. Régénérer le manifeste avec `kubeadm init phase control-plane apiserver`.
4. Attendre `/readyz` **et** la présence du paramètre sur le pod miroir. En cas d'échec, restaurer l'ancien manifeste et s'arrêter.
5. Publier la configuration dans le ConfigMap `kubeadm-config`. Sans cela, la montée de version du lot 9 retirerait le paramètre.

Application du 03/12/2026 : API indisponible environ 55 secondes, pas de retour arrière.

**Vérification.** Capture : [lot6-exg-gen-05-separation-roles.txt](../captures/lot6-exg-gen-05-separation-roles.txt).
- `demo-lecteur` liste les pods, mais reçoit `Forbidden` s'il veut supprimer un pod ou lire les nœuds.
- `demo-admin` a tous les droits.
- Un jeton forgé est refusé (`Unauthorized`).

Après la reconstruction du realm, qui change la clé de signature, l'apiserver a accepté les nouveaux jetons sans intervention : il relit les clés publiques de Keycloak.

**Conséquences.**
- Le kubeconfig d'administration du lot 4 (`07_kubeconfig.yml`, certificat client `kubernetes-admin`) devient le **compte de secours**, à utiliser si Keycloak est indisponible. Il ne sert plus à l'usage courant.
- Odin fait confiance à la racine Asgard dans son magasin système (`14_keycloak.yml`) : les modules Ansible et le script de vérification s'exécutent depuis Odin.
- `04_control_plane.yml` dépose aussi la configuration d'authentification : un cluster recréé démarre directement avec OIDC.

**À vérifier au lot 10.** Lors d'une reconstruction complète, l'apiserver démarre avant Keycloak. Il doit démarrer quand même, puis accepter les jetons dès que Keycloak répond. Ce cas n'a pas été testé.

## D-11 — Supervision

**Décision.** **kube-prometheus-stack**, chart 94.6.0, release `kps` dans le namespace `monitoring`, déployé par `ansible/22_monitoring.yml`. Valeurs : `kubernetes/monitoring/kube-prometheus-stack-values.yaml`.
- Prometheus : volume local-path de 10 Gi, rétention 7 jours ou 8 Go.
- Alertmanager et Grafana sans volume : les tableaux de bord viennent du chart et de ConfigMaps versionnés, les comptes de Keycloak.
- Grafana est publié à `https://grafana.asgard.internal` par Traefik, avec un certificat de la racine Asgard. NetworkPolicy `traefik-vers-grafana`.
- Prometheus prend les ServiceMonitor et les règles de tous les namespaces, pas seulement ceux du chart.

**Métriques du control plane.** kubeadm limite à `127.0.0.1` les métriques du scheduler, du controller-manager, d'etcd et de kube-proxy : Prometheus ne peut pas les lire. `kubeadm-config.yaml.j2` les ouvre :

| Composant | Port | Adresse | Protection |
|---|---|---|---|
| kube-scheduler | 10259 | IP interne d'Odin | HTTPS, `/metrics` sous RBAC |
| kube-controller-manager | 10257 | IP interne d'Odin | HTTPS, `/metrics` sous RBAC |
| etcd | 2381 | `127.0.0.1` (sonde) et IP interne d'Odin | HTTP, métriques seulement, aucune donnée du cluster |
| kube-proxy | 10249 | toutes les adresses de chaque nœud | HTTP, métriques seulement |

Ces ports ne sont pas joignables depuis l'extérieur : l'ACL Heimdall (D-08) ne les ouvre pas.

**Application sur le cluster existant.** `ansible/21_metriques_control_plane.yml` régénère un à un les pods statiques avec `kubeadm init phase`, selon la méthode de D-10 : sauvegarde du manifeste, attente du paramètre sur le pod miroir, restauration en cas d'échec. Il réécrit ensuite la configuration de kube-proxy et le redémarre. etcd passe en dernier, car son redémarrage interrompt l'API. Application du 08/12/2026 : environ 45 secondes d'attente pour etcd, pas de retour arrière ; scheduler et controller-manager ont redémarré une fois de plus, faute d'élection de leader pendant la coupure d'etcd. Relance : aucun changement.

**Webhooks d'admission de l'operator désactivés.** L'API server les appellerait depuis le réseau du nœud, ce que refuse le refus entrant par défaut du namespace `monitoring` (lot 7). Conséquence : une PrometheusRule mal écrite n'est pas refusée à la création, elle apparaît en erreur dans Prometheus.

**Grafana (§9.2).**
- Connexion par Keycloak : client `grafana` du realm `asgard`, flux code avec PKCE. Le secret du client vient du vault (Secret `grafana-oidc`). Grafana vérifie le certificat de Keycloak avec la racine Asgard (ConfigMap `asgard-root-ca`).
- Rôles : un membre de `k8s-admins` devient Admin, tout autre compte du realm devient Viewer (`role_attribute_strict`). La MFA de Keycloak s'applique comme pour les autres applications.
- Le compte `admin` local reste un accès de secours, si Keycloak est indisponible, comme le kubeconfig d'administration (lot 6). Son mot de passe est dans le vault.
- La déconnexion de Grafana ferme aussi la session Keycloak.
- Tableau de bord des exigences (EXG FCT 02) : `kubernetes/monitoring/dashboards/asgard-exigences.json`, publié en ConfigMap et chargé par Grafana. Il réunit sur un écran l'état des nœuds, l'état de l'API, le CPU, la mémoire et l'état des pods. Il n'est pas modifiable depuis l'interface : on modifie le JSON dans le dépôt.
- Contrôle : `22_monitoring.yml` se connecte par Keycloak avec `demo-lecteur`, `demo-apprenant` et `demo-admin` (`scripts/verifier-grafana.py`). Il vérifie le rôle obtenu et tente d'enregistrer un tableau de bord : refusé (403) pour un Viewer, accepté pour un Admin. Capture : [lot8-grafana.txt](../captures/lot8-grafana.txt) et [lot8-grafana-exigences.png](../captures/lot8-grafana-exigences.png).

**Vérification.** Capture : [lot8-cibles-prometheus.txt](../captures/lot8-cibles-prometheus.txt). 28 cibles actives, toutes UP : apiserver, etcd, scheduler, controller-manager, kube-proxy, kubelet et cAdvisor des 3 nœuds, node-exporter, CoreDNS, kube-state-metrics et les composants de la stack. Seule alerte active : `Watchdog`, qui tire en permanence pour prouver que la chaîne d'alerte fonctionne. `22_monitoring.yml` refait ce contrôle à chaque exécution.

**Limites.**
- Les données de Prometheus sont liées au worker qui porte le volume (local-path).
- Les métriques d'Émarge (`emarge_*`) et de Keycloak ne sont pas encore collectées : il faut des ServiceMonitor, prévus avec les alertes (EXG FCT 04).
- Grafana garde son dernier rôle Keycloak jusqu'à la connexion suivante : retirer quelqu'un de `k8s-admins` ne lui retire Admin qu'à sa reconnexion.

## D-12 — Journaux

**Décision.** Journaux des pods centralisés dans **Loki**, collectés par **Alloy**. Les deux sont dans le namespace `monitoring`, déployés par `ansible/23_journaux.yml`.
- Loki : chart 7.7.0, mode monolithique (un seul pod, `loki-0`), volume local-path de 10 Gi, rétention 7 jours comme Prometheus. Valeurs : `kubernetes/monitoring/loki-values.yaml`.
- Alloy : chart 1.16.0, un pod par nœud, control plane compris. Chaque pod lit les fichiers `/var/log/pods` de son nœud, ajoute des étiquettes et envoie à Loki. Configuration : `kubernetes/monitoring/alloy/config.alloy`.
- Étiquettes : `namespace`, `pod`, `container`, `node`, `app`. Loki n'indexe que les étiquettes : on les garde peu nombreuses et stables, le texte se filtre à la requête (`|= "ERROR"`).
- Grafana interroge Loki par la source de données `Loki` (uid `loki`), déclarée dans les valeurs de kube-prometheus-stack.
- Prometheus collecte les métriques de Loki et d'Alloy (ServiceMonitor).
- Réseau : Alloy vers Loki et Grafana vers Loki restent dans le namespace `monitoring`, déjà autorisés par `depuis-monitoring`. Aucune règle ajoutée.

**Pourquoi le mode monolithique.** Le chart vise par défaut un Loki distribué : stockage objet S3, passerelle nginx, caches memcached, plus de dix pods. Pour 3 VM et quelques Mo de journaux par jour, un seul pod suffit. Limite : pas de haute disponibilité, comme Prometheus.

**Pourquoi Alloy.** Promtail, l'ancien collecteur de Loki, est abandonné par Grafana Labs ; Alloy le remplace. La collecte par fichiers sur le nœud ne charge pas l'API server, contrairement à la lecture des journaux par l'API (`kubectl logs`).

**Problèmes rencontrés au premier démarrage (09/12/2026).**
- Au démarrage, chaque Alloy relit tout l'historique de son nœud, jusqu'à fin novembre. Loki refusait les lignes de plus de 7 jours (400) et dépassait son débit de 4 Mo/s (429). Alloy abandonnait alors des lots entiers, lignes valides comprises : les journaux d'un pod d'Émarge manquaient. Corrections :
  - Alloy jette lui-même les lignes plus vieilles que la rétention (`stage.drop`) ;
  - le débit de Loki passe à 16 Mo/s, avec des pointes à 32 Mo/s ;
  - Alloy garde ses positions de lecture sur le nœud (`/var/lib/alloy`) : un pod redémarré reprend où il s'était arrêté, sans tout relire ni créer de doublons.
- Une fois corrigé, Loki et les positions d'Alloy ont été remis à zéro (7 minutes de données, toutes encore sur les nœuds), puis tout a été recollecté.

**Vérification.** `23_journaux.yml` demande à Loki le nombre de lignes par pod du namespace `emarge` sur 24 h. Il exige que chaque pod en service d'Émarge, donc les deux répliques de l'API et du web, y figure. Il vérifie aussi que Grafana joint Loki. Capture : [lot8-journaux.txt](../captures/lot8-journaux.txt).

**Limites.**
- Les journaux sont liés au worker qui porte le volume (local-path), comme les données de Prometheus.
- Au premier démarrage, les lignes de plus de 3 h relues par Alloy restent invisibles jusqu'à ce que Loki les écrive sur le volume, au plus 30 minutes. Loki ne cherche en mémoire que les 3 dernières heures. En service, les lignes sont visibles en quelques secondes.
- Les lignes plus vieilles que 7 jours ne sont pas reprises.
- Pas d'alerte sur le contenu des journaux : les alertes viennent de Prometheus (EXG FCT 04).

## D-13 — Alertes

**Décision.** Prometheus évalue les règles d'alerte. **Alertmanager** (kube-prometheus-stack) reçoit les alertes actives et les publie dans le salon `#asgard-supervision` d'un serveur Discord dédié au projet, par un **webhook**. Le SMTP sortant est bloqué par le lab : pas de courriel.

**Secret.** L'URL du webhook suffit pour écrire dans le salon, sans compte. Elle est rangée ainsi :
- dans le vault, sous `vault_discord_webhook_url` ;
- dans le Secret `monitoring/alertmanager-discord`, créé par `12_secrets.yml` ;
- montée en fichier dans le pod d'Alertmanager (`webhook_url_file`). Elle n'apparaît ni dans la configuration générée, ni dans git.

En cas de fuite : supprimer le webhook dans Discord, en créer un autre, mettre à jour le vault, puis relancer `12_secrets.yml` et `22_monitoring.yml`.

**Routage** (`kubernetes/monitoring/alertmanager-config.yaml`) :
- alertes `warning` et `critical` : vers Discord, regroupées par nom d'alerte et namespace. Premier envoi après 30 s (`group_wait`), mises à jour du groupe toutes les 5 min au plus (`group_interval`), rappel toutes les 4 h si rien ne change. Le retour à la normale est publié (« RÉSOLU ») ;
- `Watchdog`, toujours active pour prouver que la chaîne fonctionne, et les alertes `info` : non publiées, pour ne pas noyer le salon ;
- une alerte `critical` masque l'alerte `warning` de même nom sur la même cible (règles d'inhibition du chart).

Ce fichier est lu tel quel par le playbook. Les modèles de message d'Alertmanager utilisent `{{ }}`, comme Jinja : passés par le moteur de gabarits d'Ansible, ils seraient interprétés.

**Test.** `ansible-playbook 22_monitoring.yml --tags test-discord` envoie à Alertmanager une alerte `TestCanalDiscord` de 2 minutes. Le playbook vérifie ensuite que le compteur d'envois Discord augmente, sans échec. Il ne s'exécute jamais lors d'un passage normal.
- Premiers essais, corrigés : envoyée avec seulement une heure de fin, l'alerte prenait cette heure comme heure de début. Le message affichait alors la même heure de début et de fin, et l'alerte se résolvait aussitôt. Le test envoie maintenant les deux heures, calculées par Odin au moment de l'envoi.
- Deux tests à moins de 5 minutes d'intervalle tombent dans le même groupe : le second message attend la fin du `group_interval`.

**Vérification.** Capture texte : [lot8-discord.txt](../captures/lot8-discord.txt). Capture du salon : [lot8-discord.png](../captures/lot8-discord.png).

**Limites.**
- Alertmanager est sans volume : un redémarrage perd les silences et l'état des notifications. Une alerte encore active est alors republiée.
- Les heures des messages sont en UTC.
- Si Discord ou la sortie HTTPS du lab est indisponible, les notifications échouent (`alertmanager_notifications_failed_total`). Les alertes restent visibles dans Alertmanager et Grafana.

## D-16 — Sauvegardes

**Décision.** Trois niveaux, mis en place par `ansible/26_sauvegardes.yml` et `ansible/backup.yml`. Procédure : [sauvegarde-restauration.md](../procedures/sauvegarde-restauration.md).
- **Bases PostgreSQL** : CronJob `data/postgres-sauvegarde` à 02:30 (Europe/Paris). `pg_dump -Fc` de `emarge` et `keycloak`, plus les rôles sans mot de passe, sur le volume `data/mimir` (5 Gi). Chaque sauvegarde est contrôlée (`pg_restore --list` doit trouver des tables) et accompagnée de ses empreintes SHA-256. Rétention 7 jours.
- **etcd** : timer systemd sur Odin à 02:45, `etcdctl snapshot save`, puis `etcdutl snapshot status` pour contrôler le fichier. Binaires etcd v3.7.0 (même version que le pod etcd), téléchargés avec leur empreinte. Rétention 7 jours dans `/var/backups/etcd`.
- **Hors du cluster** : `backup.yml` réunit les deux dans une archive chiffrée (gpg, AES-256), copiée dans `~/sauvegardes-asgard/` sur le poste de contrôle et vérifiée par déchiffrement. 14 archives gardées.

**Alertes** (`kubernetes/monitoring/alertes-sauvegardes.yaml`) : pas de sauvegarde réussie depuis 26 h, ou dernière exécution en échec. Publiées sur Discord (D-13).

**Restauration** : `restore.yml` restaure une base (`emarge` ou `keycloak`) depuis une archive. Les empreintes sont contrôlées avant toute suppression. L'application est arrêtée pendant la restauration, puis redémarrée même en cas d'échec. La restauration se fait en une seule transaction (tout ou rien).

**Alternatives.**

| Solution | Avis |
|---|---|
| Velero | Écartée : sauvegarde des ressources Kubernetes, déjà décrites dans git, et des volumes par un stockage objet que nous n'avons pas |
| pgBackRest, WAL archiving | Écartée pour ce lot : perte de données ramenée à quelques minutes, mais un dépôt de sauvegarde et un outil de plus. À envisager avec CloudNativePG (D-05) |
| CronJob avec envoi vers un stockage externe | Écartée : le lab ne fournit pas de stockage objet ; le poste de contrôle est le seul emplacement hors du tier |

**Raisons.** `pg_dump` est l'outil standard de PostgreSQL, il donne des fichiers portables d'une version à l'autre et se vérifie facilement. Le chiffrement par gpg avec une phrase de passe rangée dans le vault ne demande aucune clé de plus à gérer.

**Vérification.** `26_sauvegardes.yml --tags check` le 12/12/2026 : `emarge.dump` de 1,1 Mo, `keycloak.dump` de 0,3 Mo, instantané etcd de 31 Mo (997 clés). `backup.yml` : archive de 32 Mo en 54 s, vérifiée sur le poste. Test de restauration (EXG TEC 02), répétition du 12/12/2026 avec `scripts/test-restauration.sh` : émargement témoin créé, sauvegarde (63 s), base `emarge` supprimée, restauration (13 s, 9 tables), témoin retrouvé. **Base indisponible 14 s.** Capture : [lot9-exg-tec-02-restauration.txt](../captures/lot9-exg-tec-02-restauration.txt).

**Limites.**
- **Perte de données jusqu'à 24 h** (D-05), sauf `backup.yml` lancé juste avant une intervention.
- Les sauvegardes du cluster sont sur le même worker que PostgreSQL (Thor, local-path) : la perte de Thor les emporte. Seule l'archive rapatriée y survit, et seulement si `backup.yml` a été lancé récemment : **la copie hors cluster n'est pas automatique**, elle dépend du poste de contrôle.
- Sauvegardes du cluster et instantanés etcd non chiffrés sur disque (voir [rgpd-journalisation.md](rgpd-journalisation.md)). L'instantané etcd contient les Secrets Kubernetes : seul root sur Odin le lit.
- Sans le mot de passe du vault, les archives sont illisibles.

## D-17 — Maintenance et vérifications

**Décision.** Deux playbooks. Procédure : [maintenance.md](../procedures/maintenance.md).
- **`verify.yml`** : contrôle de l'état sans rien modifier. Nœuds, pods, certificats (cert-manager et kubeadm), RBAC, ports ouverts et fermés vus depuis le poste, DNS, Émarge, âge des sauvegardes, résidus. Il écrit un rapport Markdown et échoue si un contrôle est KO.
- **`maintenance.yml`** : mises à jour système (`apt upgrade` en mode `safe`), puis drain, redémarrage si nécessaire et uncordon. **Un nœud à la fois**, workers d'abord, Odin en dernier, avec contrôle de l'état avant chaque nœud. Les paquets Kubernetes restent figés : leur montée suit [upgrade-kubernetes.md](../procedures/upgrade-kubernetes.md).

**Choix de conception.**
- Deux plays séparés (workers, puis control plane) plutôt qu'un ordre implicite : Odin est le premier de l'inventaire et serait sinon traité en premier.
- PostgreSQL est exclu du drain (`--pod-selector`) : son volume est lié à Thor, l'évacuer le laisserait en attente sans pouvoir démarrer ailleurs.
- Pas de `rollout restart` pour rééquilibrer Émarge après un redémarrage : avec l'anti-affinité obligatoire (une réplique par worker) et deux workers, le pod supplémentaire créé par le rollout ne trouverait aucune place, et le rollout resterait bloqué.

**Vérification.** `verify.yml` le 12/12/2026 : 14 contrôles sur 14 OK, avant comme après la maintenance.

`maintenance.yml` le 12/12/2026, de 21:46 à 21:53 : paquets mis à jour et redémarrage des trois nœuds (noyau 6.8.0-155), sans erreur. La sonde (une requête par seconde sur la page et l'API, depuis le poste) a compté 290 passages, dont 55 en échec :

| Moment | Durée | Ce que voit l'utilisateur | Cause |
|---|---|---|---|
| Redémarrage de Thor | 21:47:07 → 21:47:26 | 4 requêtes sans réponse (3 s d'attente), réparties | le répartiteur envoie encore des requêtes à Thor arrêté |
| Redémarrage de Thor | 21:47:37 → 21:48:28 (**51 s**) | page servie, **API en 503** | PostgreSQL arrêté (Thor) : les pods de l'API ne sont plus prêts |
| Redémarrage de Tyr | 21:49:25 → 21:49:50 | 4 requêtes sans réponse, réparties | répartiteur sans contrôle de santé |
| Redémarrage d'Odin | 21:51:51 → 21:52:10 | 4 requêtes sans réponse | très probablement le DNS interne (dnsmasq sur Odin, D-06) : la sonde ne résout plus `emarge.asgard.internal`. Le répartiteur n'envoie rien à Odin |

Soit environ 1 min 30 de service dégradé sur 7 min de maintenance, dont 51 s sans API. Capture : [lot9-exg-fct-05-maintenance.txt](../captures/lot9-exg-fct-05-maintenance.txt).

**Limites.**
- **Redémarrage de Thor = coupure** d'Émarge et de Keycloak pendant 1 à 2 min (PostgreSQL unique, D-05).
- **Redémarrage d'Odin = API Kubernetes et DNS interne coupés** pendant 1 à 2 min (control plane unique, dnsmasq sur Odin). L'application reste servie, mais un poste qui doit résoudre le nom à ce moment-là échoue.
- **Le répartiteur de charge CloudStack n'a pas de contrôle de santé** : il envoie des requêtes à un worker en cours de redémarrage, qui échouent. La coupure vue par les utilisateurs peut donc dépasser celle de PostgreSQL.
- Le playbook ne planifie rien : il est lancé à la main, en dehors des heures de cours.
