# Graylog on the bob k3s development cluster

This directory holds the Kubernetes manifests for the Graylog log stack
(Graylog + OpenSearch + MongoDB) used by the srv6ispcourse lab environment.
It runs on `bob` (`10.2.0.3`) in k3s, beside the existing Docker/containerlab
installation, in namespace `logging`.

## Security intent (encryption first)

Per `AGENTS.md`, security decisions are defined by intent before platform
syntax:

- Device and jump-host logs must use **syslog over TLS (RFC 5425)** to
  `172.20.32.1:6514` — the plaintext UDP/TCP syslog ports (514/1514) are
  deliberately not exposed by the Service.
- TLS 1.3 is preferred; TLS 1.2 is the minimum, restricted to ephemeral
  ECDHE key exchange (X25519/P-384) and AEAD cipher suites
  (AES-GCM/ChaCha20) with SHA-256/384. No DES/3DES, SHA-1, CBC-SHA1, static
  RSA key exchange, or TLS 1.0/1.1.
- Graylog's syslog TLS input verifies a client certificate against the lab CA
  if one is presented (`tls_client_auth: optional`). mTLS (`required`) is the
  preferred target once per-device client certificates are provisioned.
- Internal transport is encrypted and authenticated (issue #6): Graylog UI/API
  is HTTPS (lab CA certificate), Graylog→OpenSearch uses HTTPS with the
  OpenSearch security plugin and basic auth (`graylog` user), Graylog→MongoDB
  uses required TLS + SCRAM (`graylog` user), and OpenSearch/MongoDB remain
  ClusterIP-only. TLS 1.2 is the minimum and only AEAD/ECDHE suites are
  enabled; CBC/SHA1 and TLS 1.0/1.1 are rejected. The workstation path remains
  the SSH-encrypted tunnel to bob's loopback.

## Prerequisites

- k3s installed on `bob` with `--data-dir /srv/lab/k3s` (ZFS) and the default
  local-path storage class.
- Kubernetes secrets `graylog-syslog-tls` (server cert/key + CA) and
  `graylog-internal-tls` (OpenSearch/MongoDB/admin certs) created out of band
  by `gen-pki.sh` — never commit private keys to Git.
- Kubernetes secret `graylog-db-auth` (OpenSearch/MongoDB credentials and
  OpenSearch security YAML) created out of band by
  `provision_internal_auth.py` — never committed.
- Kubernetes secret `graylog-secrets` (Graylog password secret + admin password
  SHA-2 hash) created out of band:

```bash
sudo kubectl apply -f 00-namespace.yaml
bash gen-pki.sh
sudo kubectl -n logging create secret generic graylog-secrets \
  --from-literal=graylog-password-secret="$(openssl rand -hex 32)" \
  --from-literal=graylog-root-password-sha2="$(printf '%s' "$GRAYLOG_ADMIN_PASSWORD" | sha256sum | cut -d' ' -f1)"
```

The admin password is stored only on bob at `/home/cave/graylog-admin-password`
(mode 600). The host PKI lives at `/srv/lab/graylog-pki/` (root-only, mode 700);
the public CA certificate for clients/devices is at `/srv/lab/graylog-ca.crt`.

## Apply

```bash
sudo kubectl apply -f 00-namespace.yaml
bash gen-pki.sh
python3 provision_internal_auth.py --stage secret
sudo kubectl apply -f 10-mongodb.yaml
sudo kubectl -n logging rollout status statefulset/mongodb --timeout=120s
python3 provision_internal_auth.py --stage mongo
sudo kubectl apply -f 20-opensearch.yaml -f 30-graylog.yaml
sudo kubectl -n logging rollout status statefulset/opensearch --timeout=180s
sudo kubectl -n logging rollout status deploy/graylog --timeout=180s
python3 bootstrap_graylog.py --password-file /home/cave/graylog-admin-password \
  --ca-file /srv/lab/graylog-ca.crt
```

## Services and access

All services are ClusterIP; no public listeners are created.

| Service | Port | Purpose |
|---|---|---|
| `graylog` | 9000/tcp | Graylog HTTPS web UI + REST API (reachable via loopback port-forward / SSH tunnel) |
| `graylog-syslog` | 6514/tcp | Syslog-over-TLS input for lab devices, via externalIP `172.20.32.1` (bob's containerlab management bridge gateway) |
| `opensearch` | 9200/tcp | HTTPS search backend with security-plugin basic auth |
| `mongodb` | 27017/tcp | TLS-required MongoDB with SCRAM auth |

On `bob`, `graylog-tunnel.service` forwards `127.0.0.1:9000` to the Graylog
service. From the workstation:

```bash
ssh -L 9000:127.0.0.1:9000 cave@10.2.0.3
# then open https://127.0.0.1:9000/
```

The UI certificate is signed by the lab CA (SAN includes `127.0.0.1`); trust
`/srv/lab/graylog-ca.crt` on the workstation (or accept the warning), and use
`curl --cacert /srv/lab/graylog-ca.crt` for scripts. For maintenance,
`kubectl -n logging exec opensearch-0 -- securityadmin.sh ...` can use the
mounted admin certificate/key in `graylog-internal-tls` (`admin.crt/key`,
CN `opensearch-admin`).

## Syslog-over-TLS input

The Graylog input `Syslog TLS - srv6ispcourse lab` is a `Syslog TCP` input
bound to `0.0.0.0:6514` with:

- `tls_enable: true`
- `tls_cert_file: /etc/graylog/tls/tls.crt`
- `tls_key_file: /etc/graylog/tls/tls.key`
- `tls_client_auth: optional`
- `tls_client_auth_cert_file: /etc/graylog/tls/ca.crt`

It is persisted in MongoDB; the plaintext UDP/TCP inputs were removed. Lab
devices send RFC 5425 syslog over TLS to `172.20.32.1:6514` and trust
`/srv/lab/graylog-ca.crt`. The server certificate has CN and DNS SAN
`graylog.logging.svc.cluster.local` plus IP SANs `172.20.32.1` and
`127.0.0.1` (required by IOS XR hostname validation; do not put IP addresses
in DNS SAN entries).

`bootstrap_graylog.py` (run on bob with
`--password-file /home/cave/graylog-admin-password --ca-file
/srv/lab/graylog-ca.crt`) idempotently ensures the
TLS input, the IOL source-colon extractor, the dedicated `srv6ispcourse` index
set (daily rotation, 30-index deletion retention, writable), the enabled
`srv6ispcourse` stream routed from that input to the index set, and the
`srv6ispcourse - Device Logs` starter dashboard. Full operational details are
in `docs/graylog.md`.

## Verify

On `bob`:

```bash
# TLS 1.3 and TLS 1.2 with strong ECDHE+AEAD cipher
echo | openssl s_client -connect 172.20.32.1:6514 \
  -CAfile /srv/lab/graylog-ca.crt -verify_ip 172.20.32.1 \
  -verify_return_error -tls1_3

# weak cipher must fail with a handshake failure
echo | openssl s_client -connect 172.20.32.1:6514 \
  -CAfile /srv/lab/graylog-ca.crt -tls1_2 -cipher ECDHE-RSA-AES128-SHA

# send a test message over TLS
NOW=$(date -u '+%b %d %H:%M:%S')
printf '<13>%s TEST-HOST test: hello over TLS\n' "$NOW" | \
  openssl s_client -connect 172.20.32.1:6514 \
  -CAfile /srv/lab/graylog-ca.crt -verify_ip 172.20.32.1 \
  -verify_return_error -quiet
```

Search `source:TEST-HOST` in Graylog (or the HTTPS REST API with
`--cacert /srv/lab/graylog-ca.crt`) to confirm delivery.

Internal transport checks (details and full evidence in `docs/graylog.md` and
`docs/evidence/graylog-internal-tls.out`):

```bash
# Graylog UI HTTPS
echo | openssl s_client -connect 127.0.0.1:9000 -CAfile /srv/lab/graylog-ca.crt \
  -verify_return_error -verify_ip 127.0.0.1 -tls1_3
curl -s --cacert /srv/lab/graylog-ca.crt https://127.0.0.1:9000/api/system/lbstatus

# OpenSearch HTTPS + auth (401 without valid credentials)
sudo kubectl -n logging port-forward --address 127.0.0.1 svc/opensearch 19200:9200 &
sudo kubectl -n logging exec opensearch-0 -- sh -c \
  'curl -s --cacert /usr/share/opensearch/config/certs/ca.crt -u graylog:"$OPENSEARCH_GRAYLOG_PASSWORD" https://127.0.0.1:9200/_cluster/health'

# MongoDB TLS + SCRAM (plaintext and unauthenticated commands fail)
sudo kubectl -n logging exec mongodb-0 -- mongosh --quiet --tls \
  --tlsCAFile /etc/mongo/tls/ca.crt --host mongodb --authenticationDatabase graylog \
  --username graylog --password "$(sudo kubectl -n logging get secret graylog-db-auth -o jsonpath='{.data.mongodb-password}' | base64 -d)" \
  --eval 'db.adminCommand({ping:1}).ok'
```

## Device configuration

- 36 XRd P/PE routers and `OSL-CORE1-SW` use RFC 5425 syslog-over-TLS with the
  lab CA imported via `crypto ca authenticate` / `crypto pki authenticate`
  (`labs/srv6ispcourse/scripts/provision_syslog_ca.py` on bob after boot; the
  interactive prompt must be confirmed with `yes`).
- `OSL-CORE1-PC` uses rsyslog `omfwd`/`gtls` with the host-only lab client
  certificate (mTLS).
- The 31 IOL L3 CE routers cannot use TLS syslog with the available IOS-XE
  17.15.1 IOL L3 image; no plaintext fallback is configured. This platform gap
  is tracked in issue #2 (closed with documented gap).

See `docs/graylog.md` for configuration, bootstrap, PKI rotation and
verification details. Issues are tracked at
<https://github.com/darrenstarr/srv6ispcourse>.
