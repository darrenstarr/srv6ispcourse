#!/usr/bin/env bash
# Issue the OpenTelemetry Collector server and client certificates from the
# existing lab CA and create the `otel-tls` Secret in namespace `telemetry`.
#
# Security intent (AGENTS.md 4.1):
#   - TLS 1.3 preferred, TLS 1.2 minimum, ECDHE + AEAD ciphers only;
#   - OTLP ingestion requires mutual TLS: the collector presents a server
#     certificate signed by the lab CA and requires a client certificate from
#     the same CA;
#   - private keys stay root-only under /srv/lab/graylog-pki and never enter Git.
#
# Run on bob with passwordless sudo (namespace telemetry must exist):
#   sudo kubectl apply -f 00-namespace.yaml
#   bash gen-otel-pki.sh
set -euo pipefail

PKI=/srv/lab/graylog-pki
NAMESPACE=telemetry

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

ensure_leaf otel-collector otel-collector.telemetry.svc.cluster.local "basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:otel-collector,DNS:otel-collector.telemetry,DNS:otel-collector.telemetry.svc,DNS:otel-collector.telemetry.svc.cluster.local,DNS:localhost,IP:127.0.0.1"

ensure_leaf otel-client otel-client "basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=clientAuth"

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
sudo cat "$PKI/ca.crt" > "$TMP/ca.crt"
sudo cat "$PKI/otel-collector.crt" > "$TMP/otel-collector.crt"
sudo cat "$PKI/otel-collector.key" > "$TMP/otel-collector.key"
sudo cat "$PKI/otel-client.crt" > "$TMP/otel-client.crt"
sudo cat "$PKI/otel-client.key" > "$TMP/otel-client.key"
sudo kubectl -n "$NAMESPACE" create secret generic otel-tls \
  --from-file=ca.crt="$TMP/ca.crt" \
  --from-file=otel-collector.crt="$TMP/otel-collector.crt" \
  --from-file=otel-collector.key="$TMP/otel-collector.key" \
  --from-file=otel-client.crt="$TMP/otel-client.crt" \
  --from-file=otel-client.key="$TMP/otel-client.key" \
  --dry-run=client -o yaml | sudo kubectl apply -f -
