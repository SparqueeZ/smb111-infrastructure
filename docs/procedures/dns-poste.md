# Procédure — Résoudre asgard.internal depuis un poste

Le poste (équipe ou jury) doit être connecté au VPN : le port 53/udp de l'IP d'administration n'est pas joignable depuis le Wi-Fi élèves. Windows envoie les noms en `.asgard.internal` au DNS interne (dnsmasq sur Odin) ; les autres noms gardent le DNS habituel.

## Windows

PowerShell **administrateur** :

```powershell
Add-DnsClientNrptRule -Namespace ".asgard.internal" -NameServers "10.0.50.31"
```

Vérification (PowerShell ordinaire). `nslookup` ignore les règles NRPT :

```powershell
Resolve-DnsName emarge.asgard.internal      # 10.0.50.33
```

Retrait (administrateur) :

```powershell
Get-DnsClientNrptRule | Where-Object Namespace -contains '.asgard.internal' | Remove-DnsClientNrptRule -Force
```

## Autre système (contrôle ponctuel)

```bash
dig @10.0.50.31 emarge.asgard.internal
```

Les adresses viennent de `terraform output` (`admin_ip`, `app_ip`). Si elles changent après une reconstruction, refaire la règle.
