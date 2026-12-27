#!/bin/sh
# First boot can use an existing nft installation. Otherwise setup calls this
# immediately after the clock-gated package install supplies nftables.
set -eu
cd /usr/local/lib/coto
nft -c -f guard.nft
install -m 0644 coto-guard.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable coto-guard.service
systemctl reload-or-restart coto-guard.service
# A public image contains no management key. Retain operator-provisioned SSH.
if [ -s /home/coto/.ssh/authorized_keys ]; then systemctl enable --now ssh.service; fi
