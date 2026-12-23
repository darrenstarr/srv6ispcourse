# GitLab CE on the bob k3s cluster

Manifests and helpers for the `srv6ispcourse` GitLab CE server (`gitlab`
namespace) on `bob`. It mirrors the production Meridian GitLab CE version
(`a-gitlab`, 19.5.3) and follows the lab's encryption-first posture
(`AGENTS.md` 4.1).

- `00-namespace.yaml` - `gitlab` namespace.
- `gen-gitlab-pki.sh` - issues the `gitlab` server certificate from the lab CA
  (`/srv/lab/graylog-pki`) and creates the `gitlab-tls` Secret.
- `gen-gitlab-secrets.sh` - creates the host-only
  `/home/cave/gitlab-root-password` (mode 600) and the `gitlab-initial-root`
  Secret used as `GITLAB_ROOT_PASSWORD` on first boot.
- `10-gitlab.yaml` - `gitlab/gitlab-ce:19.5.3-ce.0` Deployment, ClusterIP-only
  Service on port 8443, PVCs for `/etc/gitlab`, `/var/opt/gitlab` and
  `/var/log/gitlab`, HTTPS-only nginx config with lab CA certificate and
  ECDHE+AES-GCM ciphers, `/dev/shm` Memory emptyDir, 24 GiB memory limit for
  first-boot overhead.
- `gitlab-tunnel.service` - loopback-only `127.0.0.1:8443` tunnel on bob.
- `verify-gitlab.sh` - repeatable verification (version/edition, PVCs,
  ClusterIP, tunnel, HTTPS health/pages, TLS 1.3/1.2, weak crypto rejection,
  other namespaces and 69 lab containers unaffected).

No private keys or passwords are in Git; no Service is a NodePort,
LoadBalancer, hostPort or hostNetwork. SSH clone is not exposed; use HTTPS.
See `docs/gitlab.md` for operations, access and verification evidence.
