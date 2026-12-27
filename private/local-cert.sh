#!/bin/sh
set -eu
umask 077
cd /etc/coto-web
if [ ! -s local-ca.der ]; then
    ip=$(ip -4 -o addr show wlan0 scope global | awk '{print $4}' | cut -d/ -f1 | head -1)
    test -n "$ip"
    test "$ip" != 192.168.50.1
    tmp=$(mktemp -d /run/coto-local.XXXXXX)
    trap 'rm -f "$tmp"/*; rmdir "$tmp"' EXIT
    issuer=$(openssl rand -hex 8)
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 730 \
        -keyout "$tmp/ca.key" -out "$tmp/ca.pem" -subj "/CN=COTO Local Dashboard CA $issuer" \
        -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' -addext 'keyUsage=critical,keyCertSign,cRLSign'
    openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
        -keyout "$tmp/key.pem" -subj /CN=coto.local -out "$tmp/site.csr"
    printf '%s\n' 'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature' \
        'extendedKeyUsage=serverAuth' "subjectAltName=DNS:coto.local,IP:$ip,IP:10.77.0.1,IP:127.0.0.1" > "$tmp/ext"
    openssl x509 -req -in "$tmp/site.csr" -CA "$tmp/ca.pem" -CAkey "$tmp/ca.key" \
        -CAcreateserial -days 365 -sha256 -extfile "$tmp/ext" -out "$tmp/site.pem"
    openssl verify -CAfile "$tmp/ca.pem" -verify_hostname coto.local "$tmp/site.pem"
    openssl x509 -in "$tmp/ca.pem" -outform DER -out "$tmp/ca.der"
    install -m 600 "$tmp/key.pem" key.pem
    install -m 644 "$tmp/site.pem" cert.pem
    install -m 600 "$tmp/ca.der" local-ca.next
    mv local-ca.next local-ca.der
fi
install -m 644 local-ca.der /usr/local/lib/coto/COTO-local.cer
