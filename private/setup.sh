#!/bin/sh
set -eu
cd /usr/local/lib/coto
chmod 755 /usr/local/lib/coto
find /usr/local/lib/coto -maxdepth 1 -type f -exec chmod 644 {} +
sh /usr/local/lib/coto/guard-install.sh
id coto-status >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin coto-status
if ! test -x /usr/sbin/nginx; then
 systemctl mask nginx.service
 apt-get -y --no-install-recommends install nginx
fi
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
sh /usr/local/lib/coto/local-cert.sh
visudo -cf coto-telnet.sudoers
install -m 0440 coto-telnet.sudoers /etc/sudoers.d/coto-telnet
install -m 0644 *.socket *.service /etc/systemd/system/
dpkg-query -W -f='${db:Status-Status}' libfftw3-single3 2>/dev/null | grep -qx installed || apt-get -y --no-install-recommends install libfftw3-single3
# Mercury HF, ARM64 console engine. Only ALSA is used, no sound server.
dpkg-query -W -f='${db:Status-Status}' libpulse0 2>/dev/null | grep -qx installed || apt-get -y --no-install-recommends install libpulse0
echo '4344eefabe434ba3f29e65cf7d05b05373251dedb3164d140cebaa48775eae2f  mercury' | sha256sum -c -
chmod 755 mercury
echo 'f1f3fde5ae759da289f8d472e992a87116d74c9ff8210bf47eb89cb650bd8c5c  ardopcf' | sha256sum -c -
chmod 755 ardopcf
command -v socat >/dev/null || apt-get -y --no-install-recommends install socat
for account in coto-profile coto-radio coto-network coto-meter coto-usage; do
 id "$account" >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin "$account"
done
install -d -m 0750 -o coto-profile -g www-data /var/lib/coto-profiles
if [ ! -e /var/lib/coto-profiles/profiles.json ]; then
 install -m 0640 -o coto-profile -g www-data profiles.json /var/lib/coto-profiles/profiles.next
 mv /var/lib/coto-profiles/profiles.next /var/lib/coto-profiles/profiles.json
fi
# Native ARM64 Xara (NR5P d4c1ef7), ALSA and opt-in registered speeds. The radio worker starts it on selection.
(
 cd /usr/local/lib/coto
 echo '217e77906c8f79e31a580d4109a7aeb802eca0db8a80c7174ea19409b0fc6c62  xara-arm64.tgz' | sha256sum -c -
 target=/usr/local/lib/coto-xara-d4c1ef7-live1
 install -d -m755 "$target" /usr/local/bin
 tar xzf xara-arm64.tgz --no-same-owner -m -C "$target"
 cd "$target"
 sha256sum -c SHA256SUMS
 chmod 755 xara xara-monitor
 for tool in xara xara-monitor; do
  ln -sfn "$target/$tool" "/usr/local/bin/$tool"
  "$target/$tool" --version
 done
)
python3 safari.py init
nginx -t -c /usr/local/lib/coto/safari-nginx.conf
nginx -t -c /usr/local/lib/coto/nginx.conf
# Account for IP traffic on the node's applications and network daemons.
while read -r unit; do
 install -Dm644 ip-accounting.conf "/etc/systemd/system/$unit.service.d/70-coto-traffic.conf"
done < ip-services
install -d -m0750 -o coto-usage -g www-data /var/lib/coto-usage
install -d -m0700 -o coto-meter -g www-data /var/lib/coto-meter
command -v iw >/dev/null || apt-get -y --no-install-recommends install iw
systemctl daemon-reload
systemctl enable --now linbpq.service coto-web.service coto-status.service
systemctl enable --now coto-password.socket coto-telnet.socket coto-safari coto-profiles coto-radio coto-network
systemctl enable --now coto-meter.service coto-usage.socket
systemctl restart coto-web.service
sh /usr/local/lib/coto/vpn.sh
