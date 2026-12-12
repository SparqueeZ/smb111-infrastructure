# Vérification de la plateforme Asgard

12/12/2026 21:35:03, verify.yml (lot 9) : 14 contrôles OK sur 14.

| Domaine | Contrôle | Résultat | Détail |
|---|---|---|---|
| Nœuds | Trois nœuds Ready | OK | odin-cp-01 Ready=True, thor-wk-01 Ready=True, tyr-wk-02 Ready=True |
| Nœuds | Aucun nœud en maintenance (cordon) | OK | aucun |
| Pods | Aucun pod en échec | OK | aucun (50 pods) |
| Pods | Émarge répond par Traefik, 4 pods (API et web) en route | OK | API : HTTP 401, 4 pods |
| Certificats | Certificats cert-manager prêts, plus de 14 jours | OK | identity/auth 2027-03-03, emarge/emarge 2027-03-08, monitoring/grafana 2027-03-08, cert-manager/asgard-intermediate-ca 2029-11-30, cert-manager/asgard-root-ca 2036-11-28 |
| Certificats | Certificats kubeadm, plus de 30 jours | OK | le plus proche : admin.conf, 334 jours |
| Exposition | Ports attendus ouverts, ports internes fermés (depuis le poste) | OK | ouverts : 10.0.50.31:22 10.0.50.31:6443 10.0.50.33:80 10.0.50.33:443 ; fermés : 10.0.50.31:2379 10.0.50.31:10250 10.0.50.31:5432 10.0.50.33:22 10.0.50.33:9100 10.0.50.33:30000 |
| Exposition | DNS interne (53/udp) | OK | emarge.asgard.internal → 10.0.50.33 |
| RBAC | Liaisons des groupes Keycloak présentes | OK | oidc-k8s-admins, oidc-k8s-lecteurs |
| RBAC | Droits des groupes conformes (kubectl auth can-i) | OK | k8s-lecteurs list pods : yes, k8s-lecteurs delete pods : no, k8s-admins delete nodes : yes |
| Sauvegardes | Sauvegarde PostgreSQL réussie depuis moins de 26 h | OK | il y a 0.2 h |
| Sauvegardes | Instantané etcd de moins de 26 h | OK | 3 instantané(s) sur Odin, le plus récent il y a 0.2 h |
| Sauvegardes | Archive chiffrée rapatriée sur le poste | OK | asgard-2026-12-12T202136Z.tar.gpg (1 archive(s)) |
| Sauvegardes | Aucune sauvegarde en clair oubliée sur Odin | OK | rien |
