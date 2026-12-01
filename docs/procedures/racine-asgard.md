# Procédure — Installer la racine Asgard

La racine `Asgard Root CA` signe les certificats HTTPS de `*.asgard.internal`. L'installer supprime l'avertissement du navigateur. Elle ne peut signer que pour `asgard.internal` (contrainte de nom) : un certificat qu'elle signerait pour un autre domaine est refusé.

Fichier public : [asgard-root-ca.crt](../security/asgard-root-ca.crt). La clé privée reste dans le cluster.

Empreinte SHA-256 à vérifier avant l'installation :

```
98:8D:84:1C:55:1E:AF:D6:41:77:E3:48:71:A8:3F:ED:45:88:08:38:C4:6F:1D:B1:62:6B:31:E0:A6:A2:6B:CB
```

## Windows (Chrome, Edge)

PowerShell, sans droits d'administrateur, depuis la racine du dépôt :

```powershell
$c = [Security.Cryptography.X509Certificates.X509Certificate2]::new((Resolve-Path docs\security\asgard-root-ca.crt))
$c.GetCertHashString('SHA256')                                # doit correspondre à l'empreinte (sans les deux-points)
Import-Certificate -FilePath docs\security\asgard-root-ca.crt -CertStoreLocation Cert:\CurrentUser\Root
```

Firefox utilise les autorités de Windows si `security.enterprise_roots.enabled` vaut `true`.

## WSL Ubuntu

```bash
sudo cp docs/security/asgard-root-ca.crt /usr/local/share/ca-certificates/asgard-root-ca.crt
sudo update-ca-certificates
```

## Retrait

```powershell
Get-ChildItem Cert:\CurrentUser\Root | Where-Object Subject -like '*Asgard Root CA*' | Remove-Item
```

## Après une reconstruction du cluster

Une nouvelle racine est générée. Exporter de nouveau, mettre à jour le fichier et l'empreinte, puis réinstaller :

```bash
kubectl -n cert-manager get secret asgard-root-ca -o jsonpath='{.data.tls\.crt}' | base64 -d > docs/security/asgard-root-ca.crt
```
