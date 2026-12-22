#!/usr/bin/env bash
# Generate the lab PKI for Graylog syslog-over-TLS (RFC 5425), Graylog HTTPS
# UI, and internal Graylog <-> OpenSearch / MongoDB TLS, and create the
# Kubernetes secrets consumed by the manifests.
#
# Security intent:
#   - TLS 1.3 preferred, TLS 1.2 minimum, AEAD ciphers only (AES-GCM/ChaCha20)
#   - ephemeral key exchange (X25519 / P-384 ECDHE), SHA-384 signatures
#   - no DES/3DES/SHA-1/static RSA key exchange/TLS 1.0-1.1
#   - CA/private keys stay on the host under /srv/lab/graylog-pki (root-only),
#     never in Git; only the public CA is copied for distribution.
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

# Additional node/admin certificates signed by the existing lab CA.  Kept
# separate from the base generation block so an existing lab PKI can gain the
# internal-transport certificates without replacing the CA or device trust.
ensure_leaf() {
  local name="$1" cn="$2" ext="$3"
  if sudo test -f "$PKI/$name.crt" && sudo test -f "$PKI/$name.key"; then
    return 0
  fi
  local TMP2
  TMP2=$(mktemp -d)
  sudo openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out "$TMP2/key.pem"
  sudo openssl req -new -key "$TMP2/key.pem" -sha384 -subj "/CN=$cn" -out "$TMP2/req.csr"
  printf '%s\n' "$ext" | sudo tee "$TMP2/ext.cnf" >/dev/null
  sudo openssl x509 -req -in "$TMP2/req.csr" -CA "$PKI/ca.crt" -CAkey "$PKI/ca.key" \
    -CAcreateserial -out "$TMP2/crt.pem" -days 730 -sha384 -extfile "$TMP2/ext.cnf"
  sudo install -m 600 -o root -g root "$TMP2/key.pem" "$PKI/$name.key"
  sudo install -m 644 -o root -g root "$TMP2/crt.pem" "$PKI/$name.crt"
  sudo rm -rf "$TMP2"
  echo "Issued $name certificate (CN=$cn) signed by lab CA"
}

ensure_leaf opensearch opensearch "basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth,clientAuth
subjectAltName=DNS:opensearch,DNS:opensearch.logging,DNS:opensearch.logging.svc,DNS:opensearch.logging.svc.cluster.local,DNS:localhost,IP:127.0.0.1"

ensure_leaf mongodb mongodb "basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:mongodb,DNS:mongodb.logging,DNS:mongodb.logging.svc,DNS:mongodb.logging.svc.cluster.local,DNS:localhost,IP:127.0.0.1"

ensure_leaf admin opensearch-admin "basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=clientAuth"

# Public material for device/client distribution (no private keys).
sudo install -m 644 -o root -g root "$PKI/ca.crt" /srv/lab/graylog-ca.crt
sudo install -m 644 -o root -g root "$PKI/client.crt" /srv/lab/graylog-client.crt
sudo ls -l "$PKI"
sudo openssl x509 -in "$PKI/tls.crt" -noout -subject -issuer -dates -ext subjectAltName

# Create/update the Kubernetes Secret used by the syslog input and Graylog HTTPS UI.
sudo kubectl -n "$NAMESPACE" create secret generic graylog-syslog-tls \
  --from-file=ca.crt="$PKI/ca.crt" \
  --from-file=tls.crt="$PKI/tls.crt" \
  --from-file=tls.key="$PKI/tls.key" \
  --dry-run=client -o yaml | sudo kubectl apply -f -

# Internal transport secret: OpenSearch node cert, MongoDB combined PEM,
# OpenSearch admin client cert (for securityadmin.sh maintenance).
TMP3=$(mktemp -d)
trap 'rm -rf "$TMP3"' EXIT
sudo cat "$PKI/ca.crt" > "$TMP3/ca.crt"
sudo cat "$PKI/opensearch.crt" > "$TMP3/opensearch.crt"
sudo cat "$PKI/opensearch.key" > "$TMP3/opensearch.key"
sudo cat "$PKI/mongodb.crt" > "$TMP3/mongodb.crt"
sudo cat "$PKI/mongodb.key" > "$TMP3/mongodb.key"
sudo cat "$PKI/mongodb.crt" "$PKI/mongodb.key" > "$TMP3/mongodb.pem"
sudo cat "$PKI/admin.crt" > "$TMP3/admin.crt"
sudo cat "$PKI/admin.key" > "$TMP3/admin.key"
sudo kubectl -n "$NAMESPACE" create secret generic graylog-internal-tls \
  --from-file=ca.crt="$TMP3/ca.crt" \
  --from-file=opensearch.crt="$TMP3/opensearch.crt" \
  --from-file=opensearch.key="$TMP3/opensearch.key" \
  --from-file=mongodb.crt="$TMP3/mongodb.crt" \
  --from-file=mongodb.key="$TMP3/mongodb.key" \
  --from-file=mongodb.pem="$TMP3/mongodb.pem" \
  --from-file=admin.crt="$TMP3/admin.crt" \
  --from-file=admin.key="$TMP3/admin.key" \
  --dry-run=client -o yaml | sudo kubectl apply -f -
