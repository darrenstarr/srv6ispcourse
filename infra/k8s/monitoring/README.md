# Monitoring Helm chart (`monitoring` namespace)

Helm chart for the srv6ispcourse Prometheus + `snmp_exporter` stack on `bob`.
Release `monitoring`, namespace `monitoring`.

- `Chart.yaml`, `values.yaml` - chart metadata and tunables (images, resources,
  retention, PVC size 10Gi).
- `templates/10-snmp-exporter.yaml` - ConfigMap `snmp-exporter-web-config`,
  Service and Deployment `snmp-exporter` (mTLS, ClusterIP only).
- `templates/20-prometheus.yaml` - ConfigMaps `prometheus-web-config` and
  `prometheus-config`, Service/Deployment `prometheus`, PVC `prometheus-data`
  (`helm.sh/resource-policy: keep`).
- `files/snmp-exporter-web-config.yml`, `files/prometheus-web-config.yml` -
  static TLS server/client-auth settings.
- `files/prometheus.yml` and `files/snmp.yml` - **generated, git-ignored** by
  `render_monitoring_config.py` from the device inventory and host-only
  `/home/cave/.clab/srv6ispcourse-secrets/snmpv3.json`.
- `secret-requirements.yaml` - declares `monitoring-tls` (lab-CA certs for
  Prometheus and snmp_exporter) and `snmp-exporter-config` (generated
  `files/snmp.yml`); provisioned by `../tools/provision_secrets.py`.
- `render_monitoring_config.py` - renders the two generated files; it no longer
  calls kubectl.
- `snmp-exporter/modules.yml` - `lab_mib` module definitions.
- `prometheus-tunnel.service` - loopback-only `127.0.0.1:9090` tunnel on bob.

## Deploy

Sync `infra/k8s` to `/home/cave/.clab/k8s` on bob, then:

```bash
sudo kubectl apply -f namespaces.yaml
sudo python3 monitoring/render_monitoring_config.py
sudo python3 tools/provision_secrets.py
sudo python3 tools/deploy_charts.py --only monitoring
sudo kubectl -n monitoring rollout status deploy/snmp-exporter --timeout=120s
sudo kubectl -n monitoring rollout status deploy/prometheus --timeout=120s
sudo cp monitoring/prometheus-tunnel.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now prometheus-tunnel.service
```

After changing devices or SNMP credentials, re-run
`monitoring/render_monitoring_config.py`, `tools/provision_secrets.py`, then
`sudo kubectl -n monitoring rollout restart deploy/snmp-exporter deploy/prometheus`.
All Services stay ClusterIP; no plaintext listeners; SNMPv3 credentials and
private keys never enter Git. See `docs/monitoring.md` for security model,
queries and verification.
