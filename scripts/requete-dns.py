#!/usr/bin/env python3
"""Requête DNS de type A, en UDP, vers un serveur donné (sans dépendance).

Sert à verify.yml : contrôle que le DNS interne (dnsmasq sur Odin, port 53/udp de l'IP
d'administration) répond depuis le poste, indépendamment de la règle NRPT de Windows.

Usage : requete-dns.py <serveur> <nom>   → une adresse IPv4 par ligne ; code retour 1 sans réponse.
"""

import random
import socket
import struct
import sys


def main() -> int:
    serveur, nom = sys.argv[1], sys.argv[2]
    ident = random.randint(0, 0xFFFF)
    question = b"".join(bytes([len(p)]) + p.encode() for p in nom.rstrip(".").split(".")) + b"\0"
    requete = struct.pack("!HHHHHH", ident, 0x0100, 1, 0, 0, 0) + question + struct.pack("!HH", 1, 1)

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(3)
        try:
            s.sendto(requete, (serveur, 53))
            reponse, _ = s.recvfrom(512)
        except OSError as err:
            print(f"pas de réponse : {err}", file=sys.stderr)
            return 1

    rid, _, _, nb_reponses, _, _ = struct.unpack("!HHHHHH", reponse[:12])
    if rid != ident:
        return 1
    pos = 12 + len(question) + 4
    adresses = []
    for _ in range(nb_reponses):
        # Nom compressé (pointeur sur 2 octets) ou étiquettes.
        if reponse[pos] & 0xC0 == 0xC0:
            pos += 2
        else:
            while reponse[pos] != 0:
                pos += reponse[pos] + 1
            pos += 1
        rtype, _, _, longueur = struct.unpack("!HHIH", reponse[pos:pos + 10])
        pos += 10
        if rtype == 1 and longueur == 4:
            adresses.append(socket.inet_ntoa(reponse[pos:pos + 4]))
        pos += longueur
    print("\n".join(adresses))
    return 0 if adresses else 1


if __name__ == "__main__":
    sys.exit(main())
