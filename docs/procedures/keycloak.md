# Procédure — Keycloak et connexion OIDC (lot 6)

Keycloak (`https://auth.asgard.internal`) gère les identités du projet. Le realm `asgard` contient les groupes, les clients OIDC et les comptes de démonstration. Le realm `master` sert à l'administration. Kubernetes accepte les jetons du realm `asgard` (décisions D-09 et D-10).

## Prérequis

- Socle de la [procédure Ansible](ansible.md) : WSL, agent SSH, `ansible/.vault_pass`.
- Collections à jour : `ansible-galaxy collection install -r ansible/requirements.yml`. La collection `middleware_automation.keycloak` est nécessaire.
- Lots 5 faits : Traefik, cert-manager et la racine Asgard, DNS, Secrets (`12_secrets.yml`), PostgreSQL avec la base `keycloak`.
- Sur le poste : [racine Asgard](racine-asgard.md) installée (Windows et WSL), [règle DNS](dns-poste.md) pour `.asgard.internal`, VPN connecté.

## Contenu

| Fichier | Rôle |
|---|---|
| `kubernetes/keycloak/keycloak.yaml` | Certificate `auth-tls`, Deployment, Service et IngressRoute dans `identity` |
| `ansible/14_keycloak.yml` | Racine Asgard dans le magasin système d'Odin, déploiement, attente du certificat et du pod, contrôle de la découverte OIDC |
| `ansible/15_realm.yml` | Client de service `ansible`, realm `asgard`, groupes, MFA des gestionnaires (rôle `mfa-obligatoire`, flux `navigateur-asgard`), clients, comptes de démonstration, administrateurs nominatifs, désactivation du compte d'amorçage. Tag `check` : connexion de chaque compte |
| `ansible/16_oidc_kubernetes.yml` | `--authentication-config` sur kube-apiserver (avec sauvegarde et retour arrière), liaisons RBAC des groupes, contrôles `kubectl auth can-i` |
| `ansible/17_kubeconfig_oidc.yml` | kubeconfig OIDC du poste (`~/.kube/asgard-oidc.kubeconfig`) : à lancer par chaque membre, hors de `site.yml` |
| `ansible/templates/authentication-config.yaml.j2` | `AuthenticationConfiguration` de l'apiserver |
| `scripts/verifier-oidc.py` | Connexion sans navigateur (formulaire Keycloak, code d'autorisation et PKCE), affiche les revendications du jeton |
| `group_vars/all/platform.yml` | Groupes, comptes, clients, administrateurs, paramètres OIDC |
| `group_vars/all/vault.yml` | Mots de passe et secrets clients (`vault_keycloak_*`) |

## Exécution

```bash
cd ~/smb111-infrastructure/ansible
ansible-playbook 14_keycloak.yml
ansible-playbook 15_realm.yml
ansible-playbook 16_oidc_kubernetes.yml
ansible-playbook 15_realm.yml 16_oidc_kubernetes.yml   # second passage : changed=0
```

`site.yml` enchaîne aussi 14, 15 et 16.

`16_oidc_kubernetes.yml` ne redémarre l'apiserver que si le paramètre `--authentication-config` manque dans son manifeste. Quand il redémarre, l'API est coupée pendant environ une minute. Le manifeste d'origine est sauvegardé dans `/etc/kubernetes/backup/kube-apiserver.yaml.avant-oidc`. En cas d'échec, le playbook le restaure tout seul. Ensuite, toute modification de `authentication-config.yaml.j2` s'applique sans redémarrage : l'apiserver relit le fichier.

## Vérifications

```bash
ansible-playbook 15_realm.yml --tags check          # connexion des 5 comptes, émetteur, audience, groupes
ansible-playbook 16_oidc_kubernetes.yml --tags check  # droits de k8s-admins et k8s-lecteurs
curl -s https://auth.asgard.internal/realms/asgard/.well-known/openid-configuration | jq .issuer
```

Contrôle à la main depuis le poste (WSL), avec un compte de démonstration et sans navigateur. Le mot de passe passe par une variable d'environnement, jamais en argument :

```bash
cd ~/smb111-infrastructure/ansible
export KC_PASSWORD=$(ansible-vault view group_vars/all/vault.yml \
  | python3 -c 'import sys,yaml; print(yaml.safe_load(sys.stdin)["vault_keycloak_demo_passwords"]["demo-lecteur"])')
python3 ../scripts/verifier-oidc.py demo-lecteur      # {"iss": ..., "aud": "kubernetes", "groups": ["k8s-lecteurs"]}
TOKEN=$(python3 ../scripts/verifier-oidc.py demo-lecteur --id-token)
export KUBECONFIG=~/.kube/asgard-oidc.kubeconfig
kubectl --token="$TOKEN" auth whoami                  # oidc:demo-lecteur, groupes oidc:k8s-lecteurs
kubectl --token="$TOKEN" delete pod -n kube-system x  # Forbidden
unset KC_PASSWORD TOKEN
```

Résultats de référence : [lot6-exg-gen-05-separation-roles.txt](../captures/lot6-exg-gen-05-separation-roles.txt), [lot6-realm-reproductible.txt](../captures/lot6-realm-reproductible.txt).

## kubectl avec son compte Keycloak (chaque membre)

1. Installer **kubelogin** dans WSL. Prendre `kubelogin_linux_amd64.zip` sur la page des versions de `int128/kubelogin`, puis placer le binaire `kubelogin` sous le nom `kubectl-oidc_login` dans le `PATH`, par exemple `~/.local/bin`. Contrôle : `kubectl oidc-login --version`.
2. Produire le kubeconfig :
   ```bash
   ansible-playbook 17_kubeconfig_oidc.yml
   export KUBECONFIG=~/.kube/asgard-oidc.kubeconfig
   ```
3. Lancer `kubectl get pods -A`. kubelogin affiche une adresse `http://localhost:8000/...`. L'ouvrir dans le navigateur Windows : WSL redirige `localhost`. Se connecter avec son compte du realm `asgard`.
4. Le jeton est gardé en cache dans `~/.kube/cache/oidc-login` jusqu'à son expiration. Pour se déconnecter : `kubectl oidc-login clean`.

Il faut être membre de `k8s-admins` ou de `k8s-lecteurs` dans le realm `asgard`. Sinon toutes les commandes répondent `Forbidden`.

**Compte de secours.** Si Keycloak est indisponible, le kubeconfig d'administration du lot 4 (`~/.kube/asgard-admin.kubeconfig`, produit par `07_kubeconfig.yml`) fonctionne toujours. Il est réservé à ce cas.

## Code TOTP des gestionnaires (MFA, lot 7)

Les membres de `emarge-gestionnaires` doivent saisir un code TOTP après leur mot de passe (brief §5, test FT-14). Le groupe reçoit le rôle de realm `mfa-obligatoire`. Le flux navigateur `navigateur-asgard` demande le code à qui détient ce rôle. Les autres comptes ne sont pas concernés. Tout est décrit dans `platform.yml` (`keycloak_mfa_groups`, `keycloak_mfa_role`, `keycloak_browser_flow`) et appliqué par `15_realm.yml` (tag `mfa`).

Sont concernés aujourd'hui : `damien`, `demo-gestionnaire` et `demo-admin`.

**Enrôlement (une fois par compte).**
1. Se connecter à `https://emarge.asgard.internal` avec le compte. Keycloak affiche « Configurer l'authentification mobile ».
2. Scanner le QR code avec une application TOTP (FreeOTP, Google Authenticator, Aegis…).
3. Pour garder les contrôles automatiques, cliquer « Impossible de scanner ? ». Keycloak affiche alors le secret en clair : le recopier dans le vault, dans `vault_keycloak_demo_totp_secrets`, sous le nom du compte. Ce secret ne va **jamais** ailleurs que dans le vault.
4. Saisir le code affiché par l'application, puis valider.

**Vérification.** `ansible-playbook 15_realm.yml --tags check`. Un compte soumis à la MFA dont le secret n'est pas dans le vault doit s'arrêter à la demande de code (`enrolement TOTP demandé` ou `code TOTP demandé`) : le mot de passe seul ne donne aucun jeton. Avec le secret, `verifier-oidc.py` calcule le code et la connexion aboutit.

**Code perdu.** Dans la console d'administration, realm `asgard`, ouvrir l'utilisateur, onglet « Credentials », supprimer l'identifiant OTP. Le compte refait l'enrôlement à la connexion suivante. Retirer aussi l'ancien secret du vault.

## Console d'administration

- Adresse : `https://auth.asgard.internal/admin/`, realm `master`.
- Compte nominatif : `prenom.nom`. Le mot de passe initial est dans le vault (`ansible-vault view group_vars/all/vault.yml`, clé `vault_keycloak_admins_initial_passwords`). Keycloak demande d'en choisir un nouveau à la première connexion. Le nouveau mot de passe n'est écrit nulle part dans le dépôt.
- Le compte d'amorçage `admin` est désactivé. Ne pas le réactiver pour l'usage courant.

Les groupes, clients et comptes se modifient dans `platform.yml`, puis on rejoue `15_realm.yml`. Une modification faite à la main dans la console serait écrasée ou perdue à la prochaine reconstruction.

## Points d'attention

- **Reconstruction du realm.** Pour repartir de zéro, il faut supprimer le namespace `identity` **et** la base `keycloak`, puis rejouer `08`, `12`, `13`, `14` et `15`. Supprimer seulement le namespace ne suffit pas : le realm est dans PostgreSQL. La clé de signature change, et l'apiserver la reprend tout seul. Les administrateurs nominatifs retrouvent leur mot de passe initial temporaire.
- **Compte d'amorçage désactivé et client `ansible` cassé.** Si le secret du client a changé dans le vault et que Keycloak ne l'a pas, `15_realm.yml` ne peut plus s'authentifier. Deux façons de réparer :
  - se connecter à la console avec un compte nominatif et coller le secret du vault dans le client `ansible` (onglet *Credentials*) ;
  - ou réactiver `admin` dans la console et rejouer `15_realm.yml`, qui le désactive de nouveau à la fin.
- **API d'administration et HTTP 401.** Un client de service doit porter le scope `kc-admin-api` (D-09). Le playbook le configure. Il faut y penser si un autre client de service est créé.
- **Retour arrière de l'OIDC sur l'apiserver.** Sur Odin, copier la sauvegarde `/etc/kubernetes/backup/kube-apiserver.yaml.avant-oidc` à la place de `/etc/kubernetes/manifests/kube-apiserver.yaml`. Ensuite, mettre `k8s_oidc_enabled: false` et rejouer `16_oidc_kubernetes.yml --tags oidc`, qui republie la configuration kubeadm sans le paramètre. Le kubeconfig d'administration reste valable pendant toute l'opération.
- **Ressources.** Keycloak demande 768 Mi de mémoire et peut monter à 1,5 Gi. Le premier démarrage prend environ une minute (création du schéma).
