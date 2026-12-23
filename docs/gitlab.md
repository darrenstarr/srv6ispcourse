# GitLab CE on bob k3s

The `srv6ispcourse` lab runs a GitLab CE server in the k3s cluster on `bob`
(`cave@10.2.0.3`), in namespace `gitlab`. It mirrors the production Meridian
GitLab CE version (`a-gitlab`, `19.5.3`) while following the lab's
encryption-first policy (`AGENTS.md` 4.1). The Helm chart, secret requirements
and verification script live in `infra/k8s/gitlab/`; shared secret provisioning
and chart deployment scripts live in `infra/k8s/tools/`.

## Scope

- **Image:** `gitlab/gitlab-ce:19.5.3-ce.0` (same CE version as production
  `a-gitlab`, confirmed from `/opt/gitlab/embedded/service/gitlab-rails/VERSION`).
- **Namespace:** `gitlab`; Helm release `gitlab` from `infra/k8s/gitlab/`,
  Deployment `gitlab`, one replica, `Recreate`.
- **Services:** only `gitlab` ClusterIP on port 8443 (HTTPS). Bundled
  PostgreSQL, Redis, Gitaly, Puma, Sidekiq and nginx run inside the pod on
  local/unix sockets; no database or Redis Service is exposed. There is no
  NodePort, LoadBalancer, hostPort or hostNetwork.
- **Storage:** three local-path PVCs under `/srv/lab/k3s/storage`:
  - `gitlab-config` 1 GiB -> `/etc/gitlab` (`gitlab.rb` and
    `gitlab-secrets.json`, which must persist or encrypted DB data is lost)
  - `gitlab-data` 30 GiB -> `/var/opt/gitlab` (repositories, PostgreSQL,
    backups)
  - `gitlab-logs` 2 GiB -> `/var/log/gitlab`
  - all three PVCs carry `helm.sh/resource-policy: keep` so a Helm uninstall
    cannot delete the data; the Helm migration adopted the existing PVCs with
    their original volume names/UUIDs and did not recreate or restart pods.
- **Resources:** requests 2 CPU / 4 GiB, limits 8 CPU / 24 GiB. The first-boot
  reconfigure/database seeding exceeded 8 GiB and was OOMKilled; steady state is
  much smaller. A 1 GiB memory-backed `/dev/shm` is mounted because the
  container default (64 MiB) fills with `prometheus-client-mmap` metric files.
- **Bundled monitoring:** `prometheus_monitoring['enable'] = false`; the lab
  already has its own Prometheus/SNMP/OTel stack and the bundled Prometheus
  cannot list cluster nodes without an extra ClusterRole.

## Security model

- **HTTPS only:** `external_url 'https://127.0.0.1:8443'`; nginx listens on
  TLS port 8443 only (`listen_https = true`, `redirect_http_to_https = false`).
  Plain HTTP on 8443 is rejected.
- **Certificate:** `gitlab` leaf signed by the existing lab CA
  (`/srv/lab/graylog-pki`), CN/SAN `gitlab.gitlab.svc.cluster.local` with
  `localhost` and `127.0.0.1` IP SAN. Stored in the out-of-band `gitlab-tls`
  Secret; private key remains root-only on bob and in Kubernetes, never Git.
- **Crypto:** TLS 1.3 preferred, TLS 1.2 minimum; only
  `ECDHE-RSA-AES256-GCM-SHA384` and `ECDHE-RSA-AES128-GCM-SHA256` are
  configured. TLS 1.2 CBC-SHA1 and TLS 1.1 are rejected.
- **Access:** `gitlab-tunnel.service` on bob port-forwards
  `127.0.0.1:8443` to `svc/gitlab`; nothing binds a non-loopback host address.
  From the workstation:

  ```bash
  ssh -L 8443:127.0.0.1:8443 cave@10.2.0.3
  # then open https://127.0.0.1:8443/
  ```

  Trust `/srv/lab/graylog-ca.crt` (also available at
  `/srv/lab/graylog-pki/ca.crt` on bob) or use `curl --cacert`. Git over HTTPS
  works through the same tunnel; SSH clone is not exposed (use HTTPS clone URLs).
- **Root credentials:** `secret-requirements.yaml` declares the host-only
  `/home/cave/gitlab-root-password` (mode 600, generated if missing) and the
  `gitlab-initial-root` Secret; `tools/provision_secrets.py` keeps both in sync
  (importing the existing Secret on first run). The container reads the Secret
  as `GITLAB_ROOT_PASSWORD` on first boot. The password is never in Git or in
  a ConfigMap. To read it on bob:

  ```bash
  sudo cat /home/cave/gitlab-root-password   # or: cat /home/cave/gitlab-root-password
  ```

  Changing the secret later does not change an existing root account; use
  `sudo kubectl -n gitlab exec deploy/gitlab -c gitlab -- gitlab-rake "gitlab:password:reset[root]"`.

## Deploy on bob

Sync `infra/k8s/` to `/home/cave/.clab/k8s`, then:

```bash
sudo kubectl apply -f /home/cave/.clab/k8s/namespaces.yaml
sudo python3 /home/cave/.clab/k8s/tools/provision_secrets.py
sudo python3 /home/cave/.clab/k8s/tools/deploy_charts.py --only gitlab
sudo cp /home/cave/.clab/k8s/gitlab/gitlab-tunnel.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now gitlab-tunnel.service
sudo kubectl -n gitlab rollout status deploy/gitlab --timeout=900s
bash /home/cave/.clab/k8s/gitlab/verify-gitlab.sh
```

First boot takes several minutes while omnibus runs reconfigure and seeds the
database; `progressDeadlineSeconds` is 1800 and the startup probe allows up to
20 minutes. Updating `files/gitlab.rb` in the chart requires `helm upgrade`,
which updates the ConfigMap, and a rollout restart so the init container copies
it into the persistent `/etc/gitlab` at pod start:

```bash
sudo kubectl -n gitlab rollout restart deploy/gitlab
```

Shutdown/recreate is slow because GitLab stops PostgreSQL and other services
gracefully; `terminationGracePeriodSeconds` is 120.

## Verification

`bash /home/cave/.clab/k8s/gitlab/verify-gitlab.sh` checks version/edition, PVCs,
ClusterIP-only Service, loopback tunnel, HTTPS health/pages through the tunnel
with lab CA verification, TLS 1.3/1.2, CBC-SHA1/TLS 1.1 rejection, plain HTTP
rejection, and that `logging`, `monitoring`, `telemetry` and the 69 lab
containers are unaffected. Recorded output is in
`docs/evidence/gitlab-verification.out`.
