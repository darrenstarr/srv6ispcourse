#!/usr/bin/env bash
# Generate the lab PKI for Graylog syslog-over-TLS (RFC 5425) and create the
# Kubernetes secret consumed by 30-graylog.yaml.
#
# Security intent:
#   - TLS 1.3 preferred, TLS 1.2 minimum, AEAD ciphers only (AES-GCM/ChaCha20)
#   - ephemeral key exchange (X25519 / P-384 ECDHE), SHA-384 signatures
#   - no DES/3DES/SHA-1/static RSA key exchange/TLS 1.0-1.1
#   - CA/private keys stay on the host under /srv/lab/graylog-pki (root-only),
#     never in Git; public CA and client cert are copied for distribution.
#
# Run on bob as a user with passwordless sudo: bash gen-pki.sh
set -euo pipefail

PKI=/srv/lab/graylog-pki
NAMESPACE=logging

sudo mkdir -p "$PKI"
sudo chmod 700 "$PKI"

if sudo test -f "$PKI/ca.crt" && sudo test -f "$PKI/tls.crt" && sudo test -f "$PKI/tls.key"; then
  echo "PKI already exists at $PKI (leaving it in place)"
else
  TMP=$(mktemp -d)
  trap 'rm -rf "$TMP"' EXIT
  cd "$TMP"

  # CA: RSA 4096, SHA-384, CA-only constraints.
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out ca.key
  openssl req -x509 -new -key ca.key -sha384 -days 3650 \
    -subj "/CN=srv6ispcourse Graylog Lab CA" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -out ca.crt

  # Server certificate for 172.20.32.1 and in-cluster names.
  # IOS XR requires an FQDN in CN and only FQDN SAN entries (plus optional IP
  # extension entries) matching the configured tls-hostname; use the in-cluster
  # FQDN as CN/SAN and keep 172.20.32.1/127.0.0.1 as IP SANs for other clients.
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out tls.key
  openssl req -new -key tls.key -sha384 -subj "/CN=graylog.logging.svc.cluster.local" -out tls.csr
  cat > server.ext <<'EOF'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:graylog.logging.svc.cluster.local,IP:172.20.32.1,IP:127.0.0.1
EOF
  openssl x509 -req -in tls.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
    -out tls.crt -days 730 -sha384 -extfile server.ext

  # Client certificate for mTLS-capable clients (key stays on bob).
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out client.key
  openssl req -new -key client.key -sha384 -subj "/CN=srv6ispcourse-client" -out client.csr
  cat > client.ext <<'EOF'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=clientAuth
EOF
  openssl x509 -req -in client.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
    -out client.crt -days 730 -sha384 -extfile client.ext

  rm -f tls.csr client.csr ca.srl
  sudo install -m 600 -o root -g root ca.key ca.crt tls.key tls.crt client.key client.crt "$PKI"/
  echo "PKI generated at $PKI"
fi

# Public material for device/client distribution (no private keys).
sudo install -m 644 -o root -g root "$PKI/ca.crt" /srv/lab/graylog-ca.crt
sudo install -m 644 -o root -g root "$PKI/client.crt" /srv/lab/graylog-client.crt
sudo ls -l "$PKI"
sudo openssl x509 -in "$PKI/tls.crt" -noout -subject -issuer -dates -ext subjectAltName

# Create/update the Kubernetes Secret used by 30-graylog.yaml.
sudo kubectl -n "$NAMESPACE" create secret generic graylog-syslog-tls \
  --from-file=ca.crt="$PKI/ca.crt" \
  --from-file=tls.crt="$PKI/tls.crt" \
  --from-file=tls.key="$PKI/tls.key" \
  --dry-run=client -o yaml | sudo kubectl apply -f -
