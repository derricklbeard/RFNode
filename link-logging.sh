#!/bin/sh
set -eu
install -d /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/80-coto.conf <<'EOF'
[Journal]
Storage=persistent
SystemMaxUse=48M
SystemMaxFileSize=4M
SystemKeepFree=256M
RuntimeMaxUse=8M
MaxRetentionSec=14day
SyncIntervalSec=2min
EOF
systemctl restart systemd-journald
journalctl --flush
