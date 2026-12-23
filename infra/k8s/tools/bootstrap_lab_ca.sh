#!/usr/bin/env bash
# Bootstrap the shared lab CA and the device/jump-PC mTLS client certificate.
#
# The CA and its private key stay root-only under /srv/lab/graylog-pki
# (mode 700). Only the public CA and the public client certificate are copied
# to /srv/lab for distribution to lab devices and the jump PC. Leaf
# certificates and Kubernetes Secrets are provisioned declaratively by
# tools/provision_secrets.py from each chart's secret-requirements.yaml.
#
# Idempotent: existing CA/client files are left untouched.
# Run on bob as a user with passwordless sudo: bash bootstrap_lab_ca.sh
set -euo pipefail

PKI=/srv/lab/graylog-pki
TMP=$(mktemp -d)
trap 'sudo rm -rf "$TMP"' EXIT

sudo mkdir -p "$PKI"
sudo chmod 700 "$PKI"

if sudo test -f "$PKI/ca.crt" && sudo test -f "$PKI/ca.key"; then
  echo "Lab CA already exists at $PKI (leaving it in place)"
else
  cd "$TMP"
  # CA: RSA 4096, SHA-384, CA-only constraints.
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out ca.key
  openssl req -x509 -new -key ca.key -sha384 -days 3650 \
    -subj "/CN=srv6ispcourse Graylog Lab CA" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -out ca.crt
  sudo install -m 600 -o root -g root ca.key "$PKI/ca.key"
  sudo install -m 600 -o root -g root ca.crt "$PKI/ca.crt"
  echo "Created lab CA at $PKI"
fi

if sudo test -f "$PKI/client.crt" && sudo test -f "$PKI/client.key"; then
  echo "Device/jump-PC client certificate already exists (leaving it in place)"
else
  cd "$TMP"
  sudo openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out client.key
  sudo openssl req -new -key client.key -sha384 -subj "/CN=srv6ispcourse-client" -out client.csr
  cat > client.ext <<'EOF'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=clientAuth
EOF
  sudo openssl x509 -req -in client.csr -CA "$PKI/ca.crt" -CAkey "$PKI/ca.key" \
    -CAcreateserial -out client.crt -days 730 -sha384 -extfile client.ext
  sudo install -m 600 -o root -g root client.key "$PKI/client.key"
  sudo install -m 644 -o root -g root client.crt "$PKI/client.crt"
  echo "Issued device/jump-PC client certificate (CN=srv6ispcourse-client)"
fi

# Public material for device/client distribution (no private keys).
sudo install -m 644 -o root -g root "$PKI/ca.crt" /srv/lab/graylog-ca.crt
sudo install -m 644 -o root -g root "$PKI/client.crt" /srv/lab/graylog-client.crt
sudo ls -l "$PKI"
