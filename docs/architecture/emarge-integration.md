# Intégration d'Émarge dans la plateforme Asgard (lot 7)

Audit du dépôt applicatif [`SparqueeZ/smb111-emarge`](https://github.com/SparqueeZ/smb111-emarge), commit `50ced9a` (« version1 », 15/10/2026), réalisé le 08/12/2026. Il dit ce qu'il faut fournir à Émarge pour la faire tourner dans le cluster, et ce qui manque encore, dans l'application comme dans la plateforme.

Les tâches du lot 7 s'appuient sur ce document : images, manifests, raccordement à Keycloak, NetworkPolicies.

## Vue d'ensemble

Émarge se compose de deux images et d'une tâche ponctuelle :

| Élément | Image | Port | Rôle |
|---|---|---|---|
| `emarge-web` | `client/Dockerfile` (nginx non root) | 8080 | Sert la SPA Vue 3 (fichiers statiques) |
| `emarge-api` | `server/Dockerfile` (Node 24) | 8000 (API), 8081 (gestion) | API Express, seule à parler à PostgreSQL |
| Job `emarge-migrate` | même image que l'API | — | `node src/db/migrate.ts`, avant chaque déploiement |

Chemin d'une requête (décision D6 du brief : un seul hôte, pas de CORS) :

```
navigateur ─HTTPS─> Traefik (emarge.asgard.internal, certificat asgard-ca)
                      ├─ /api/* ──> Service emarge-api:8000 ──> asgard-pg-rw.data:5432 (base emarge)
                      └─ /*     ──> Service emarge-web:8080
emarge-api ─HTTPS─> auth.asgard.internal (clés JWKS de Keycloak)
Prometheus  ──────> emarge-api:8081/metrics (lot 8, jamais publié par Traefik)
```

## Images

| Point vérifié | Constat | Écart |
|---|---|---|
| Construction multi-étapes | Oui pour les deux images | — |
| Utilisateur non root | API : `USER node` (uid 1000). Web : `nginxinc/nginx-unprivileged`, port 8080 | — |
| Dépendances verrouillées | `package-lock.json` et `npm ci` dans les deux images | — |
| Images de base épinglées | Non : `node:24-alpine` et `nginx-unprivileged:1.29-alpine` par étiquette (TODO dans les Dockerfiles) | **E1** |
| Compilation de l'API | Aucune : Node 24 exécute le TypeScript directement | — |
| Exclusions du contexte | `.dockerignore` exclut `.env`, `node_modules`, les tests | — |
| CI et registre | Aucun workflow GitHub Actions dans le dépôt | **E2** |
| Version | API `1.0.0`, client `0.0.0` dans `package.json` | **E3** |

## Paramètres

Toute la configuration de l'API passe par des variables d'environnement, validées au démarrage (`server/src/config.ts`) : une valeur absente ou invalide arrête le processus avec un message clair.

| Variable | Valeur cible | Source Kubernetes | Remarque |
|---|---|---|---|
| `PGHOST` | `asgard-pg-rw.data.svc.cluster.local` | ConfigMap | Instance primaire du cluster `asgard-pg` (D-19) |
| `PGPORT` | `5432` | ConfigMap | |
| `PGDATABASE` | `emarge` | ConfigMap | Base créée par `13_cloudnativepg.yml` |
| `PGUSER` | `emarge` | Secret `emarge-db` (clé `username`) | Existe déjà (`12_secrets.yml`) |
| `PGPASSWORD` | — | Secret `emarge-db` (clé `password`) | Existe déjà, valeur dans le vault |
| `PGSSLMODE` | `disable` | ConfigMap | PostgreSQL n'a pas de TLS (point ouvert du brief), flux limité par NetworkPolicy |
| `PGPOOL_MAX` | `10` (défaut) | ConfigMap si besoin | 2 réplicas × 10 = 20 connexions, à comparer à `max_connections` |
| `AUTH_MODE` | `oidc` | ConfigMap | `dev` interdit en cible : il active une connexion sans mot de passe |
| `OIDC_ISSUER` | `https://auth.asgard.internal/realms/asgard` | ConfigMap | `.env.example` contient encore `sso.smb111.internal` (**E4**) |
| `OIDC_AUDIENCE` | `emarge` | ConfigMap | Voir **E6** |
| `OIDC_JWKS_URI` | non renseignée | — | Déduite de l'émetteur |
| `NODE_EXTRA_CA_CERTS` | `/etc/asgard/ca.crt` | ConfigMap montée en fichier | Racine Asgard, indispensable pour lire les clés JWKS en HTTPS (**E7**) |
| `QR_HMAC_KEY` | — | Secret `emarge-app` | Existe déjà. Doit être **identique sur tous les réplicas** |
| `APP_TIMEZONE` | `Europe/Paris` | ConfigMap | |
| `POD_NAME` | nom du pod | Downward API (`metadata.name`) | Alimente l'en-tête `X-Served-By` |
| `LOG_LEVEL` | `info` | ConfigMap | |
| `QR_TTL_SECONDS`, `TICKET_TTL_SECONDS`, `OPEN_BEFORE_MINUTES`, `LATE_AFTER_MINUTES` | défauts (30, 120, 15, 15) | — | Règles de gestion du brief |
| `DEV_JWT_SECRET` | **absente** | — | Mode dev seulement |

Côté web, l'image ne prend qu'une variable : `API_UPSTREAM`. Elle n'est utile que pour l'aperçu Docker, car en Kubernetes Traefik envoie `/api` directement à l'API. La SPA n'a aujourd'hui **aucun paramètre d'exécution** : l'adresse de Keycloak et l'identifiant du client OIDC n'ont pas de place où être injectés (**E5**).

## Base de données et migrations

- Migrations SQL versionnées (`server/src/db/migrations/NNN_*.sql`), appliquées dans l'ordre et une seule fois. Elles sont suivies dans la table `schema_migration`.
- Un **verrou consultatif PostgreSQL** empêche deux exécutions simultanées : le Job peut être relancé sans risque.
- Chaque migration tourne dans une transaction : en cas d'échec, rien n'est appliqué et le Job échoue (code 1).
- Les déclencheurs SQL interdisent `DELETE` sur `emargement` et `correction` (RG10).
- Les données de démonstration (`src/db/seed/index.ts`) **effacent la base**. Il ne faut jamais les lancer par le Job de migration.

**Conclusion :** le Job Kubernetes prévu (`node src/db/migrate.ts`, même image que l'API) convient tel quel.

Écart **E8** : les comptes du jeu de démonstration (`alice`, `chloe`, `damien`…) ne correspondent pas aux comptes Keycloak (`demo-apprenant`, `demo-formateur`, `demo-gestionnaire`). Avec Keycloak, l'API crée l'utilisateur à sa première connexion, par `preferred_username`. Le formateur `demo-formateur` n'aurait donc aucune séance, et `demo-apprenant` aucun groupe. Sans correction, la recette fonctionnelle ne pourra pas être déroulée.

**Corrigé le 08/12/2026.** Les personnes du jeu de démonstration utilisées par la recette D07 ont leur compte Keycloak : `damien` (gestionnaire), `chloe` et `karim` (formateurs), `alice` et `bruno` (apprenants), dans `keycloak_demo_users`. Depuis Émarge 1.0.1, le seed laisse `sub_keycloak` vide en mode `oidc` : chaque personne est rattachée par son identifiant à sa première connexion. Le jeu se charge dans le cluster par `20_emarge_demo.yml` (Job `emarge-seed`, confirmation `-e emarge_effacer_donnees=oui` obligatoire, car il efface la base).

## Authentification OIDC

| Côté | État |
|---|---|
| API | **Prête.** Vérification de la signature (JWKS), de `iss`, `aud` et `exp` avec `jose`. Rôles déduits de la revendication `groups` : `emarge-apprenants`, `emarge-formateurs` et `emarge-gestionnaires` deviennent apprenant, formateur et gestionnaire, soit exactement les groupes du realm `asgard`. Rattachement du compte par `sub`, et refus si un identifiant est déjà lié à un autre compte Keycloak |
| SPA | **Absente.** Seule la connexion simulée existe (`/api/dev/login`). Le brief prévoit `oidc-client-ts` avec PKCE, et le README le note en « Reste à faire » |
| Keycloak (lot 6) | Client `emarge` créé, mapper `groups` actif dans le jeton d'accès, redirections `https://emarge.asgard.internal/*` |

Écarts à corriger avant la tâche « Raccorder Émarge à Keycloak » :

- **E5 — Connexion OIDC dans la SPA.** C'est un développement côté application : client OIDC avec PKCE, jeton gardé en mémoire, renouvellement, déconnexion. Il faut aussi un fichier `config.js` généré au démarrage du conteneur web (émetteur, client) pour ne pas figer l'adresse dans l'image.
- **E6 — Client `emarge` confidentiel et audience.** *Corrigé le 08/12/2026, voir plus bas.*
  - Le lot 6 a créé `emarge` comme client **confidentiel**, avec un secret. Or c'est la SPA, dans le navigateur, qui se connecte : elle ne peut pas garder un secret. Le client doit devenir **public, avec PKCE S256**, comme `kubernetes`. Le secret `vault_keycloak_client_secrets.emarge` devient alors inutile.
  - L'API exige `aud = emarge` dans le jeton d'accès. Keycloak ne place pas l'identifiant du client dans l'audience du jeton d'accès sans **mapper d'audience** (`oidc-audience-mapper`, `included.client.audience: emarge`). Sans lui, l'API répondra 401 à toutes les requêtes. Ce comportement est à confirmer sur un vrai jeton, mais c'est celui de Keycloak par défaut.
  - Les deux points se corrigent dans `platform.yml` et `15_realm.yml`, puis on rejoue `15_realm.yml --tags clients`.
  - **Constat avant correction (08/12/2026).** Jeton d'accès obtenu par le client `emarge` : `"aud": "account"`. Connexion au client `emarge` sans secret : HTTP 401. Les deux problèmes étaient réels.
  - **Correction.** `emarge` est public (`public_client: true`) et porte `access_token_audience: true`. `15_realm.yml` ajoute alors un mapper `audience-emarge` (`oidc-audience-mapper`, jeton d'accès seulement) à côté du mapper `groups`. Premier passage `changed=1`, second passage `changed=0`.
  - **Contrôle.** `15_realm.yml --tags check` se connecte maintenant au client `emarge`, sans secret, avec chaque compte Émarge. Il vérifie `iss`, `azp = emarge`, `emarge` dans `aud` et les groupes. Résultat : `aud = ["emarge", "account"]` pour les quatre comptes, aucune régression sur le client `kubernetes`.
  - Le secret `vault_keycloak_client_secrets.emarge` n'est plus lu. Il peut être retiré du vault.
- **E7 — Confiance dans la racine Asgard.** *Corrigé le 08/12/2026 : `kubernetes/emarge/base.yaml` publie la racine dans la ConfigMap `asgard-root-ca`, montée sur `/etc/asgard` ; l'API valide les jetons Keycloak dans le cluster.* L'API lit les clés de Keycloak sur `https://auth.asgard.internal`, qui est signé par la racine interne. Il faut publier `docs/security/asgard-root-ca.crt` dans une ConfigMap du namespace `emarge` et la monter, avec `NODE_EXTRA_CA_CERTS`. La résolution du nom fonctionne déjà depuis les pods : CoreDNS transmet `asgard.internal` à dnsmasq (D-06).
- **E9 — Réinitialisation de la démo.** Le bouton « Réinitialiser la démo » (US20) appelle `/api/dev/reset`, qui n'existe qu'en mode dev. En mode `oidc` il répondra 404. Il faut soit le masquer, soit prévoir une route réservée au gestionnaire.

## Sondes et arrêt

| Sonde | Point d'accès | Comportement |
|---|---|---|
| Vivacité (`livenessProbe`) | `GET :8081/healthz` | Répond si le processus tourne |
| Disponibilité (`readinessProbe`) | `GET :8081/readyz` | `SELECT 1` sur PostgreSQL. 503 si la base ne répond pas : le pod sort de la répartition sans redémarrer |
| Web | `GET :8080/` | nginx, aucune sonde dédiée nécessaire |

- **Arrêt propre :** sur SIGTERM, l'API termine les requêtes en cours puis ferme le pool. Si ça bloque, elle s'arrête de force au bout de 10 s, ce qui reste sous le délai Kubernetes de 30 s.
- **Recommandation :** ajouter un `preStop` de quelques secondes (`sleep 5`), pour que Traefik retire le pod de sa liste avant que celui-ci ne refuse les connexions.
- **Point de vigilance :** si PostgreSQL tombe, les deux réplicas deviennent indisponibles en même temps (limite déjà acceptée dans D-05).

## Absence d'état local (condition des deux réplicas)

| Élément | Constat |
|---|---|
| Sessions | Aucune : chaque requête porte son jeton (`Authorization: Bearer`) |
| QR codes et tickets de signature | Jetons HMAC sans état, vérifiables par n'importe quel réplica, à condition que `QR_HMAC_KEY` soit la même partout |
| Usage unique d'un ticket | Garanti par la base (un émargement par séance et par apprenant) |
| Exports PDF et CSV | Construits en mémoire et renvoyés directement, sans fichier |
| Fichiers écrits | Aucun par l'API. nginx écrit sa configuration au démarrage : il faut des `emptyDir` sur `/etc/nginx/conf.d` et `/tmp` si le système de fichiers est en lecture seule |
| Cache | Cache des identités de 60 s propre à chaque réplica. Un changement de groupe dans Keycloak est pris en compte en une minute au plus |

**Conclusion :** l'API peut tourner à deux réplicas ou plus sans adaptation (EXG GEN 07, EXG FCT 03).

## Observabilité

- **`X-Served-By`** : nom du pod sur chaque réponse de l'API. C'est la preuve de répartition de charge (EXG FCT 03), à condition d'injecter `POD_NAME`.
- **`/metrics`** sur le port 8081, au format Prometheus : latence et nombre de réponses par route. Prêt pour le lot 8.
- **Journaux JSON** (pino) avec un identifiant de requête. Ni en-têtes ni corps : aucun jeton ni signature dans les journaux. L'utilisateur n'y apparaît que par son `sub` Keycloak, ce qui est utile pour EXG TEC 03 (RGPD).

## Récapitulatif des écarts

| # | Écart | Où corriger | Tâche concernée |
|---|---|---|---|
| E1 | Images de base non épinglées par empreinte. **Corrigé le 08/12/2026** (version et empreinte, uid numérique) | Dépôt Émarge, Dockerfiles | Rendre les builds reproductibles |
| E2 | Pas de CI ni de publication d'images. **Corrigé le 08/12/2026** (`images.yml`, ghcr.io, jamais `latest`) | Dépôt Émarge, `.github/workflows` | Publier sur GitHub Container Registry |
| E3 | Version du client à `0.0.0`. **Corrigé le 08/12/2026** (1.0.0, tag `v1.0.0`) | Dépôt Émarge | Publier sur GitHub Container Registry |
| E4 | `.env.example` : émetteur `sso.smb111.internal`, adresses du seed en `@smb111.internal` | Dépôt Émarge | ConfigMap et Secret |
| E5 | Pas de connexion OIDC dans la SPA ni de configuration au démarrage. **Code livré le 08/12/2026**, test navigateur à faire | Dépôt Émarge, client | Raccorder Émarge à Keycloak |
| E6 | Client Keycloak `emarge` confidentiel, sans mapper d'audience. **Corrigé le 08/12/2026** | Dépôt infra, `platform.yml` et `15_realm.yml` | Raccorder Émarge à Keycloak |
| E7 | Racine Asgard absente des pods Émarge. **Corrigé le 08/12/2026** (ConfigMap `asgard-root-ca`, `NODE_EXTRA_CA_CERTS`) | Dépôt infra, ConfigMap et `NODE_EXTRA_CA_CERTS` | ConfigMap et Secret |
| E8 | Données de démo sans lien avec les comptes Keycloak. **Corrigé le 08/12/2026** (comptes Keycloak du seed, Émarge 1.0.1, `20_emarge_demo.yml`) | Dépôt Émarge, seed | Recette fonctionnelle d'Émarge |
| E9 | Réinitialisation de la démo indisponible en mode OIDC. Bouton déjà masqué hors mode dev ; rechargement par `20_emarge_demo.yml` ; route gestionnaire à décider | Dépôt Émarge | Recette fonctionnelle d'Émarge |
| E10 | Signature PNG corrompue acceptée, puis export PDF de la feuille en erreur 500 (relevé en recette le 08/12/2026). **Corrigé le 08/12/2026** (Émarge 1.0.2 : PNG entièrement contrôlé, export robuste ; contre-recette dans `docs/captures/lot7-recette-fonctionnelle.txt`) | Dépôt Émarge, validation et `exports.service.ts` | Recette fonctionnelle d'Émarge |

Les écarts E5 et E6 sont sur le chemin critique : sans eux, personne ne peut se connecter à Émarge dans le cluster. E6 est corrigé ; E5 reste à faire. Les autres n'empêchent pas un premier déploiement.

Le dépôt Émarge local contient aussi une modification non commitée de `client/nginx/default.conf.template`. Elle ajoute une résolution DNS à l'exécution par `127.0.0.11`, qui n'existe que sous Docker, et relaie `X-Forwarded-Proto`. Elle sert l'aperçu Docker et n'a pas d'effet en Kubernetes, puisque Traefik y route `/api` directement. Il reste à décider de la commiter ou non.
