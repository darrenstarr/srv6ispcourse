# Graylog Development Log Stack

The development log stack runs on the lab host `bob` (`cave@10.2.0.3`) in
k3s, beside Docker/containerlab. It collects RFC 5425 syslog-over-TLS messages
from the `srv6ispcourse` lab and is intended for course demonstrations and
troubleshooting. Manifests, the PKI generator, the bootstrap script and the
public lab CA certificate live in `infra/k8s/graylog/`.

The encryption-first policy in `AGENTS.md` §4.1 applies: no plaintext syslog
listener exists, TLS 1.3 is preferred with TLS 1.2 as the minimum, only
ephemeral ECDHE key exchange and AEAD ciphers are accepted, and private keys
never enter Git.

## Architecture and storage

- Host: `bob` (`10.2.0.3`), k3s `v1.37.4+k3s1`; k3s data directory
  `/srv/lab/k3s` on the ZFS `vmpool`. Persistent volume claims use the k3s
  `local-path` provisioner (storage under `/srv/lab/k3s/storage`). Docker and
  containerlab remain separate from k3s.
- Namespace: `logging`.
- Workloads: `graylog` Deployment (Graylog 6.3.15), `opensearch-0`
  StatefulSet (OpenSearch 2.19.9), `mongodb-0` StatefulSet (MongoDB 7.0).
- Helm/argocd are not used; manifests are applied directly with `kubectl`.

| Service | Port | Exposure / purpose |
| :--- | :--- | :--- |
| `graylog` | 9000/tcp | ClusterIP; web UI and REST API. On bob, `graylog-tunnel.service` forwards `127.0.0.1:9000` to the service. |
| `graylog-syslog` | 6514/tcp | TLS-only syslog ingress; externalIP `172.20.32.1` on bob's containerlab management bridge. No UDP/TCP 514 or 1514 listener. |
| `opensearch` | 9200/tcp | ClusterIP; search index backing store. |
| `mongodb` | 27017/tcp | ClusterIP; Graylog metadata/configuration store. |

No service uses `NodePort`, `LoadBalancer`, public `Ingress` or a host bind
outside loopback. Workstation access is through an SSH tunnel:

```bash
ssh -L 9000:127.0.0.1:9000 cave@10.2.0.3
# open http://127.0.0.1:9000/ ; username admin
```

The admin password is stored only on bob in `/home/cave/graylog-admin-password`
(mode 600). Never commit it or copy it into documentation.

## TLS and PKI model

`infra/k8s/graylog/gen-pki.sh` generates the lab PKI on bob and keeps private
keys only under `/srv/lab/graylog-pki` (root-only, mode 700):

- Lab CA: RSA 4096, SHA-384, `CA:TRUE`, path length 0.
- Server certificate: RSA 4096, SHA-384, subject and DNS SAN
  `graylog.logging.svc.cluster.local`, IP SANs `172.20.32.1` and `127.0.0.1`,
  EKU `serverAuth`. The FQDN is in CN and SAN because IOS XR validates the
  configured `tls-hostname`; do not put IP addresses in DNS SAN entries
  (CSCwp14136).
- Client certificate for mTLS-capable clients (`client.crt`/`client.key`),
  EKU `clientAuth`; the key stays host-only.

Public material distributed to clients: `/srv/lab/graylog-ca.crt` and
`/srv/lab/graylog-client.crt` on bob, plus the tracked public copy
`infra/k8s/graylog/graylog-ca.crt` used by the lab config generator for the
IOS-XE trustpoint SHA-1 fingerprint. Keys are never committed.

Kubernetes secrets are created out of band:

- `graylog-syslog-tls`: `ca.crt`, `tls.crt`, `tls.key` created/updated by
  `gen-pki.sh` and mounted into the Graylog pod at `/etc/graylog/tls/`.
- `graylog-secrets`: Graylog password secret and admin password SHA-2 hash.

The syslog input has `tls_enable: true` and `tls_client_auth: optional` so
both server-auth clients (XRd, IOL-L2 switch) and mTLS clients (jump PC using
the client certificate) are accepted; certificates presented by clients are
verified against the lab CA.

### Certificate rotation

`gen-pki.sh` is idempotent and leaves an existing `/srv/lab/graylog-pki`
untouched. To rotate:

1. Back up/move `/srv/lab/graylog-pki` aside (root-only) and run
   `sudo bash gen-pki.sh`; it generates a new CA/server/client set and updates
   the `graylog-syslog-tls` secret.
2. Restart the Graylog deployment so the TLS input reloads the mounted
   certificate/key: `sudo kubectl -n logging rollout restart deploy/graylog`,
   then confirm the rollout is ready.
3. Re-import the new public CA on devices: replace the tracked
   `infra/k8s/graylog/graylog-ca.crt`, regenerate lab configs (new IOS-XE
   fingerprint), sync and redeploy; on a running lab re-run
   `provision_syslog_ca.py` on bob after updating `/srv/lab/graylog-ca.crt`.
4. Update the mTLS client certificate/key used by the jump PC.

Never place a private key in the repository or in a ConfigMap.

## Reproducible setup and Graylog bootstrap

From `infra/k8s/graylog/` on bob (as a user with sudo):

```bash
# 1. Namespace and PKI (server/client certs, public CA, k8s secret)
sudo kubectl apply -f 00-namespace.yaml
bash gen-pki.sh

# 2. Out-of-band Graylog application/admin secret (admin password stored host-only)
sudo kubectl -n logging create secret generic graylog-secrets \
  --from-literal=graylog-password-secret="$(openssl rand -hex 32)" \
  --from-literal=graylog-root-password-sha2="$(printf '%s' "$GRAYLOG_ADMIN_PASSWORD" | sha256sum | cut -d' ' -f1)"

# 3. MongoDB, OpenSearch, Graylog
sudo kubectl apply -f 10-mongodb.yaml -f 20-opensearch.yaml -f 30-graylog.yaml

# 4. Idempotent Graylog content bootstrap (REST API on bob loopback)
python3 bootstrap_graylog.py --password-file /home/cave/graylog-admin-password
```

`bootstrap_graylog.py` ensures, without duplicating existing objects:

- Input `Syslog TLS - srv6ispcourse lab` (`Syslog TCP`, `0.0.0.0:6514`,
  TLS cert/key from `/etc/graylog/tls/`, client auth optional with CA file).
- A regex source extractor that strips the trailing `:` that IOL/IOS-XE puts on
  the RFC 5425 hostname.
- Dedicated index set `srv6ispcourse`: 1 shard / 0 replicas for the
  single-node OpenSearch, daily time-based rotation (`P1D`) and deletion
  retention of 30 indices (about 30 days); made writable after creation.
- Stream `srv6ispcourse` with an exact `gl2_source_input` rule for the TLS
  input, `remove_matches_from_default_stream: true`, routed to the dedicated
  index set and enabled.
- Starter dashboard `srv6ispcourse - Device Logs` cloned from the built-in
  Sources dashboard, showing lab sources and recent log volume.

Run the script again after recreating the cluster or if content is lost; it
reuses the existing input/index set/stream/dashboard and only adds what is
missing.

After a fresh lab deployment, wait for XRd boot and import the public CA on
the devices (see below):

```bash
python3 /home/cave/.clab/srv6ispcourse/scripts/provision_syslog_ca.py
```

## Lab device and host sending configuration

Syslog goes only to `172.20.32.1:6514` over TLS. Every sender's source
hostname appears in Graylog as its lab hostname.

### 36 XRd P/PE routers

Generated by `tools/build_lab.py` in every `configs/xrd/*.cfg`:

- `domain ipv4 host graylog.logging.svc.cluster.local 172.20.32.1`
- trustpoint `GRAYLOG_CA` (`enrollment terminal`, `crl optional`; the CRL
  option is required because the lab CA has no CDP).
- `logging tls-server GRAYLOG` with `vrf default`, `min-version tls1.2`,
  `max-version tls1.3`, `severity informational`, `trustpoint GRAYLOG_CA`,
  `tls-hostname graylog.logging.svc.cluster.local`,
  `source-interface MgmtEth0/RP0/CPU0/0`, and `logging hostnameprefix <router>`.
- `logging trap informational`.

The startup configuration only declares the trustpoint. After boot, the CA
certificate must be imported interactively with `crypto ca authenticate
GRAYLOG_CA` and the prompt **"Do you accept this certificate? [yes/no]"** must
be answered `yes`. Without that confirmation the CA can appear in some show
output but the logging process rejects the server with
`Failed to find the issuer CA certificate`. `scripts/provision_syslog_ca.py`
performs this idempotently for all 36 routers (re-running it is safe and is the
fix for that error); it is intentionally paced to respect the XRd SSH rate
limit.

### OSL-CORE1-SW (IOL-L2 switch)

`configs/switch/OSL-CORE1-SW.partial` (must remain `*.partial` so containerlab
injects the management VRF/IP header) contains:

- `crypto pki trustpoint GRAYLOG_CA` with `enrollment terminal`,
  `revocation-check none` and the CA SHA-1 fingerprint from
  `infra/k8s/graylog/graylog-ca.crt`.
- `logging tls-profile GRAYLOG` with `tls-version TLSv1.2` and ciphersuite
  `ecdhe-rsa-aes-gcm-sha2`.
- `logging host 172.20.32.1 vrf clab-mgmt transport tls profile GRAYLOG`,
  `logging origin-id hostname`, `logging trap informational`.

The IOL-L2 image is IOS-XE 17.15.1 (`labdeploy/cisco-iol-l2:17.15.01`) and
supports TLS syslog. Its CA is imported with `crypto pki authenticate
GRAYLOG_CA` and confirmed with `yes`; `provision_syslog_ca.py` handles it.

### 31 IOL L3 CE routers — platform gap (issue #2)

The CE image (`vrnetlab/cisco_iol:17.15.01`, IOS-XE 17.15.1) does not implement
`logging tls-profile` or `logging host ... transport tls`; both are rejected
as `% Unrecognized command`. Per AGENTS.md §4.1 there is **no plaintext
fallback**: the generator emits no remote syslog target (and no trustpoint)
for the CEs, so they keep local console/buffer logging only. This gap is
recorded in issue #2; closing it requires a TLS-capable L3 CE image or an
explicit, approved time-boxed exception (for example an SSH-tunnel/loopback
relay design) with compensating controls. The IOL-L2 switch is unaffected.

### OSL-CORE1-PC jump host

The Debian 12 jump PC runs `sshd` and `rsyslog` (with `rsyslog-gnutls`). Its
generated `/etc/rsyslog.conf` collects local syslog via `imuxsock`
(`/dev/log`) and forwards to `172.20.32.1:6514` using `omfwd` with `gtls`
(`StreamDriver.Mode="1"`, `StreamDriverAuthMode="x509/name"`,
`StreamDriverPermittedPeers="graylog.logging.svc.cluster.local"`), TLS 1.3
preferred / TLS 1.2 minimum, octet-counted RFC 5425 framing, and the lab
client certificate/key for mTLS. The CA, client certificate and key are
bind-mounted read-only into the container from `/srv/lab/graylog-ca.crt` and
`/srv/lab/graylog-pki/client.{crt,key}`; they are not baked into the image or
committed. `omfwd` is built into the Debian rsyslog package, so do not add a
`module(load="omfwd")` line (it fails to load on Debian 12's rsyslog
8.2302.0). SSH logins on `OSL-CORE1-PC` appear in Graylog with source
`OSL-CORE1-PC`.

## Verification

On bob:

```bash
# Pods, persistent claims, services (TLS-only syslog service)
sudo kubectl -n logging get pods,pvc,svc

# TLS 1.3 and TLS 1.2 with a strong ECDHE+AEAD cipher, verifying the CA
echo | openssl s_client -connect 172.20.32.1:6514 \
  -servername graylog.logging.svc.cluster.local \
  -CAfile /srv/lab/graylog-ca.crt -verify_return_error -tls1_3 \
  | grep -E 'Protocol|Cipher is|Verify return code'
echo | openssl s_client -connect 172.20.32.1:6514 \
  -servername graylog.logging.svc.cluster.local \
  -CAfile /srv/lab/graylog-ca.crt -verify_return_error -tls1_2 \
  -cipher ECDHE-RSA-AES256-GCM-SHA384 \
  | grep -E 'Protocol|Cipher is|Verify return code'

# Weak CBC/SHA1 suite is rejected with a handshake failure
echo | openssl s_client -connect 172.20.32.1:6514 \
  -CAfile /srv/lab/graylog-ca.crt -tls1_2 -cipher ECDHE-RSA-AES128-SHA

# Search Graylog over its loopback API
PW=$(cat /home/cave/graylog-admin-password)
curl -s -u admin:$PW -H 'X-Requested-By: cli' --get \
  --data-urlencode 'query=streams:<stream-id> AND source:OSL-CORE1-P1' \
  --data-urlencode 'limit=5' --data-urlencode 'fields=source,timestamp,full_message' \
  http://127.0.0.1:9000/api/search/messages
```

Expected negotiated results on this image: TLS 1.3 with
`TLS_AES_256_GCM_SHA384` and TLS 1.2 with
`ECDHE-RSA-AES256-GCM-SHA384`, both `Verify return code: 0 (ok)`; TLS 1.1 has
no protocol available and CBC-SHA1 fails with a handshake alert. The stream
API object IDs are in the bootstrap output
(`OK input=... index_set=... stream=...`).

For the full lab verification, run the management and network checks in
`docs/deployment.md` §7 (expected `RESULT pass=72 fail=0`), and query Graylog
for sources covering all 36 XRd routers, `OSL-CORE1-SW` and `OSL-CORE1-PC`.

## Known gap: internal Graylog stack transport (issue #6)

The syslog ingress is TLS-only, but the rest of the development stack still
uses plaintext inside the single-node k3s cluster: Graylog → OpenSearch
(`http://opensearch:9200`, security plugin disabled), Graylog → MongoDB
(`mongodb://mongodb:27017`, no auth), and the Graylog UI/API listener on
port 9000 (HTTP inside the cluster; workstation access is through the
SSH-encrypted tunnel to bob's loopback). Hardening these links with TLS,
authentication and NetworkPolicy is tracked in issue #6; the loopback-only
access model is preserved in the meantime.
