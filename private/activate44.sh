#!/bin/sh
# Canonical recovery template. Provision through Station settings only.
exit 1
cat >wg44.conf <<EOF
[Interface]
PrivateKey = $key
Address = $addr/32
MTU = $mtu
Table = off
FwMark = 44077
PostUp = ip -4 rule add priority 10439 fwmark 44077 lookup main
PreDown = ip -4 rule del priority 10439 fwmark 44077 lookup main
PostUp = ip -4 route add default dev %i src $addr table 44077
PostUp = ip -4 rule add priority 10440 fwmark 7701 lookup 44077
PostUp = ip -4 rule add priority 10441 from $addr/32 lookup 44077
PreDown = ip -4 rule del priority 10441 from $addr/32 lookup 44077
PreDown = ip -4 rule del priority 10440 fwmark 7701 lookup 44077

[Peer]
PublicKey = $peer
Endpoint = $endpoint
PersistentKeepalive = $keep
AllowedIPs = 0.0.0.0/0
EOF
