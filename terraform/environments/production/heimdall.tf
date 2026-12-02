# ACL Heimdall : pare-feu du tier Asgard (lot 5), en remplacement de default_allow.
# Elle filtre ce qui entre dans le tier ou en sort. Les échanges entre nœuds (VXLAN,
# kubelet, etcd) restent dans le tier et ne traversent pas le routeur du VPC.
#
# Les adresses sources sont celles des clients : constaté sur Odin le 01/12/2026
# (100.126.x.x par le VPN, 10.0.40.x depuis l'école).
#
# UNE SEULE PLAGE PAR RÈGLE. Le routeur CloudStack (4.22, CsNetfilter.py) place chaque règle
# à une position comptée à raison d'une ligne par règle. Une règle à plusieurs plages produit
# plusieurs lignes iptables : les suivantes sont décalées et un « deny » peut passer avant une
# autorisation (SSH coupé le 02/12/2026).
#
# Pas de « deny » en entrée : la chaîne d'entrée du routeur se termine déjà par un DROP.
# En sortie, elle n'a pas de DROP final : le « deny » y est nécessaire.

locals {
  heimdall_ingress = concat(
    [for c in [var.vpn_cidr, var.school_cidr] : { port = "22", protocol = "tcp", cidr = c, description = "SSH vers Odin" }],
    # La source du tier couvre le routeur (10.35.10.1), qui relaie le load balancer.
    [for c in [var.vpn_cidr, var.school_cidr, var.tier_cidr] : { port = "80", protocol = "tcp", cidr = c, description = "HTTP vers Traefik" }],
    [for c in [var.vpn_cidr, var.school_cidr, var.tier_cidr] : { port = "443", protocol = "tcp", cidr = c, description = "HTTPS vers Traefik" }],
    [{ port = "6443", protocol = "tcp", cidr = var.vpn_cidr, description = "API Kubernetes, VPN seulement" }],
    [{ port = "53", protocol = "udp", cidr = var.vpn_cidr, description = "DNS interne, VPN seulement" }],
  )

  heimdall_egress = concat(
    [
      { port = "80", protocol = "tcp", cidr = "0.0.0.0/0", description = "HTTP : depots apt" },
      { port = "443", protocol = "tcp", cidr = "0.0.0.0/0", description = "HTTPS : registres, depots, webhook, hairpin" },
      { port = "123", protocol = "udp", cidr = "0.0.0.0/0", description = "NTP" },
    ],
    [for c in var.dns_egress_cidrs : { port = "53", protocol = "udp", cidr = c, description = "DNS du lab (UDP)" }],
    [for c in var.dns_egress_cidrs : { port = "53", protocol = "tcp", cidr = c, description = "DNS du lab (TCP)" }],
  )
}

resource "cloudstack_network_acl" "heimdall" {
  name        = "heimdall"
  description = "ACL du tier Asgard"
  vpc_id      = cloudstack_vpc.asgard.id
  project     = var.project
}

resource "cloudstack_network_acl_rule" "heimdall" {
  acl_id  = cloudstack_network_acl.heimdall.id
  project = var.project

  # Entrée : règles 10 à 190.
  dynamic "rule" {
    for_each = local.heimdall_ingress
    content {
      rule_number  = 10 * (rule.key + 1)
      description  = rule.value.description
      traffic_type = "ingress"
      action       = "allow"
      protocol     = rule.value.protocol
      port         = rule.value.port
      cidr_list    = [rule.value.cidr]
    }
  }

  # Sortie : règles 510 et suivantes.
  dynamic "rule" {
    for_each = local.heimdall_egress
    content {
      rule_number  = 500 + 10 * (rule.key + 1)
      description  = rule.value.description
      traffic_type = "egress"
      action       = "allow"
      protocol     = rule.value.protocol
      port         = rule.value.port
      cidr_list    = [rule.value.cidr]
    }
  }

  rule {
    rule_number  = 910
    description  = "Tout le reste est refuse en sortie"
    traffic_type = "egress"
    action       = "deny"
    protocol     = "all"
    cidr_list    = ["0.0.0.0/0"]
  }
}
