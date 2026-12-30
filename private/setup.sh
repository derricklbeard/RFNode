#!/bin/sh
set -eu
cd /usr/local/lib/coto
chmod 755 /usr/local/lib/coto
find /usr/local/lib/coto -maxdepth 1 -type f -exec chmod 644 {} +
sh /usr/local/lib/coto/guard-install.sh
id coto-status >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin coto-status
# The guard is active before installing the web server. Keep retries idempotent.
install_runtime() {
 set --
 if ! command -v nginx >/dev/null; then
  systemctl mask nginx.service
  set -- "$@" nginx
 fi
 # FFT via ctypes and Mercury's linked PulseAudio client library (no server).
 for pkg in libfftw3-single3 libpulse0 avahi-utils; do
  if [ "$(dpkg-query -W -f='${db:Status-Status}' "$pkg" 2>/dev/null)" != installed ]; then
   set -- "$@" "$pkg"
  fi
 done
 for pkg in socat iw; do
  command -v "$pkg" >/dev/null || set -- "$@" "$pkg"
 done
 if [ "$#" -gt 0 ]; then
  apt-get -y --no-install-recommends --no-remove install "$@"
 fi
}
install_runtime
id coto-bpq >/dev/null 2>&1 || useradd --system --home-dir /var/lib/linbpq --shell /usr/sbin/nologin coto-bpq
install -d -o coto-bpq -g coto-bpq -m 0750 /var/lib/linbpq /var/lib/linbpq/HTML
if [ ! -e /var/lib/linbpq/bpq32.cfg ]; then
 install -o coto-bpq -g coto-bpq -m 0640 bpq32.cfg /var/lib/linbpq/
fi
if [ ! -e /var/lib/linbpq/UIUtil.cfg ]; then
 install -o coto-bpq -g coto-bpq -m 0640 /opt/coto/UIUtil.cfg /var/lib/linbpq/
fi
python3 -m zipfile -e html.zip /var/lib/linbpq/HTML
install -d -m 0750 -g www-data /etc/coto-web
if [ ! -s /etc/coto-web/users ]; then
 python3 -IB login.py reset
fi
python3 -IB provision.py setup
visudo -cf coto-telnet.sudoers
install -m 0440 coto-telnet.sudoers /etc/sudoers.d/coto-telnet
install -m 0644 *.socket *.service /etc/systemd/system/
echo '4344eefabe434ba3f29e65cf7d05b05373251dedb3164d140cebaa48775eae2f  mercury' | sha256sum -c -
chmod 755 mercury
echo 'f1f3fde5ae759da289f8d472e992a87116d74c9ff8210bf47eb89cb650bd8c5c  ardopcf' | sha256sum -c -
chmod 755 ardopcf
for account in coto-profile coto-radio coto-network coto-meter coto-usage; do
 id "$account" >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin "$account"
done
install -d -m 0750 -o coto-profile -g www-data /var/lib/coto-profiles
if [ ! -e /var/lib/coto-profiles/profiles.json ]; then
 install -m 0640 -o coto-profile -g www-data profiles.json /var/lib/coto-profiles/profiles.next
 mv /var/lib/coto-profiles/profiles.next /var/lib/coto-profiles/profiles.json
fi
# Native ARM64 Xara (NR5P d4c1ef7), ALSA and opt-in registered speeds. The radio worker starts it on selection.
echo '34f1c378b8720efc4e5f676209cd82cb7021eb53860b1f7a212933be0ab0956b  xara' | sha256sum -c -
chmod 755 xara
install -d -m755 /usr/local/bin
ln -sfn /usr/local/lib/coto/xara /usr/local/bin/xara
/usr/local/bin/xara --version
python3 safari.py init
nginx -t -c /usr/local/lib/coto/safari-nginx.conf
nginx -t -c /usr/local/lib/coto/nginx.conf
# Account for IP traffic on the node's applications and network daemons.
while read -r unit; do
 install -Dm644 ip-accounting.conf "/etc/systemd/system/$unit.service.d/70-coto-traffic.conf"
done < ip-services
install -d -m0750 -o coto-usage -g www-data /var/lib/coto-usage
install -d -m0700 -o coto-meter -g www-data /var/lib/coto-meter
systemctl daemon-reload
systemctl enable coto-update-recovery.service
systemctl enable --now coto-software.socket
systemctl enable --now linbpq.service coto-status.service
systemctl enable --now coto-provision.socket coto-password.socket coto-stream.socket coto-telnet.socket coto-safari coto-profiles coto-radio coto-network
systemctl enable --now coto-meter.service coto-usage.socket
systemctl enable coto-web.service
systemctl restart coto-web.service
sh /usr/local/lib/coto/vpn.sh
