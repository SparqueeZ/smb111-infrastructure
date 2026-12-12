# Procédure — Montée de version de Kubernetes (lot 9)

Le cluster est installé par kubeadm en **1.37.2** (décision D-03). Les paquets `kubeadm`, `kubelet`, `kubectl` et `cri-tools` sont figés (`apt-mark hold`). Une montée de version se fait **à la main, dans l'ordre de kubeadm** : control plane d'abord, puis les workers un par un.

Relevé du 12/12/2026 : la dernière version stable est **1.37.4** (`dl.k8s.io/release/stable.txt`). La 1.38 n'est pas publiée. La montée prévue est donc un **correctif** (1.37.2 → 1.37.4). La montée de version mineure (1.37 → 1.38) suit la même procédure, avec les étapes en plus signalées « mineure ».

## Règles à respecter

- **Ne pas monter de version en changeant `kubernetes_version` puis en relançant `03_kubernetes.yml`.** Le rôle installerait kubelet et kubeadm sur les trois nœuds en même temps. Les kubelets seraient alors plus récents que l'apiserver, ce que Kubernetes interdit : un kubelet ne peut pas être plus récent que l'apiserver. La variable se met à jour **à la fin**, pour que le dépôt décrive l'état réel.
- **Une version mineure à la fois** (1.37 → 1.38, jamais 1.37 → 1.39).
- **Odin est le seul control plane** : pendant `kubeadm upgrade apply`, l'API est coupée par moments (redémarrage des pods statiques). L'application, servie par les workers, continue de répondre.

## 1. Préparer

```bash
cd ~/smb111-infrastructure/ansible
ansible-playbook verify.yml          # tout doit être OK
ansible-playbook backup.yml          # base, et instantané etcd, rapatriés et chiffrés
```

Vérifier que la configuration kubeadm publiée dans le cluster contient bien nos réglages, sinon `kubeadm upgrade` les retirerait :

```bash
ssh ubuntu@10.0.50.31 'sudo kubectl --kubeconfig /etc/kubernetes/admin.conf -n kube-system get cm kubeadm-config -o yaml' \
  | grep -E 'authentication-config|bind-address|listen-metrics-urls'
```

Lignes attendues :
- `authentication-config` (OIDC, D-10) ;
- `bind-address` (scheduler et controller-manager) et `listen-metrics-urls` (etcd), qui servent aux métriques du control plane (D-11).

Si l'une manque, relancer `16_oidc_kubernetes.yml` et `21_metriques_control_plane.yml` : ils republient la configuration (`kubeadm init phase upload-config`).

**Mineure seulement :** lire les notes de version (« Urgent Upgrade Notes » et API retirées) et vérifier la compatibilité des composants de D-07 avec la nouvelle version : Calico, cert-manager, Traefik, kube-prometheus-stack.

## 2. Control plane (Odin)

Sur Odin (`ssh ubuntu@10.0.50.31`, puis `sudo -i`) :

```bash
export KUBECONFIG=/etc/kubernetes/admin.conf
VERSION=1.37.4

# Mineure seulement : pointer le dépôt apt sur la nouvelle version mineure.
#   sed -i 's#/v1.37/#/v1.38/#' /etc/apt/sources.list.d/kubernetes.sources

apt-get update
apt-cache madison kubeadm | head -3                    # la version doit apparaître

apt-mark unhold kubeadm
apt-get install -y kubeadm=${VERSION}-1.1
apt-mark hold kubeadm
kubeadm version -o short                               # v1.37.4

kubeadm upgrade plan                                    # lire : versions cibles, etcd, CoreDNS
kubeadm upgrade apply v${VERSION} --yes                 # « SUCCESS! Your cluster was upgraded »
```

Ensuite, le kubelet et kubectl d'Odin :

```bash
kubectl drain odin-cp-01 --ignore-daemonsets --delete-emptydir-data
apt-mark unhold kubelet kubectl
apt-get install -y kubelet=${VERSION}-1.1 kubectl=${VERSION}-1.1
apt-mark hold kubelet kubectl
systemctl daemon-reload && systemctl restart kubelet
kubectl uncordon odin-cp-01
kubectl get nodes                                        # odin-cp-01 en v1.37.4
```

## 3. Workers, un à la fois (Thor puis Tyr)

Pour chaque worker, depuis Odin :

```bash
kubectl drain thor-wk-01 --ignore-daemonsets --delete-emptydir-data --pod-selector='app.kubernetes.io/name!=postgres'
```

Sur le worker (`ssh -J ubuntu@10.0.50.31 ubuntu@10.35.10.11`, puis `sudo -i`) :

```bash
VERSION=1.37.4
# Mineure seulement : même modification du dépôt apt qu'à l'étape 2.
apt-get update
apt-mark unhold kubeadm kubelet kubectl
apt-get install -y kubeadm=${VERSION}-1.1
kubeadm upgrade node
apt-get install -y kubelet=${VERSION}-1.1 kubectl=${VERSION}-1.1
apt-mark hold kubeadm kubelet kubectl
systemctl daemon-reload && systemctl restart kubelet
```

Puis depuis Odin : `kubectl uncordon thor-wk-01`. Attendre qu'Émarge soit de nouveau à 2/2 (`kubectl -n emarge get deploy`) avant de passer à Tyr (10.35.10.12).

PostgreSQL n'est pas évacué, puisque son volume est attaché à Thor (D-05). Il continue de tourner pendant la mise à jour : seul le redémarrage du kubelet le touche, et il ne l'arrête pas.

## 4. Aligner le dépôt

Dans `ansible/group_vars/all/main.yml` : `kubernetes_version: "1.37.4"`. Pour une montée mineure, il faut aussi changer `kubernetes_cri_tools_version` dans `roles/kubernetes/defaults/main.yml` (voir `apt-cache madison cri-tools`).

```bash
ansible-playbook 03_kubernetes.yml --check --diff    # aucun changement attendu : tout est déjà installé
ansible-playbook verify.yml                          # tout OK
kubectl get nodes -o wide                            # trois nœuds Ready, même version
```

Mettre à jour D-03 (version) et D-07 (compatibilité des composants) dans `docs/architecture/decisions.md`, puis commiter.

## Retour arrière

kubeadm ne sait pas redescendre de version. En cas d'échec de `kubeadm upgrade apply`, kubeadm restaure lui-même les manifestes des pods statiques (sauvegardés dans `/etc/kubernetes/tmp/`). Si le cluster est inutilisable :

1. Restaurer l'instantané etcd pris à l'étape 1 sur Odin : `etcdutl snapshot restore`, puis remplacer `/var/lib/etcd` pendant que le pod etcd est arrêté (manifeste retiré de `/etc/kubernetes/manifests/`).
2. Réinstaller les paquets de l'ancienne version (`apt-get install --allow-downgrades kubeadm=1.37.2-1.1 ...`).
3. En dernier recours : reconstruction complète (`terraform apply`, puis `site.yml`), puis `restore.yml` pour les données (procédure [sauvegarde-restauration.md](sauvegarde-restauration.md)).

## Exécution réelle

Facultative au lot 9. Non faite au 12/12/2026 : le cluster reste en 1.37.2.
