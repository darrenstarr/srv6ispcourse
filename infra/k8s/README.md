# Kubernetes stacks on bob (`srv6ispcourse`)

The lab services run in k3s on `bob` (`cave@10.2.0.3`) as five local Helm
charts. Every chart keeps the existing ClusterIP/loopback-only security model
and the encryption-first policy in `AGENTS.md` 4.1.

| Directory | Release / namespace | Purpose |
| :--- | :--- | :--- |
| `graylog/` | `graylog` / `logging` | Graylog 6.3.15 + OpenSearch 2.19.9 + MongoDB 7.0 (TLS syslog 6514) |
| `monitoring/` | `monitoring` / `monitoring` | Prometheus 3.17.0 + snmp_exporter 0.31.0 (mTLS) |
| `otel/` | `otel-collector` / `telemetry` | OpenTelemetry Collector 0.167.0 (mTLS OTLP) |
| `mdtgateway/` | `mdt-gateway` / `telemetry` | `meridianciscomdt` gNMI-to-OTLP gateway (mTLS gNMI + mTLS OTLP) |
| `gitlab/` | `gitlab` / `gitlab` | GitLab CE 19.5.3 (HTTPS 8443) |

`namespaces.yaml` creates the four namespaces. Supporting helper scripts are
kept next to the chart they serve; scripts shared by all charts live in
`tools/`.

## Secrets and certificates

Secrets and private keys are never committed and are not rendered by Helm.
Each chart declares what it needs in `secret-requirements.yaml`; the
provisioner reads those declarations and reconciles them with Kubernetes:

```bash
sudo python3 /home/cave/.clab/k8s/tools/provision_secrets.py
sudo python3 /home/cave/.clab/k8s/tools/provision_secrets.py --check
```

Supported requirement types in `secret-requirements.yaml`:

- `lab-ca-cert` - public CA certificate from `/srv/lab/graylog-pki/ca.crt`.
- `lab-ca-leaf` - a certificate/key pair signed by the lab CA (RSA 4096,
  SHA-384, explicit SANs/EKU). `keyKey` names the private key key.
- `concat` - concatenate existing keys in the same Secret (e.g.
  `mongodb.pem`).
- `random` - random credential (`hex` or `base64`).
- `host-file` - copy of a host-only file (default mode 600); generated if
  missing.
- `sha256` - SHA-256 hex digest of a host-only file (trailing whitespace
  stripped).
- `template` - template rendered from other keys, with optional `bcrypt`
  variables.
- `literal` - fixed non-secret content.
- `file` - copy of a generated chart file (e.g. `monitoring/files/snmp.yml`).

The provisioner keeps a local copy of every secret under `infra/k8s/.secrets/`
(mode 700 directories, mode 600 files, git-ignored). On first run it **imports**
existing Kubernetes Secrets (and existing lab-CA leaf files from
`/srv/lab/graylog-pki`) into the local store instead of rotating them. It only
generates what is missing, then applies Kubernetes Secrets with `kubectl apply`.
The lab CA itself and the device/jump-PC client certificate are bootstrapped
separately by `tools/bootstrap_lab_ca.sh`; the CA private key stays root-only on
bob and never enters Git or the local secret store. Vault is not used yet; the
store is the local stand-in. `tools/test_provision_secrets.sh` self-tests all
requirement types against a temporary root (no Kubernetes changes).

## Deploy and migrate

On `bob`, sync this directory to `/home/cave/.clab/k8s`, bootstrap the lab CA
(only needed on a fresh host), render the generated monitoring config, then
provision secrets and upgrade the charts:

```bash
sudo kubectl apply -f /home/cave/.clab/k8s/namespaces.yaml
sudo bash /home/cave/.clab/k8s/tools/bootstrap_lab_ca.sh
sudo python3 /home/cave/.clab/k8s/monitoring/render_monitoring_config.py
sudo python3 /home/cave/.clab/k8s/tools/provision_secrets.py
sudo python3 /home/cave/.clab/k8s/tools/deploy_charts.py
sudo python3 /home/cave/.clab/k8s/tools/provision_secrets.py --check
```

`deploy_charts.py` runs `helm upgrade --install --take-ownership --namespace
<ns> <chart> <dir>` for each chart. `--take-ownership` (Helm 3.17+) lets an
existing `kubectl`-managed deployment be adopted into a Helm release without
recreating namespaces, Services, PVCs or pods. The first migration took a ZFS
snapshot (`vmpool/lab@srv6-k8s-pre-helm-20261223`) and exported the pre-migration
resources to `/srv/lab/backups/k8s-pre-helm-20261223/resources.yaml`; no PVC
was deleted or recreated. All chart PVCs carry `helm.sh/resource-policy: keep`
so a future `helm uninstall` cannot delete lab data.

## Access from the workstation

All Services stay ClusterIP; systemd loopback tunnels on bob expose only
`127.0.0.1` ports, reached through SSH:

```bash
ssh -L 9000:127.0.0.1:9000 -L 9090:127.0.0.1:9090 -L 8443:127.0.0.1:8443 cave@10.2.0.3
```

- Graylog HTTPS: <https://127.0.0.1:9000/>
- Prometheus HTTPS: <https://127.0.0.1:9090/>
- GitLab HTTPS: <https://127.0.0.1:8443/>

Trust `/srv/lab/graylog-ca.crt` (public lab CA) for all three.
