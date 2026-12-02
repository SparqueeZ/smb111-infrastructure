<#
.SYNOPSIS
  Attache l'ACL Heimdall au tier, vérifie les accès, et revient en arrière si l'un d'eux échoue.

.DESCRIPTION
  À lancer depuis le VPN, clés CloudStack chargées. Le retour arrière passe par l'API CloudStack,
  que l'ACL ne filtre pas.

.EXAMPLE
  .\scripts\attach-heimdall.ps1
#>
[CmdletBinding()]
param([string]$AdminIp = '10.0.50.31', [string]$AppIp = '10.0.50.33', [int]$WaitSeconds = 40)

$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..\terraform\environments\production')

function Test-Access {
    $ok = $true
    foreach ($t in @(@($AdminIp, 22), @($AdminIp, 6443), @($AppIp, 80), @($AppIp, 443))) {
        $c = New-Object Net.Sockets.TcpClient
        $open = $false
        try { $open = $c.ConnectAsync($t[0], $t[1]).Wait(6000) } catch { $open = $false } finally { $c.Close() }
        Write-Host ("  {0}:{1} {2}" -f $t[0], $t[1], $(if ($open) { 'ouvert' } else { 'FERME' }))
        if (-not $open) { $ok = $false }
    }
    $dns = $false
    try { $dns = [bool](Resolve-DnsName emarge.asgard.internal -Server $AdminIp -Type A -DnsOnly -ErrorAction Stop) } catch { $dns = $false }
    Write-Host ("  {0}:53/udp {1}" -f $AdminIp, $(if ($dns) { 'repond' } else { 'MUET' }))
    return ($ok -and $dns)
}

Write-Host 'Acces avant attachement :'
if (-not (Test-Access)) { throw 'Un acces echoue deja : rien n''a ete modifie.' }

terraform plan -var heimdall_attached=true -out heimdall-attach.tfplan
if ($LASTEXITCODE -ne 0) { throw 'Plan en echec : rien n''a ete modifie.' }
if ((Read-Host 'Plan conforme (0 add, 1 change, 0 destroy) ? Tapez oui pour attacher') -ne 'oui') { throw 'Abandon : rien n''a ete modifie.' }

terraform apply heimdall-attach.tfplan
$applied = ($LASTEXITCODE -eq 0)
if ($applied) {
    Write-Host "Attente $WaitSeconds s..."
    Start-Sleep -Seconds $WaitSeconds
    Write-Host 'Acces apres attachement :'
    if (Test-Access) { Write-Host 'Heimdall est attachee, tous les acces repondent.'; return }
}

Write-Warning 'Echec : retour a default_allow.'
terraform apply -auto-approve -var heimdall_attached=false
Start-Sleep -Seconds $WaitSeconds
Write-Host 'Acces apres retour arriere :'
[void](Test-Access)
