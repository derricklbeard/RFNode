#!/bin/sh
set -eu
cd /opt/coto
[ ! -e /var/lib/coto-done ] || exit 0
stage=/run/coto-install-stage
trap 'echo retry > "$stage"' EXIT
echo clock > "$stage"
echo 'COTO: waiting for network time synchronization'
tries=0
until [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null || true)" = yes ]; do
    if [ "$tries" -ge 60 ]; then
        echo 'COTO: clock unsynchronized after 5 minutes. No packages requested. Retry in 5 minutes.' >&2
        exit 75
    fi
    sleep 5
    tries=$((tries + 1))
done
echo 'COTO: clock synchronized. Starting package installation.'
echo installing > "$stage"
export DEBIAN_FRONTEND=noninteractive
if [ ! -x /opt/k6spx-coto/bench1/linbpq ]; then
    python3 build.py install
fi
install -d -m 0755 /usr/local/lib/coto
tar --no-same-owner --no-same-permissions -xzf private.tgz -C /usr/local/lib/coto
sh /usr/local/lib/coto/setup.sh
# Same software and provisioning release on a fresh image.
build=$(cat /opt/coto/BUILD)
case "$build" in ''|*[!0-9]*) exit 1;; esac
printf '{"installed":%d,"software":%d,"checked":%d}\n' "$build" "$build" "$(date +%s)" > /var/lib/coto-release.json.next
chmod 644 /var/lib/coto-release.json.next
mv /var/lib/coto-release.json.next /var/lib/coto-release.json
touch /var/lib/coto-done
trap - EXIT
rm -f "$stage"
