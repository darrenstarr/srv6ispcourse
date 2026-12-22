# Graylog on the bob k3s development cluster

This directory holds the Kubernetes manifests for the Graylog log stack
(Graylog + OpenSearch + MongoDB) used by the srv6ispcourse lab environment.
It runs on `bob` (`10.2.0.3`) in k3s, beside the existing Docker/containerlab
installation, in namespace `logging`.

## Prerequisites

- k3s installed on `bob` with `--data-dir /srv/lab/k3s` (ZFS) and default
  local-path storage class.
- Namespace `logging` and Secret `graylog-secrets` created out of band (never
  committed to Git):

```bash
sudo kubectl apply -f 00-namespace.yaml
sudo kubectl -n logging create secret generic graylog-secrets \
  --from-literal=graylog-password-secret="$(openssl rand -hex 32)" \
  --from-literal=graylog-root-password-sha2="$(printf '%s' "$GRAYLOG_ADMIN_PASSWORD" | sha256sum | cut -d' ' -f1)"
```

`$GRAYLOG_ADMIN_PASSWORD` is the chosen admin password for the `admin` user
(stored on bob outside Git).

## Apply

```bash
sudo kubectl apply -f 00-namespace.yaml
sudo kubectl apply -f 10-mongodb.yaml -f 20-opensearch.yaml -f 30-graylog.yaml
```

## Services and access

All services are ClusterIP; no public listeners are created.

| Service | Port | Purpose |
|---|---|---|
| `graylog` | 9000/tcp | Graylog web UI + REST API (reachable via loopback port-forward / SSH tunnel) |
| `graylog-syslog` | 514/udp+tcp, 1514/udp+tcp | Syslog input for lab devices, via externalIP `172.20.32.1` (bob's containerlab management bridge gateway) |
| `opensearch` | 9200/tcp | Search index backing store |
| `mongodb` | 27017/tcp | Graylog metadata store |

On `bob`, `graylog-tunnel.service` forwards `127.0.0.1:9000` to the Graylog
service. From the workstation:

```bash
ssh -L 9000:127.0.0.1:9000 cave@10.2.0.3
# then open http://127.0.0.1:9000/
```

## Syslog inputs

Create the syslog inputs once in Graylog (persisted in MongoDB):

- Syslog UDP, bind `0.0.0.0:1514`
- Syslog TCP, bind `0.0.0.0:1514`

Lab devices send to `172.20.32.1:514` (or `:1514`), which the
`graylog-syslog` service maps to the Graylog pod on port 1514.

## Device configuration work

Configuring the lab devices (XRd P/PE, IOL CEs, OSL-CORE1-SW, jump PC) to send
syslog to Graylog is tracked as issues on
<https://github.com/darrenstarr/srv6ispcourse>.
