# Note de choix de l'applicatif — Émarge (EXG REN 02, EXG GEN 06)

L'applicatif exposé par la plateforme Asgard est **Émarge**, une application d'émargement numérique développée par le groupe : les formateurs ouvrent une séance et projettent un QR code renouvelé toutes les 30 secondes ; les apprenants le scannent et signent sur leur téléphone ; le formateur clôt la feuille, qui s'exporte en PDF avec une empreinte de contrôle.

Cette note explique pourquoi ce choix plutôt qu'un autre, démontre les sept conditions du §1.1 du sujet par des éléments vérifiables (code, configuration, captures), et liste les compromis acceptés. Les chiffres sont ceux de la version 1.0.2, déployée et recettée le 08/12/2026.

## 1. Critère de décision

Le sujet évalue une infrastructure : identité centralisée, exposition TLS, haute disponibilité, supervision, automatisation. L'applicatif est le banc d'essai de ces exigences. Le critère retenu est donc la **maîtrise des points d'intégration que l'infrastructure doit prouver**, pas la richesse fonctionnelle ni la notoriété :

- l'authentification déléguée à Keycloak, avec des profils dérivés des groupes du realm ;
- l'absence d'état local dans les processus applicatifs, condition pour répartir la charge sur deux nœuds (EXG FCT 03) ;
- des sondes et des métriques exposées sur un port séparé, pour Kubernetes et Prometheus ;
- un poids compatible avec trois machines virtuelles modestes, à côté de Keycloak, PostgreSQL et la supervision.

Un applicatif existant oblige à prouver ces points **autour** d'un logiciel qu'on ne modifie pas ; un développement propre permet de les **construire dedans**, et d'en montrer le fonctionnement par des tests.

## 2. Options étudiées

| Option | Ce qu'elle apportait | Ce qui l'a écartée dans notre contexte |
|---|---|---|
| Solutions d'émargement en SaaS | Fonctionnellement complètes, prêtes à l'emploi | Service tiers propriétaire et licence payante : conditions 2 et 7 non remplies. Rien à déployer, donc rien à démontrer sur le cluster |
| esup-emargement (ESUP-Portail) | Libre (Apache 2.0), même métier, base PostgreSQL | Conçue pour le système d'information universitaire (Java/Spring, annuaire LDAP et référentiels ESUP) : l'intégration au realm Keycloak et l'exposition de sondes et métriques auraient demandé une adaptation importante d'un code que nous ne maîtrisons pas. Gardée comme référence fonctionnelle |
| Moodle avec un module de présence | Large communauté, émargement par QR code disponible dans le module de présence | Plate-forme d'apprentissage complète pour un besoin d'émargement. Deux réplicas sur deux nœuds exigent un répertoire de données partagé en lecture-écriture multiple (RWX), que le stockage du cluster (`local-path`, RWO) ne fournit pas : la répartition de charge (EXG FCT 03) n'aurait pas été démontrable sans ajouter un stockage partagé |
| **Développement propre (Émarge)** | Points d'intégration conçus pour l'infrastructure, bonus du sujet, code lisible par le jury | Charge de développement et de maintenance portée par le groupe (voir compromis) |

## 3. Démonstration des sept conditions du §1.1

| # | Condition | Ce qui la satisfait | Où le vérifier |
|---|---|---|---|
| 1 | Image reproductible | Deux Dockerfiles multi-étapes (API Node.js, client Vue servi par nginx). Images de base et syntaxe Dockerfile épinglées par empreinte, `npm ci` sur un fichier de verrouillage, utilisateur numérique non root. Les images sont construites par la CI GitHub sur un tag de version, publiées sur ghcr.io sans étiquette `latest`, et le cluster les tire **par empreinte** : un pod ne démarre que sur l'image testée en CI | Dépôt Émarge : `server/Dockerfile`, `client/Dockerfile`, `.github/workflows/images.yml` ; dépôt infra : `emarge_api_image` et `emarge_web_image` dans `ansible/group_vars/all/platform.yml` |
| 2 | Licence autorisant l'usage | Code écrit par le groupe, publié sous licence MIT (libre, permissive). Les 119 paquets embarqués dans l'API sont sous licences libres permissives (MIT, ISC, Apache-2.0, BSD, 0BSD) ; le client embarque Vue, jsQR, qrcode, signature_pad (MIT, Apache-2.0, ISC) et deux polices sous OFL-1.1. Seul l'outil de compilation CSS (`lightningcss`, MPL-2.0) n'est pas sous licence permissive, et il n'est pas livré dans l'image | Dépôt Émarge : `LICENSE` ; `npm ls --omit=dev --all` dans `server/` et `client/` |
| 3 | État persistant | Base PostgreSQL 18 `emarge` (formations, groupes, inscriptions, séances, émargements avec signature PNG et empreinte SHA-256, corrections). Volume persistant de 10 Gi. Schéma versionné, appliqué par un Job de migration à chaque version avant les Deployments | `kubernetes/emarge/migration.yaml`, `kubernetes/data/postgres.yaml` ; tables : `correction`, `emargement`, `formation`, `groupe`, `inscription`, `module`, `schema_migration`, `seance`, `utilisateur` |
| 4 | Authentification OIDC, SAML ou LDAP | OIDC, flux Authorization Code avec PKCE, client public `emarge` du realm `asgard`. L'API vérifie la signature (JWKS), l'émetteur, l'audience `emarge` et l'expiration de chaque jeton d'accès, et refuse (403) un compte sans groupe Émarge. Code TOTP obligatoire pour les gestionnaires | `ansible/15_realm.yml` ; recette FT-01 et FT-14 dans `docs/captures/lot7-recette-fonctionnelle.txt` |
| 5 | Au moins deux profils | Trois profils métier, dérivés des groupes Keycloak : apprenant (`emarge-apprenants`), formateur (`emarge-formateurs`), gestionnaire (`emarge-gestionnaires`). Chaque appel de l'API revérifie le rôle ; un formateur ne voit ni ne modifie les séances d'un autre | Recette FT-02, FT-07, FT-12 et FT-13 (accès refusés en 403) |
| 6 | HTTP(S) derrière un reverse proxy, 2 vCPU / 4 Go | SPA statique et API sans état derrière Traefik, TLS par la PKI interne (cert-manager), en-têtes de sécurité (HSTS, `nosniff`, `frame-deny`). Mesures sur le cluster : environ 54 Mi par réplica d'API et 5 Mi par réplica web au repos, 81 Mi au pic de la recette, 17 millicœurs CPU pour l'ensemble. Réservations déclarées pour les 4 pods : 250 m de CPU et 448 Mi de mémoire, plafonds de mémoire à 1,25 Gi ; base de 9,9 Mo. Images de 69 Mo (API) et 25 Mo (web) | `kubernetes/emarge/base.yaml`, `kubernetes/emarge/deployments.yaml` ; mesures lues dans les cgroups des pods le 08/12/2026 |
| 7 | Aucune dépendance propriétaire | QR codes générés et lus dans le navigateur (qrcode, jsQR), PDF produit par l'API (pdfkit), polices embarquées dans l'image, aucune ressource chargée depuis un CDN, aucun appel sortant hors du SI. Seules dépendances réseau de l'API : PostgreSQL et Keycloak, tous deux dans le cluster (les clés de signature de Keycloak sont lues via Traefik, sur `auth.asgard.internal`) | `kubernetes/networking/network-policies.yaml` ; aucune URL externe dans `client/src` |

Au-delà du §1.1, le choix a permis de prouver par des tests les exigences d'infrastructure : deux réplicas par composant sur deux nœuds distincts avec l'en-tête `X-Served-By` (EXG FCT 03, `lot7-exg-fct-03-repartition-charge.txt`), sondes et métriques sur le port 8081 injoignables de l'extérieur (FT-15), et cahier de recette D07 conforme à 18 tests sur 18.

## 4. Compromis acceptés

Chaque compromis est un choix fait en connaissance de cause, avec ce qu'il coûte et ce qui en limite l'effet.

1. **Charge de développement et de maintenance.** Le code d'Émarge, ses correctifs et ses mises à jour de dépendances reposent sur le groupe, sans communauté pour les porter. Limitation du risque : 41 tests automatisés, build et publication par la CI sur chaque tag, images épinglées. La recette a d'ailleurs révélé un défaut (signature PNG corrompue qui bloquait l'export PDF), corrigé en version 1.0.2 : le prix d'un code jeune, mais aussi la preuve qu'on peut le corriger vite.
2. **Périmètre fonctionnel réduit (MVP).** Séances, QR code, signature, clôture, corrections motivées, exports PDF et CSV. Pas d'import d'emploi du temps ni de gestion des justificatifs médicaux : moins de fonctions, mais aussi moins de données personnelles à protéger (minimisation RGPD, D08).
3. **Signature électronique simple.** Tracé manuscrit, horodatage serveur et empreinte SHA-256, sans signature qualifiée au sens d'eIDAS. Suffisant pour prouver la présence en formation, pas pour signer un contrat.
4. **Base de données en instance unique.** Les processus d'Émarge sont répartis sur deux nœuds, mais PostgreSQL tourne en un seul pod sur un volume local (`local-path`) : la base reste un point unique de défaillance, lié à un nœud. C'est un écart avec le DAT, qui prévoyait deux instances CloudNativePG. La continuité reposera sur les sauvegardes et la procédure de reprise du lot d'exploitation (D09), qui ne sont pas encore en place à la date de cette note.
5. **MFA limitée aux gestionnaires.** Le code TOTP n'est exigé que pour le profil qui modifie l'offre de formation et exporte les données. Apprenants et formateurs se connectent par mot de passe, pour ne pas alourdir l'émargement en salle.
6. **Licence MIT plutôt qu'AGPL-3.0.** La MIT laisse quiconque réutiliser le code, y compris dans un service fermé, sans obligation de publier ses modifications ; l'AGPL-3.0 l'aurait imposé. Le groupe privilégie la réutilisation la plus simple d'un projet pédagogique, au prix de ne pas garantir que ses dérivés restent libres.
7. **Réinitialisation de la démonstration par l'exploitation.** Le jeu de démonstration se recharge par un playbook (`20_emarge_demo.yml`, confirmation obligatoire), pas depuis l'interface : un bouton destructif dans l'application aurait été un risque de plus en production.

## 5. Points encore ouverts

- **Politique de sécurité du contenu (CSP).** Les autres en-têtes de sécurité sont en place ; la CSP reste à écrire et à tester avec le flux OIDC de la SPA.
