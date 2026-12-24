# Schémas d'Asgard

Projet SMB111 — Émarge · état au 24/12/2026. Chaque schéma porte sa légende. Les fichiers `.svg` sont les sources, à modifier ; les `.png` en sont l'image, pour le rapport.

## Schéma logique

![Schéma logique](schema-logique.png)

Il montre **quels composants existent et ce qu'ils se demandent**, sans adresses ni machines.

- **Une seule porte d'entrée.** Tout passe par Traefik, qui termine le HTTPS puis choisit le bon composant selon l'adresse demandée.
- **Keycloak gère les identités.** Émarge ne stocke aucun mot de passe : l'API vérifie chaque jeton avec les clés publiques de Keycloak. Grafana et `kubectl` utilisent les mêmes comptes.
- **Une base en deux exemplaires.** Les écritures vont sur la primaire, la réplique les suit. Si la primaire disparaît, la réplique prend sa place (D-19).
- **La charge règle le nombre de pods.** KEDA lit le nombre de signatures dans Prometheus et fait passer l'API de 2 à 4 pods (D-18).
- **Les pastilles montrent ce qui résiste à une panne.** « ×2 » : un exemplaire par worker. « ×1 » : un seul, donc une interruption possible. Odin est le principal point unique.

## Schéma réseau

![Schéma réseau](schema-reseau.png)

Il montre **où sont les machines et par où passe le trafic**.

- **Trois adresses publiques** : une pour l'administration (Odin), une pour l'application (load balancer vers Thor et Tyr), une pour les sorties.
- **Un filtre à l'entrée et à la sortie** : l'ACL Heimdall, sur le routeur Bifrost, n'autorise que les ports listés.
- **Trois réseaux emboîtés** : celui des VM (10.35.10.0/24), celui des pods (10.244.0.0/16) et celui des services (10.96.0.0/12). Les deux derniers n'existent que dans le cluster.

Le détail des flux, port par port, est dans la [matrice des flux](../security/matrice-flux.md).

## Mettre à jour un schéma

Modifier le `.svg`, puis refaire l'image avec Edge ou Chrome (taille : celle de l'attribut `viewBox`) :

```powershell
& "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --headless=new --window-size=1810,1080 --screenshot="C:\chemin\schema-logique.png" "file:///C:/chemin/schema-logique.svg"
```
