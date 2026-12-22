# Procédure — Sauvegarde et restauration (lot 9)

Décisions : D-16, et D-19 pour PostgreSQL en deux instances. Playbooks : `26_sauvegardes.yml` (mise en place), `backup.yml` (sauvegarde complète rapatriée), `restore.yml` (restauration d'une base).

## Ce qui est sauvegardé

| Quoi | Comment | Quand | Où | Rétention |
|---|---|---|---|---|
| Bases `emarge` et `keycloak` | CronJob `data/postgres-sauvegarde` : `pg_dump -Fc` par base, plus les rôles (`pg_dumpall --globals-only`, sans mot de passe) | 02:30 chaque nuit (Europe/Paris) | volume `data/mimir` (5 Gi, local-path) | 7 jours |
| etcd (état du cluster) | timer systemd `etcd-instantane.timer` sur Odin : `etcdctl snapshot save` | 02:45 chaque nuit | `/var/backups/etcd` sur Odin | 7 jours |
| Les deux, hors du cluster | `backup.yml` : archive chiffrée (gpg AES-256) copiée sur le poste de contrôle | à la demande | `~/sauvegardes-asgard/` | 14 archives |

Les copies du cluster (volume `mimir`, `/var/backups/etcd`) protègent d'une erreur humaine, une table vidée par exemple. Elles ne protègent pas de la perte d'une VM : seule l'archive rapatriée y survit.

Ce qui n'est **pas** sauvegardé, car tout se reconstruit depuis git :
- les manifestes, les valeurs des charts, le realm Keycloak (`15_realm.yml`) ;
- les métriques Prometheus et les journaux Loki (7 jours, perte acceptée) ;
- les volumes des nœuds eux-mêmes.

Les secrets sont dans `ansible/group_vars/all/vault.yml`, chiffré dans git. La phrase de passe des archives y est aussi, sous `vault_sauvegarde_passphrase`. **Sans le mot de passe du vault, les archives sont illisibles** : il doit être conservé hors du poste (gestionnaire de mots de passe de l'équipe).

La seconde instance de PostgreSQL (D-19) n'est **pas** une sauvegarde : elle recopie tout, y compris une suppression par erreur.

La sauvegarde lit la base par l'adresse `postgres_hote` (`group_vars/all/platform.yml`), la même que les applications, avec le compte de chaque application. `restore.yml` et le test de restauration refusent de tourner si l'application n'utilise pas le cluster `asgard-pg`.

## Mise en place (une fois)

```bash
cd ~/smb111-infrastructure/ansible
ansible-playbook 26_sauvegardes.yml
ansible-playbook 26_sauvegardes.yml --tags check   # sauvegarde immédiate et instantané etcd, avec leur contenu affiché
```

Alertes (Discord, D-13) :
- `AsgardSauvegardePostgresAbsente` : aucune sauvegarde réussie depuis 26 h ;
- `AsgardSauvegardePostgresEchec` : la dernière exécution a échoué.

## Sauvegarde complète rapatriée

```bash
ansible-playbook backup.yml
```

Durée : environ 1 minute. Le playbook :
1. lance une sauvegarde PostgreSQL immédiate et un instantané etcd ;
2. réunit les deux sur Odin, avec leurs empreintes SHA-256 et un `LISEZMOI.txt` ;
3. chiffre l'ensemble avec gpg (la phrase de passe passe par un descripteur de fichier, jamais en argument ni dans les journaux) ;
4. rapatrie `~/sauvegardes-asgard/asgard-<date>.tar.gpg` sur le poste ;
5. **vérifie l'archive sur le poste** : déchiffrement dans un dossier temporaire, contrôle des empreintes, puis suppression du dossier ;
6. supprime les fichiers de travail sur Odin, même en cas d'échec.

Lire une archive à la main :

```bash
gpg --decrypt ~/sauvegardes-asgard/asgard-<date>.tar.gpg | tar -tv
```

## Restauration d'une base

**Destructif** : la base visée est supprimée, puis recréée depuis l'archive. Les écritures faites depuis la sauvegarde sont perdues.

```bash
# dernière archive, base Émarge
ansible-playbook restore.yml -e restauration_confirmee=oui

# base Keycloak, archive choisie
ansible-playbook restore.yml -e restauration_confirmee=oui -e restauration_base=keycloak \
  -e restauration_archive=$HOME/sauvegardes-asgard/asgard-<date>.tar.gpg
```

Étapes :
1. copie de l'archive sur Odin, déchiffrement, contrôle des empreintes. Une archive abîmée arrête tout **avant** de toucher la base ;
2. arrêt de l'application (Émarge : `emarge-api` ; Keycloak : `keycloak`) : nombre de répliques à 0, après avoir noté le nombre d'origine ;
3. sur l'instance primaire d'`asgard-pg` : `DROP DATABASE ... WITH (FORCE)`, puis `CREATE DATABASE ... OWNER ...`. L'autre instance suit par la réplication ;
4. `pg_restore --single-transaction --exit-on-error` : tout passe ou rien ;
5. redémarrage de l'application, **même si une étape a échoué**, puis contrôle HTTP (Émarge : `/api/me` répond 401 ; Keycloak : document de découverte OIDC en 200) ;
6. affichage du nombre de tables et de la durée.

Pendant la restauration, l'application concernée est indisponible. Keycloak indisponible bloque aussi les nouvelles connexions à Émarge et à `kubectl`.

## Test de restauration (EXG TEC 02)

```bash
~/smb111-infrastructure/scripts/test-restauration.sh
```

Le script prouve que la donnée revient :
1. il insère un émargement témoin, reconnaissable à son empreinte `temoin-restauration-<date>` ;
2. il lance `backup.yml` ;
3. il supprime la base `emarge` (sinistre simulé) ;
4. il lance `restore.yml` ;
5. il vérifie que le témoin est revenu ;
6. il affiche la durée de chaque étape.

La durée totale mesurée est reportée dans D-16.

## Restauration d'etcd

Seulement si le cluster lui-même est perdu (etcd corrompu, mauvaise manipulation sur des ressources Kubernetes). Sur Odin, en root :

```bash
mv /etc/kubernetes/manifests/etcd.yaml /root/        # arrête le pod etcd
mv /var/lib/etcd /var/lib/etcd.avant-restauration
etcdutl snapshot restore /var/backups/etcd/<fichier>.db --data-dir /var/lib/etcd
mv /root/etcd.yaml /etc/kubernetes/manifests/        # redémarre etcd
```

L'état du cluster revient à l'heure de l'instantané. Les données des bases ne sont pas dans etcd : elles se restaurent avec `restore.yml`.

## Reconstruction complète

Si les VM sont perdues :
1. `terraform apply` ;
2. les playbooks dans l'ordre de `docs/procedures/ansible.md` ;
3. `restore.yml` pour `keycloak`, puis pour `emarge`.
