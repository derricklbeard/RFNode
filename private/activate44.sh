#!/bin/sh
set -eu
umask 077
cd /etc/wireguard
test ! -e wg44.conf || { echo 'Existing wg44.conf preserved';exit 1; }
systemctl is-active --quiet coto-guard
input=$(nft list chain inet coto private_input)
printf '%s\n' "$input" | grep -q 'policy drop;'
printf '%s\n' "$input" | grep -q 'iifname "wg44" drop'
nft list chain inet coto private_forward | grep -q 'policy drop;'
IFS= read -r key
printf '%s\n' "$key" | wg pubkey >/dev/null
case "$key" in *[!A-Za-z0-9+/=]*|'') exit 1;; esac
test "${#key}" = 44
cat >wg44.conf <<EOF
[Interface]
PrivateKey = $key
Address = 44.27.141.173/32
MTU = 1380
Table = off
FwMark = 44077
PostUp = ip -4 rule add priority 10439 fwmark 44077 lookup main
PreDown = ip -4 rule del priority 10439 fwmark 44077 lookup main
PostUp = ip -4 route add default dev %i src 44.27.141.173 table 44077
PostUp = ip -4 rule add priority 10440 fwmark 7701 lookup 44077
PostUp = ip -4 rule add priority 10441 from 44.27.141.173/32 lookup 44077
PreDown = ip -4 rule del priority 10441 from 44.27.141.173/32 lookup 44077
PreDown = ip -4 rule del priority 10440 fwmark 7701 lookup 44077

[Peer]
PublicKey = 9iLWtPOXEt52PjcL0b+L0dw65uZ4p4opI1zsOLQFUj4=
Endpoint = 44.27.230.1:44000
PersistentKeepalive = 20
AllowedIPs = 0.0.0.0/0
EOF
systemctl enable --now wg-quick@wg44
sleep 8
wg show wg44 latest-handshakes
