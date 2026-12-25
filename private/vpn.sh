#!/bin/sh
set -eu
umask 077
install -d -m 0700 /etc/wireguard
cd /etc/wireguard
if [ ! -e wg0.conf ]; then
 server=$(wg genkey)
 phone=$(wg genkey)
 pub=$(printf '%s' "$server" | wg pubkey)
 peer=$(printf '%s' "$phone" | wg pubkey)
 cat > coto-phone.conf <<EOF
[Interface]
PrivateKey = $phone
Address = 10.77.0.2/32
MTU = 1280

[Peer]
PublicKey = $pub
AllowedIPs = 10.77.0.1/32
Endpoint = 44.27.141.173:51820
PersistentKeepalive = 25
EOF
 cat >wg0.conf <<EOF
[Interface]
PrivateKey = $server
Address = 10.77.0.1/24
ListenPort = 51820
MTU = 1280
FwMark = 7701

[Peer]
PublicKey = $peer
AllowedIPs = 10.77.0.2/32
EOF
fi
for iface in wg0 wg44; do
 dir=/etc/systemd/system/wg-quick@$iface.service.d
 mkdir -p "$dir"
 printf '[Unit]\nRequires=coto-guard.service\nAfter=coto-guard.service\n' > "$dir/coto.conf"
done
systemctl daemon-reload
systemctl enable --now wg-quick@wg0
