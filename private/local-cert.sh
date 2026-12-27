#!/bin/sh
set -eu
umask 077
cd /etc/coto-web
name=$1
ip=$2
# Arguments come only from provision.py after hostname and interface validation.
tmp=$(mktemp -d /run/coto-local.XXXXXX)
trap 'rm -f "$tmp"/*; rmdir "$tmp"' EXIT
if [ ! -s local-ca.der ]; then
    issuer=$(openssl rand -hex 8)
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 \
        -keyout "$tmp/ca.key" -out "$tmp/ca.pem" -subj "/CN=COTO Local Dashboard CA $issuer" \
        -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' -addext 'keyUsage=critical,keyCertSign,cRLSign'
    openssl x509 -in "$tmp/ca.pem" -outform DER -out "$tmp/ca.der"
    install -m 600 "$tmp/ca.key" issuer.key
    install -m 600 "$tmp/ca.der" local-ca.der
fi
openssl x509 -inform DER -in local-ca.der -out "$tmp/ca.pem"
if ! openssl verify -CAfile "$tmp/ca.pem" -verify_hostname "$name.local" cert.pem >/dev/null 2>&1 ||
   ! openssl verify -CAfile "$tmp/ca.pem" -verify_ip "$ip" cert.pem >/dev/null 2>&1; then
    openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
        -keyout "$tmp/key.pem" -subj "/CN=$name" -out "$tmp/site.csr"
    printf '%s\n' 'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature' \
        'extendedKeyUsage=serverAuth' "subjectAltName=DNS:$name.local,IP:$ip,IP:10.77.0.1,IP:127.0.0.1" > "$tmp/ext"
    openssl x509 -req -in "$tmp/site.csr" -CA "$tmp/ca.pem" -CAkey issuer.key \
        -set_serial "0x$(openssl rand -hex 16)" -days 365 -sha256 -extfile "$tmp/ext" -out "$tmp/site.pem"
    openssl verify -CAfile "$tmp/ca.pem" -verify_hostname "$name.local" "$tmp/site.pem"
    install -m 600 "$tmp/key.pem" key.pem
    install -m 644 "$tmp/site.pem" cert.pem
fi
install -m 644 local-ca.der /usr/local/lib/coto/COTO-local.cer
