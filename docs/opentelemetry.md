# OpenTelemetry Collector on bob k3s

The `srv6ispcourse` lab runs an OpenTelemetry Collector beside the Graylog
(`logging`) and Prometheus/`snmp_exporter` (`monitoring`) stacks in the k3s
cluster on `bob` (`cave@10.2.0.3`). The Helm chart and verification script live
in `infra/k8s/otel/`; shared secret provisioning and chart deployment scripts
live in `infra/k8s/tools/`.

## Scope and security model

- **Image:** `otel/opentelemetry-collector-contrib:0.167.0`.
- **Namespace:** `telemetry`, Deployment `otel-collector`, one replica, `Recreate`.
- **Endpoints (in-cluster only):**
  - `otel-collector.telemetry.svc.cluster.local:4317` - OTLP gRPC
  - `otel-collector.telemetry.svc.cluster.local:4318` - OTLP HTTP
  - Service `otel-collector` is `ClusterIP` only, no NodePort, LoadBalancer,
    hostPort or hostNetwork. There is no UI or public listener.
- **Transport:** OTLP is **TLS only with mandatory mutual TLS**. The server
  certificate (`otel-collector`, CN/SAN
  `otel-collector.telemetry.svc.cluster.local`, `127.0.0.1`) and client
  certificate (`otel-client`) are signed by the lab CA from
  `/srv/lab/graylog-pki`. Plaintext OTLP is not exposed (plain HTTP gets 400;
  a TLS client without a certificate gets `certificate required`).
- **Crypto:** TLS 1.3 preferred, TLS 1.2 minimum; only
  `TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384` and
  `TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256` are configured. TLS 1.2 CBC-SHA1 is
  rejected. Internal collector telemetry metrics/traces are disabled, so there
  is no extra plaintext listener.
- **Container hardening:** runs as non-root uid/gid `10001`, read-only root
  filesystem with a `/tmp` emptyDir, all capabilities dropped, no privilege
  escalation, RuntimeDefault seccomp; resource requests/limits set; TCP
  probes against the TLS port.
- **Key custody:** only the public CA certificate is committed in
  `infra/k8s/graylog/graylog-ca.crt`; private keys stay in the root-only lab CA
  area (`/srv/lab/graylog-pki`) and the local git-ignored secret store
  (`infra/k8s/.secrets/`, mode 700/600), and are put into the `otel-tls` Secret
  by `infra/k8s/tools/provision_secrets.py` from the chart's
  `secret-requirements.yaml`.
- **Deployment:** Helm release `otel-collector` in namespace `telemetry` from
  `infra/k8s/otel/`; the migration adopted the existing Deployment, Service
  and ConfigMap into Helm with no pod restart.

## Pipelines (current)

- Receivers: `otlp` (gRPC 4317, HTTP 4318, both mTLS).
- Processors: `memory_limiter` (400 MiB limit).
- Exporters: `debug` (`verbosity: basic`) for traces, metrics and logs.
- **No trace/log store yet:** Tempo/Loki/Graylog ingestion for OTLP is not part
  of this stage, so the debug exporter logs received batches to the pod log and
  does not persist them. The pipelines are the single place to add a real
  exporter when a backend is available (keep the same mTLS receivers).

## Deploy on bob

Sync `infra/k8s/` to `/home/cave/.clab/k8s` on bob, then:

```bash
sudo kubectl apply -f /home/cave/.clab/k8s/namespaces.yaml
sudo python3 /home/cave/.clab/k8s/tools/provision_secrets.py
sudo python3 /home/cave/.clab/k8s/tools/deploy_charts.py --only otel
sudo kubectl -n telemetry rollout status deploy/otel-collector --timeout=120s
bash /home/cave/.clab/k8s/otel/verify-otel.sh
```

`provision_secrets.py` is idempotent: existing `otel-collector`/`otel-client`
certificates are imported/reused and the `otel-tls` Secret is only applied when
it differs from the local store. Updating `files/config.yaml` in the chart
requires `helm upgrade`; a changed ConfigMap alone does not restart the
collector, so run `sudo kubectl -n telemetry rollout restart deploy/otel-collector`
after a config change.

## Client usage

Extract the client material from the Secret on bob into a temporary directory
(never commit it):

```bash
TMP=$(mktemp -d)
for f in ca.crt otel-client.crt otel-client.key; do
  sudo kubectl -n telemetry get secret otel-tls \
    -o jsonpath="{.data.${f//./\\.}}" | base64 -d > "$TMP/$f"
done
```

Then send OTLP/HTTP over mTLS (from inside the cluster or from bob using the
Service ClusterIP):

```bash
curl --cacert "$TMP/ca.crt" --cert "$TMP/otel-client.crt" --key "$TMP/otel-client.key" \
  -H 'Content-Type: application/json' \
  -d @trace.json https://otel-collector.telemetry.svc.cluster.local:4318/v1/traces
```

For gRPC clients use `otel-collector.telemetry.svc.cluster.local:4317` with the
same CA and client certificate/key (`OTEL_EXPORTER_OTLP_ENDPOINT=https://...`,
`OTEL_EXPORTER_OTLP_CERTIFICATE`, `OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE`,
`OTEL_EXPORTER_OTLP_CLIENT_KEY`). Other k3s pods can also mount the same Secret
or a per-client certificate signed by the lab CA.

## Verification

Run `bash /home/cave/.clab/k8s/otel/verify-otel.sh` on bob. It checks the pod and
ClusterIP-only Service, rejects plaintext and client-less TLS, accepts a test
OTLP trace with the `otel-client` certificate over HTTP and gRPC, verifies TLS
1.2 ECDHE+AEAD, rejects CBC-SHA1, and confirms the collector debug log shows
the received span. Recorded output is in
`docs/evidence/opentelemetry-verification.out`.
