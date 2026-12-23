#!/usr/bin/env bash
# Verify the OpenTelemetry Collector in namespace `telemetry` on bob.
# Run on bob with passwordless sudo: bash verify-otel.sh
set -u
FAIL=0
pass() { echo "PASS: $*"; }
fail() { echo "FAIL: $*"; FAIL=1; }

echo "Date: $(date -u '+%Y-%m-%d %H:%M:%S UTC')"
echo "=== namespace, pod and service"
sudo kubectl -n telemetry get pods -o wide
sudo kubectl -n telemetry get svc otel-collector -o wide
sudo helm --kubeconfig /etc/rancher/k3s/k3s.yaml -n telemetry list -q | tr -d '\r' | grep -qx otel-collector \
  && pass "Helm release otel-collector deployed in namespace telemetry" || fail "Helm release otel-collector missing"
[ "$(sudo kubectl -n telemetry get deploy otel-collector -o jsonpath='{.metadata.labels.app\.kubernetes\.io/managed-by}')" = "Helm" ] \
  && pass "Deployment otel-collector is Helm-managed" || fail "Deployment otel-collector is not Helm-managed"
sudo kubectl -n telemetry get cm otel-collector-config >/dev/null && pass "ConfigMap otel-collector-config present" || fail "ConfigMap missing"
sudo kubectl -n telemetry get secret otel-tls >/dev/null && pass "Secret otel-tls present" || fail "Secret missing"
[ "$(sudo kubectl -n telemetry get deploy otel-collector -o jsonpath='{.spec.template.spec.containers[0].image}')" = "otel/opentelemetry-collector-contrib:0.167.0" ] \
  && pass "image pinned to otel/opentelemetry-collector-contrib:0.167.0" || fail "unexpected collector image"
[ "$(sudo kubectl -n telemetry get deploy otel-collector -o jsonpath='{.status.readyReplicas}')" = "1" ] \
  && pass "collector pod Ready" || fail "collector pod not Ready"
[ "$(sudo kubectl -n telemetry get svc otel-collector -o jsonpath='{.spec.type}')" = "ClusterIP" ] \
  && pass "Service is ClusterIP only" || fail "Service is not ClusterIP"
[ -z "$(sudo kubectl -n telemetry get deploy otel-collector -o jsonpath='{.spec.template.spec.hostNetwork}')" ] \
  && pass "no hostNetwork" || fail "hostNetwork set"
[ -z "$(sudo kubectl -n telemetry get deploy otel-collector -o jsonpath='{.spec.template.spec.containers[0].ports[?(@.hostPort)]}')" ] \
  && pass "no hostPort" || fail "hostPort set"

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
for f in ca.crt otel-client.crt otel-client.key otel-collector.crt; do
  sudo kubectl -n telemetry get secret otel-tls -o jsonpath="{.data.${f//./\\.}}" | base64 -d > "$TMP/$f"
done
IP=$(sudo kubectl -n telemetry get svc otel-collector -o jsonpath='{.spec.clusterIP}')
HOST=otel-collector.telemetry.svc.cluster.local
echo "service ClusterIP=$IP host=$HOST"

echo "=== TLS: OTLP HTTP (4318)"
CODE=$(curl -sS --max-time 5 --resolve "$HOST:4318:$IP" -o /dev/null -w '%{http_code}' "http://$HOST:4318/v1/traces" -H 'Content-Type: application/json' -d '{}' 2>/dev/null || true)
[ "$CODE" = "400" ] && pass "plain HTTP gets 400 (no plaintext OTLP)" || fail "plain HTTP returned $CODE"
OUT=$(curl -sS --max-time 5 --resolve "$HOST:4318:$IP" --cacert "$TMP/ca.crt" -o /dev/null -w '%{http_code}' "https://$HOST:4318/v1/traces" -H 'Content-Type: application/json' -d '{}' 2>&1 || true)
echo "$OUT" | grep -qiE 'certificate required|alert' && pass "TLS without client certificate is rejected" || fail "TLS without client cert was not rejected: $OUT"
CODE=$(curl -sS --max-time 5 --resolve "$HOST:4318:$IP" --cacert "$TMP/ca.crt" --cert "$TMP/otel-client.crt" --key "$TMP/otel-client.key" -o /dev/null -w '%{http_code}' -X POST "https://$HOST:4318/v1/traces" -H 'Content-Type: application/json' -d '{"resourceSpans":[{"resource":{"attributes":[{"key":"service.name","value":{"stringValue":"otel-verification"}}]},"scopeSpans":[{"scope":{"name":"verify"},"spans":[{"traceId":"5b8efff798038103d269b633813fc60c","spanId":"eee19b7ec3c1b174","name":"verify-span","kind":1,"startTimeUnixNano":"1735000000000000000","endTimeUnixNano":"1735000001000000000"}]}]}]}' 2>&1 || true)
[ "$CODE" = "200" ] && pass "mTLS OTLP/HTTP trace accepted (HTTP 200)" || fail "mTLS OTLP/HTTP trace failed: $CODE"
echo | openssl s_client -connect "$IP:4318" -CAfile "$TMP/ca.crt" -cert "$TMP/otel-client.crt" -key "$TMP/otel-client.key" -tls1_2 -cipher ECDHE-RSA-AES256-GCM-SHA384 -verify_return_error -servername "$HOST" 2>&1 | grep -q 'Verify return code: 0 (ok)' \
  && pass "TLS 1.2 ECDHE-RSA-AES256-GCM-SHA384 with client cert" || fail "TLS 1.2 GCM handshake failed"
echo | openssl s_client -connect "$IP:4318" -CAfile "$TMP/ca.crt" -cert "$TMP/otel-client.crt" -key "$TMP/otel-client.key" -tls1_2 -cipher ECDHE-RSA-AES128-SHA -verify_return_error -servername "$HOST" 2>&1 | grep -q 'Cipher is (NONE)' \
  && pass "TLS 1.2 CBC-SHA1 rejected" || fail "TLS 1.2 CBC-SHA1 was not rejected"

echo "=== TLS: OTLP gRPC (4317)"
echo | openssl s_client -connect "$IP:4317" -CAfile "$TMP/ca.crt" -cert "$TMP/otel-client.crt" -key "$TMP/otel-client.key" -alpn h2 -verify_return_error -servername "$HOST" 2>&1 | grep -q 'Verify return code: 0 (ok)' \
  && pass "gRPC port accepts TLS with client cert (ALPN h2)" || fail "gRPC TLS handshake failed"
echo | openssl s_client -connect "$IP:4317" -CAfile "$TMP/ca.crt" -tls1_2 -alpn h2 -verify_return_error -servername "$HOST" 2>&1 | grep -qiE 'certificate required|alert|bad certificate|handshake failure' \
  && pass "gRPC port requires a client certificate" || fail "gRPC port accepted a connection without client cert"

echo "=== debug exporter received the test trace"
sleep 6
sudo kubectl -n telemetry logs deploy/otel-collector --tail=40 | grep -q '"otelcol.component.id": "debug".*"spans": 1' \
  && pass "collector logs show debug exporter received 1 span" || fail "debug exporter log entry not found"
sudo kubectl -n telemetry logs deploy/otel-collector --tail=40 | grep -E '"otelcol.component.id": "debug"' | tail -2

echo "=== deprecation warnings in collector logs"
BAD=$(sudo kubectl -n telemetry logs deploy/otel-collector --tail=80 | grep -E 'Deprecated component|deprecated\.' || true)
[ -z "$BAD" ] && pass "no deprecation warnings in collector logs" || { echo "$BAD"; fail "collector logs contain deprecation warnings"; }
echo "=== expected TLS rejection log evidence from the negative checks above"
sudo kubectl -n telemetry logs deploy/otel-collector --tail=80 | grep -E 'TLS handshake error' | sed -E 's/"resource": \{[^}]*\}, //' | tail -5 || true

[ "$FAIL" -eq 0 ] && echo "RESULT: PASS" || echo "RESULT: FAIL"
exit "$FAIL"
