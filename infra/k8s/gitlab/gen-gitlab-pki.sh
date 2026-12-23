#!/usr/bin/env bash
# Issue the GitLab server certificate from the existing lab CA and create the
# `gitlab-tls` Secret in namespace `gitlab`.
#
# Security intent (AGENTS.md 4.1):
#   - TLS 1.3 preferred, TLS 1.2 minimum, ECDHE + AEAD ciphers only;
#   - the GitLab UI/API is HTTPS-only with a certificate signed by the lab CA;
#   - private keys stay root-only under /srv/lab/graylog-pki and never enter Git.
#
# Run on bob with passwordless sudo (namespace gitlab must exist):
#   sudo kubectl apply -f 00-namespace.yaml
#   bash gen-gitlab-pki.sh
set -euo pipefail

PKI=/srv/lab/graylog-pki
NAMESPACE=gitlab

if ! sudo test -f "$PKI/ca.crt" || ! sudo test -f "$PKI/ca.key"; then
  echo "ERROR: lab CA not found at $PKI (run infra/k8s/graylog/gen-pki.sh first)" >&2
  exit 2
fi

ensure_leaf() {
  local name="$1" cn="$2" ext="$3"
  if sudo test -f "$PKI/$name.crt" && sudo test -f "$PKI/$name.key"; then
    echo "Certificate $name already exists (leaving in place)"
    return 0
  fi
  local TMP
  TMP=$(mktemp -d)
  sudo openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out "$TMP/key.pem"
  sudo openssl req -new -key "$TMP/key.pem" -sha384 -subj "/CN=$cn" -out "$TMP/req.csr"
  printf '%s\n' "$ext" | sudo tee "$TMP/ext.cnf" >/dev/null
  sudo openssl x509 -req -in "$TMP/req.csr" -CA "$PKI/ca.crt" -CAkey "$PKI/ca.key" \
    -CAcreateserial -out "$TMP/crt.pem" -days 730 -sha384 -extfile "$TMP/ext.cnf"
  sudo install -m 600 -o root -g root "$TMP/key.pem" "$PKI/$name.key"
  sudo install -m 644 -o root -g root "$TMP/crt.pem" "$PKI/$name.crt"
  sudo rm -rf "$TMP"
  echo "Issued $name certificate (CN=$cn) signed by lab CA"
}

ensure_leaf gitlab gitlab.gitlab.svc.cluster.local "basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:gitlab,DNS:gitlab.gitlab,DNS:gitlab.gitlab.svc,DNS:gitlab.gitlab.svc.cluster.local,DNS:localhost,IP:127.0.0.1"

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
sudo cat "$PKI/ca.crt" > "$TMP/ca.crt"
sudo cat "$PKI/gitlab.crt" > "$TMP/gitlab.crt"
sudo cat "$PKI/gitlab.key" > "$TMP/gitlab.key"
sudo kubectl -n "$NAMESPACE" create secret generic gitlab-tls \
  --from-file=ca.crt="$TMP/ca.crt" \
  --from-file=gitlab.crt="$TMP/gitlab.crt" \
  --from-file=gitlab.key="$TMP/gitlab.key" \
  --dry-run=client -o yaml | sudo kubectl apply -f -
