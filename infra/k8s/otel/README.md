# OpenTelemetry Collector on the bob k3s cluster

Manifests for the `srv6ispcourse` lab OpenTelemetry Collector (`telemetry`
namespace) on `bob`. It is an OTLP ingestion point beside the Graylog
(`logging`) and Prometheus/SNMP (`monitoring`) stacks.

- `00-namespace.yaml` - `telemetry` namespace.
- `gen-otel-pki.sh` - issues `otel-collector` and `otel-client` certificates from
  the existing lab CA (`/srv/lab/graylog-pki`) and creates the `otel-tls`
  Secret out of band. Private keys stay host-only root 600.
- `10-otel-collector.yaml` - `otel/opentelemetry-collector-contrib:0.167.0`,
  OTLP gRPC `4317` and OTLP HTTP `4318` with mandatory mTLS sourced from
  `otel-tls`, ClusterIP-only Service, non-root read-only container.
- `verify-otel.sh` - repeatable verification (TLS 1.3/1.2, mTLS required,
  weak cipher rejection, plaintext rejection, test trace in collector logs).

Current limitation: no Tempo/Loki backend exists in this lab yet, so the
collector's `debug` exporter logs received batches and nothing is persisted.
When a trace store is added, add its exporter to the pipelines in
`10-otel-collector.yaml` and keep the same mTLS receivers.

See `docs/opentelemetry.md` for deployment, endpoints, client certificate
handling and verification evidence.
