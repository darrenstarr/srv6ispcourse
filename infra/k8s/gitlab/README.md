# GitLab CE Helm chart (`gitlab` namespace)

Helm chart for GitLab CE `19.5.3` on `bob`, matching production Meridian
`a-gitlab` (CE 19.5.3). Release `gitlab`, namespace `gitlab`.

- `Chart.yaml`, `values.yaml` - chart metadata, image pin
  `gitlab/gitlab-ce:19.5.3-ce.0`, resources (8 CPU / 24 GiB limit for
  first-boot reconfigure/seeding), PVC sizes and probe settings.
- `templates/10-gitlab.yaml` - ConfigMap `gitlab-config`, PVCs `gitlab-config`
  (1Gi, `/etc/gitlab`), `gitlab-data` (30Gi, `/var/opt/gitlab`), `gitlab-logs`
  (2Gi, `/var/log/gitlab`) all with `helm.sh/resource-policy: keep`,
  ClusterIP-only Service `gitlab` (8443) and Deployment `gitlab` with HTTPS-only
  nginx, `/dev/shm` memory emptyDir and exec probes via the image's curl.
- `files/gitlab.rb` - declarative omnibus config seeded into `/etc/gitlab` by
  the init container: `external_url 'https://127.0.0.1:8443'`, TLS 1.2/1.3 with
  ECDHE+AES-GCM, Europe/Oslo timezone, bundled Prometheus disabled.
- `secret-requirements.yaml` - declares `gitlab-tls` (`ca.crt`, `gitlab.crt`,
  `gitlab.key`) and `gitlab-initial-root` (host-only
  `/home/cave/gitlab-root-password`, mode 600); provisioned by
  `../tools/provision_secrets.py`. No private keys or passwords in Git.
- `gitlab-tunnel.service` - loopback-only `127.0.0.1:8443` tunnel on bob.
- `verify-gitlab.sh` - repeatable verification (version/edition, PVCs,
  ClusterIP, Helm release, tunnel, HTTPS health/pages, TLS 1.3/1.2, weak
  crypto/plain HTTP rejection, other namespaces and 69 lab containers intact).

## Deploy

Sync `infra/k8s` to `/home/cave/.clab/k8s`, then:

```bash
sudo kubectl apply -f namespaces.yaml
sudo python3 tools/provision_secrets.py
sudo python3 tools/deploy_charts.py --only gitlab
sudo cp gitlab/gitlab-tunnel.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now gitlab-tunnel.service
sudo kubectl -n gitlab rollout status deploy/gitlab --timeout=900s
bash gitlab/verify-gitlab.sh
```

After a rollout, restart `gitlab-tunnel.service` if the port-forward was
attached to the previous pod. Root credentials live only on bob at
`/home/cave/gitlab-root-password` (mode 600; changing it later requires
`gitlab-rake "gitlab:password:reset[root]"`). SSH clone is not exposed; use
HTTPS through the tunnel. See `docs/gitlab.md` for access and evidence.
