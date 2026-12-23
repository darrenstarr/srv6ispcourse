# Monitoring on the bob k3s cluster

Manifests and helpers for the `srv6ispcourse` Prometheus + `snmp_exporter`
monitoring stack (`monitoring` namespace) on `bob`.

- `00-namespace.yaml` — `monitoring` namespace.
- `gen-monitoring-pki.sh` — issues Prometheus and snmp_exporter certificates from
  the existing lab CA (`/srv/lab/graylog-pki`) and creates the `monitoring-tls`
  secret (TLS + mTLS; private keys stay host-only).
- `render_monitoring_config.py` — builds `snmp.yml` (Secret
  `snmp-exporter-config`, credentials from the host-only
  `/home/cave/.clab/srv6ispcourse-secrets/snmpv3.json`) and `prometheus.yml`
  (ConfigMap `prometheus-config`) from the generated device inventory and
  `snmp-exporter/modules.yml`.
- `10-snmp-exporter.yaml` — `prom/snmp_exporter:v0.31.0`, HTTPS with mandatory
  verified client certificates, ClusterIP only.
- `20-prometheus.yaml` — `prom/prometheus:v3.17.0`, HTTPS UI/API, 15-day local
  TSDB (10 GiB PVC), scrapes snmp_exporter over mTLS.
- `snmp-exporter/modules.yml` — `lab_mib` module (system + IF-MIB) extracted
  from the upstream snmp_exporter v0.31.0 config.
- `prometheus-tunnel.service` — loopback-only `127.0.0.1:9090` tunnel on bob.

Device SNMPv3 configuration is performed from the lab repository by
`labs/srv6ispcourse/scripts/provision_snmpv3.py` (see `docs/monitoring.md` and
`docs/verification.md`). Credentials and private keys never enter Git.
