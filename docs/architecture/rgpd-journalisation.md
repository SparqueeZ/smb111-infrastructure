# RGPD et journalisation (lot 9, EXG TEC 03)

Ce document recense les journaux et les copies de données personnelles produits par la plateforme Asgard : ce qu'ils contiennent, pourquoi, combien de temps ils sont gardés et comment ils sont protégés. Il complète le livrable D08 (sécurité et RGPD) et sert de base à la partie RGPD du rapport.

## Données personnelles traitées

Émarge traite des **données d'identification** (nom, prénom, adresse de courriel de l'établissement, rôle) et des **données de présence** (séances, émargements, signatures, corrections motivées). Il n'y a ni donnée de santé ni justificatif médical : le périmètre a été réduit pour cela (minimisation, voir [note-choix-applicatif.md](note-choix-applicatif.md)).

Base légale envisagée : **exécution d'une mission d'intérêt public, ou obligation légale** de l'établissement. Le suivi de l'assiduité est exigé par les financeurs de la formation (apprentissage, France Travail). Le consentement n'est pas la base légale : un apprenant ne peut pas refuser d'être émargé. Ce choix appartient au responsable de traitement (l'école) ; il est à confirmer par son DPO.

## Inventaire des journaux

| Source | Contenu personnel | Finalité | Stockage | Durée |
|---|---|---|---|---|
| Keycloak, événements de connexion | identifiant utilisateur, adresse IP, type d'événement (`LOGIN`, `LOGIN_ERROR`, `LOGOUT`, `CODE_TO_TOKEN`, `UPDATE_PASSWORD`), date | sécurité : détecter les tentatives d'intrusion, retracer un accès | base `keycloak` (PostgreSQL) | **30 jours** (`events_expiration: 2592000`, `15_realm.yml`) |
| Keycloak, événements d'administration | compte administrateur, action, ressource visée. **Sans le détail** des représentations (`admin_events_details_enabled: false`) : pas de copie des fiches utilisateur dans le journal | traçabilité des actions d'administration | base `keycloak` | conservés jusqu'à purge manuelle (voir limites) |
| Traefik, journaux d'accès (JSON) | adresse IP du client, date, méthode, chemin, code de réponse, durée. Les en-têtes ne sont pas journalisés : ni cookie, ni jeton | sécurité, diagnostic | Loki | **7 jours** (`retention_period: 168h`) |
| Émarge (pino, JSON) | identifiant Keycloak (`sub`, pseudonyme), identifiant de requête, action. Ni en-têtes ni corps : aucun jeton, aucune signature | diagnostic, preuve des actions (EXG TEC 03) | Loki | **7 jours** |
| Autres pods (Keycloak, PostgreSQL, composants système) | adresses IP internes, noms de comptes techniques | exploitation | Loki | **7 jours** |
| Métriques Prometheus | aucune donnée personnelle (compteurs agrégés) | supervision | Prometheus | 7 jours |
| Alertes Discord | nom de l'alerte, namespace, pod. Aucune donnée personnelle | astreinte | serveur Discord du projet (hors UE possible) | selon Discord |

## Copies des données

| Copie | Contenu | Protection | Durée |
|---|---|---|---|
| Sauvegardes dans le cluster (volume `data/mimir`) | bases `emarge` et `keycloak` complètes | accessibles seulement depuis le namespace `data` (NetworkPolicy, pas d'exposition). **Non chiffrées** sur le disque du worker | 7 jours |
| Instantanés etcd (Odin) | état du cluster, dont les Secrets Kubernetes | dossier root, droits 600. **Non chiffrés** | 7 jours |
| Archives rapatriées (`~/sauvegardes-asgard/`) | les deux | **chiffrées** (gpg, AES-256), phrase de passe dans le vault, fichiers en 600 | 14 archives |

Dans le cluster, une donnée effacée de la base disparaît des sauvegardes après 7 jours environ. Pour les archives rapatriées, la limite est un **nombre** (les 14 dernières sur chaque poste), pas une durée : elles sont lancées à la main, et une donnée effacée y reste tant que 14 archives plus récentes ne l'ont pas remplacée. Avec une archive par semaine, cela représente environ 14 semaines.

## Mesures

- **Minimisation** : pas de corps ni d'en-têtes dans les journaux, utilisateur désigné par un pseudonyme (`sub`) dans ceux d'Émarge, pas de détail dans les événements d'administration, périmètre fonctionnel réduit.
- **Durées limitées** : 7 jours pour les journaux, 30 jours pour les connexions, 14 archives au plus.
- **Accès** : connexion à Grafana par Keycloak uniquement. Seul le groupe `k8s-admins` y est administrateur ; les autres comptes du realm y sont en lecture seule (rôle `Viewer`). Dans Kubernetes, `k8s-lecteurs` a le rôle `view`, qui ne donne pas accès aux Secrets (D-10 ; la séparation est contrôlée par `verify.yml`). Le namespace `monitoring` refuse les connexions entrantes non autorisées (NetworkPolicy). Loki n'est pas exposé hors du cluster.
- **Chiffrement en transit** : HTTPS partout côté utilisateur (PKI interne, lot 5), VPN NetBird pour l'administration.
- **Secrets** : jamais dans git en clair (Ansible Vault), jamais dans les journaux (`no_log`).

## Limites, à dire franchement

- **Pas de chiffrement au repos dans le cluster** : les volumes local-path (PostgreSQL, Loki, sauvegardes) sont des dossiers sur le disque des VM. Le chiffrement dépend de l'hébergeur (CloudStack de l'école), sans garantie connue. Seules les archives rapatriées sont chiffrées.
- **Événements d'administration Keycloak sans expiration** : Keycloak ne purge automatiquement que les événements de connexion. Une purge régulière des événements d'administration reste à mettre en place (console ou API d'administration).
- **Grafana ouvert en lecture à tout compte du realm** : un formateur ou un apprenant qui se connecterait à Grafana verrait les tableaux de bord (rôle `Viewer`). Restreindre la connexion au seul groupe `k8s-admins` (`allowed_groups`) est une amélioration à prévoir.
- **Discord** : service hors UE. Les messages ne contiennent pas de donnée personnelle, mais le canal n'est pas adapté à un service en production.
- **Durée de conservation des émargements** eux-mêmes : à fixer par l'établissement selon ses obligations envers les financeurs. Elle n'est pas appliquée par l'infrastructure.
- **Droits des personnes** (accès, rectification) : passent par l'application et par l'établissement. Une rectification ou un effacement n'atteint les copies qu'à leur remplacement : 7 jours environ dans le cluster, sans durée maximale garantie pour les archives rapatriées. Supprimer aussi les archives au-delà d'un âge fixé est une amélioration à prévoir.
