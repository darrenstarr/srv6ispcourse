# Graylog Helm chart (`logging` namespace)

Helm chart for the srv6ispcourse Graylog log stack (Graylog 6.3.15 +
OpenSearch 2.19.9 + MongoDB 7.0) on `bob` (`cave@10.2.0.3`). Release `graylog`,
namespace `logging`.

- `Chart.yaml`, `values.yaml` - chart metadata and tunables (images, resources,
  PVC sizes, syslog external IP 172.20.32.1).
- `templates/` - MongoDB StatefulSet/Service, OpenSearch ConfigMap/Service/
  StatefulSet, Graylog Services/Deployment/PVC.
- `files/opensearch.yml` - OpenSearch security/TLS configuration.
- `secret-requirements.yaml` - declares `graylog-syslog-tls`,
  `graylog-internal-tls`, `graylog-db-auth` and `graylog-secrets`; provisioned
  by `../tools/provision_secrets.py` from the lab CA
  (`/srv/lab/graylog-pki`), existing Kubernetes Secrets and the host-only
  `/home/cave/graylog-admin-password` (mode 600). No keys or passwords in Git.
- `provision_internal_auth.py` - reads the `graylog-db-auth` Secret and ensures
  the MongoDB `graylog` user exists (safe to re-run after a fresh Mongo PVC).
- `bootstrap_graylog.py` - idempotent Graylog REST bootstrap (TLS input, index
  set, stream, dashboard) via the HTTPS loopback tunnel.
- `graylog-tunnel.service` - loopback-only `127.0.0.1:9000` tunnel on bob.
- `graylog-ca.crt` - public lab CA certificate used by the lab generator for
  the IOS-XE trustpoint fingerprint (no private key).

## Security intent (encryption first)

Per `AGENTS.md` 4.1:

- Syslog uses **syslog over TLS (RFC 5425)** on `172.20.32.1:6514`; no
  plaintext UDP/TCP 514/1514 listener exists.
- TLS 1.3 preferred, TLS 1.2 minimum, ephemeral ECDHE + AEAD only; no
  DES/3DES/SHA-1/CBC-SHA1/static RSA/TLS 1.0-1.1.
- Graylog UI/API, Graylog<->OpenSearch and Graylog<->MongoDB all use verified
  TLS and authentication; OpenSearch/MongoDB are ClusterIP-only.
- No NodePort, LoadBalancer, hostPort or hostNetwork. The only non-loopback
  Service address is the existing `graylog-syslog` externalIP
  `172.20.32.1:6514` on the containerlab bridge.

## Deploy and operate

Sync `infra/k8s` to `/home/cave/.clab/k8s` on bob, then from there:

```bash
sudo kubectl apply -f namespaces.yaml
sudo bash tools/bootstrap_lab_ca.sh          # fresh host only; keeps existing CA
sudo python3 tools/provision_secrets.py      # imports existing secrets on first run
sudo python3 tools/deploy_charts.py --only graylog
sudo kubectl -n logging rollout status statefulset/mongodb --timeout=120s
sudo python3 graylog/provision_internal_auth.py
sudo kubectl -n logging rollout status statefulset/opensearch --timeout=180s
sudo kubectl -n logging rollout status deploy/graylog --timeout=180s
sudo python3 graylog/bootstrap_graylog.py \
  --password-file /home/cave/graylog-admin-password --ca-file /srv/lab/graylog-ca.crt
```

The existing rollout's data is preserved on its PVCs (`graylog-data`,
`data-mongodb-0`, `data-opensearch-0`); the Helm migration used
`--take-ownership` without recreating any PVC or pod. See `docs/graylog.md`
for access, TLS/PKI details, rotation, device configuration and verification.
