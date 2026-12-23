# OpenTelemetry Collector Helm chart (`telemetry` namespace)

Helm chart for the `srv6ispcourse` OpenTelemetry Collector on `bob`. Release
`otel-collector`, namespace `telemetry`.

- `Chart.yaml`, `values.yaml` - chart metadata, image pin
  `otel/opentelemetry-collector-contrib:0.167.0`, resources and TLS secret name.
- `templates/10-otel-collector.yaml` - ConfigMap `otel-collector-config`,
  ClusterIP-only Service (`4317` gRPC, `4318` HTTP) and non-root read-only
  Deployment with mTLS-only OTLP receivers.
- `files/config.yaml` - collector pipeline (OTLP receivers with mTLS,
  `memory_limiter`, `debug` exporter; no backend store yet).
- `secret-requirements.yaml` - declares `otel-tls` (`ca.crt`,
  `otel-collector` server cert/key, `otel-client` client cert/key); provisioned
  by `../tools/provision_secrets.py` from the lab CA or imported existing
  Kubernetes/legacy PKI material.
- `verify-otel.sh` - repeatable verification (TLS 1.3/1.2, mTLS required,
  weak cipher rejection, plaintext rejection, test trace in collector logs).

## Deploy

Sync `infra/k8s` to `/home/cave/.clab/k8s` on bob, then:

```bash
sudo kubectl apply -f namespaces.yaml
sudo python3 tools/provision_secrets.py
sudo python3 tools/deploy_charts.py --only otel
sudo kubectl -n telemetry rollout status deploy/otel-collector --timeout=120s
bash otel/verify-otel.sh
```

Updating `files/config.yaml` requires `helm upgrade` (or
`kubectl -n telemetry rollout restart deploy/otel-collector`) to restart the
collector. Private keys stay in the `otel-tls` Secret and the local git-ignored
store; only the public CA (`../graylog/graylog-ca.crt`) is committed. See
`docs/opentelemetry.md` for client usage and evidence.
