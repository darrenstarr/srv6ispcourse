# Graylog Development Log Stack

The development log stack runs on the lab host `bob` (`cave@10.2.0.3`) in
k3s, beside Docker/containerlab. It collects RFC 5425 syslog-over-TLS messages
from the `srv6ispcourse` lab and is intended for course demonstrations and
troubleshooting. Manifests, the PKI generator, the bootstrap script and the
public lab CA certificate live in `infra/k8s/graylog/`.

The encryption-first policy in `AGENTS.md` §4.1 applies end to end: no
plaintext syslog listener exists, TLS 1.3 is preferred with TLS 1.2 as the
minimum, only ephemeral ECDHE key exchange and AEAD ciphers are accepted, and
private keys never enter Git. The Graylog UI is HTTPS, Graylog→OpenSearch and
Graylog→MongoDB use verified TLS with authentication, and OpenSearch/MongoDB
are authenticated services reachable only as ClusterIPs.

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
| `graylog` | 9000/tcp | ClusterIP; HTTPS web UI and REST API (TLS 1.2/1.3, cert/key in `graylog-syslog-tls`). On bob, `graylog-tunnel.service` forwards `127.0.0.1:9000` to the service. |
| `graylog-syslog` | 6514/tcp | TLS-only syslog ingress; externalIP `172.20.32.1` on bob's containerlab management bridge. No UDP/TCP 514 or 1514 listener. |
| `opensearch` | 9200/tcp | ClusterIP; HTTPS search backend with security plugin basic auth and TLS (TLS 1.2/1.3, AEAD-only suites). |
| `mongodb` | 27017/tcp | ClusterIP; TLS-required MongoDB with SCRAM authentication. |

No service uses `NodePort`, `LoadBalancer`, public `Ingress` or a host bind
outside loopback. Workstation access is through an SSH tunnel:

```bash
ssh -L 9000:127.0.0.1:9000 cave@10.2.0.3
# open https://127.0.0.1:9000/ ; username admin
```

The UI certificate is signed by the lab CA and has IP SAN `127.0.0.1`. Browsers
show a certificate warning until the lab CA `/srv/lab/graylog-ca.crt` (public
copy `infra/k8s/graylog/graylog-ca.crt`) is trusted on the workstation; for
command-line checks use `curl --cacert /srv/lab/graylog-ca.crt`. The admin
password is stored only on bob in `/home/cave/graylog-admin-password` (mode
600). Never commit it or copy it into documentation.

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
- OpenSearch node certificate `opensearch.crt`/`opensearch.key` (CN
  `opensearch`, SANs `opensearch`, `opensearch.logging[.svc[.cluster.local]]`,
  `localhost`, `127.0.0.1`, server+client auth) and admin client certificate
  `admin.crt`/`admin.key` (CN `opensearch-admin`) for `securityadmin.sh`
  maintenance.
- MongoDB server certificate `mongodb.crt`/`mongodb.key` (CN `mongodb`, SANs
  `mongodb`, `mongodb.logging[.svc[.cluster.local]]`, `localhost`,
  `127.0.0.1`); the combined cert+key `mongodb.pem` is placed in the internal
  TLS secret for `mongod --tlsCertificateKeyFile`.

Public material distributed to clients: `/srv/lab/graylog-ca.crt` and
`/srv/lab/graylog-client.crt` on bob, plus the tracked public copy
`infra/k8s/graylog/graylog-ca.crt` used by the lab config generator for the
IOS-XE trustpoint SHA-1 fingerprint. Keys are never committed.

Kubernetes secrets are created out of band:

- `graylog-syslog-tls`: `ca.crt`, `tls.crt`, `tls.key` created/updated by
  `gen-pki.sh` and mounted into the Graylog pod at `/etc/graylog/tls/` (used for
  the TLS syslog input and Graylog HTTPS UI).
- `graylog-internal-tls`: `ca.crt`, `opensearch.crt/key`, `mongodb.crt/key`,
  `mongodb.pem`, `admin.crt/key` created/updated by `gen-pki.sh` and mounted
  into OpenSearch/MongoDB via init containers that copy the files with strict
  ownership/permissions into emptyDir volumes.
- `graylog-secrets`: Graylog password secret and admin password SHA-2 hash.
- `graylog-db-auth`: generated out of band by `provision_internal_auth.py`
  (never committed): random `opensearch-password` and `mongodb-password`
  (`graylog` users), a `mongodb-admin-password` for the maintenance
  `graylog-admin` user, plus `internal_users.yml` (bcrypt hash for OpenSearch
  user `graylog`) and `roles_mapping.yml` (maps `graylog` to `all_access`).

The syslog input has `tls_enable: true` and `tls_client_auth: optional` so
both server-auth clients (XRd, IOL-L2 switch) and mTLS clients (jump PC using
the client certificate) are accepted; certificates presented by clients are
verified against the lab CA.

Internal transport details:

- **Graylog → OpenSearch:** OpenSearch security plugin is enabled with the
  custom `opensearch-config` ConfigMap (`plugins.security.ssl.http.enabled:
  true`, transport and HTTP TLS using the lab CA, explicit `enabled_protocols`
  TLS 1.3/1.2 and AEAD-only `enabled_ciphers`, plus JVM TLS protocol/cipher/
  named-group options). REST access requires basic auth; anonymous and wrong
  credentials get HTTP 401. Graylog connects to
  `https://graylog:<opensearch-password>@opensearch:9200` using a JKS truststore
  built in the `tls-truststore` init container from the public lab CA and the
  JVM truststore options.
- **Graylog → MongoDB:** `mongod` runs with `--auth`, `--tlsMode requireTLS`,
  `--tlsDisabledProtocols TLS1_0,TLS1_1`, and explicit OpenSSL cipher config
  (`opensslCipherConfig` AEAD ECDHE only for TLS 1.2 and
  `opensslCipherSuiteConfig` AES-GCM/ChaCha20 for TLS 1.3). Graylog connects
  with SCRAM credentials for the least-privilege `graylog` user (`readWrite` on
  the `graylog` database only) over TLS and verifies the server certificate
  against the same JVM truststore (`invalidHostNameAllowed=false`). Plaintext
  connections are rejected.
- **Graylog UI/API:** `GRAYLOG_HTTP_ENABLE_TLS=true` with the lab server
  certificate/key; HTTP on port 9000 is not served (TLS-only listener).
  Readiness/liveness probes use HTTPS. `GRAYLOG_HTTP_EXTERNAL_URI` stays
  `https://127.0.0.1:9000/` for the loopback tunnel, while
  `GRAYLOG_HTTP_PUBLISH_URI=https://graylog.logging.svc.cluster.local:9000/`
  is the in-cluster node API URL used by Graylog's ProxiedResource/client
  calls so TLS hostname verification against the lab certificate succeeds
  (the old plain HTTP path relied on the pod IP and failed hostname checks
  once TLS was enabled; without it the UI search-job status polls return 500).

OpenSearch and MongoDB remain ClusterIP-only services; no public listener or
host bind is added.

### Certificate rotation

`gen-pki.sh` is idempotent and leaves an existing `/srv/lab/graylog-pki`
untouched. To rotate:

1. Back up/move `/srv/lab/graylog-pki` aside (root-only) and run
   `bash gen-pki.sh`; it generates a new CA/server/client/internal set and
   updates the `graylog-syslog-tls` and `graylog-internal-tls` secrets.
2. Restart all three workloads so they pick up the new certificates/truststore:
   `sudo kubectl -n logging rollout restart deploy/graylog`,
   `sudo kubectl -n logging rollout restart statefulset/opensearch`, and
   `sudo kubectl -n logging rollout restart statefulset/mongodb`, then confirm
   the rollouts are ready. Note that existing OpenSearch internal users live in
   the `.opendistro_security` index; schema/trust changes to security config can
   be applied with `securityadmin.sh` using the mounted admin certificate.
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

# 3. Out-of-band DB credentials + OpenSearch user/role config files
python3 provision_internal_auth.py --stage secret

# 4. MongoDB first (TLS + auth), wait for the pod, then create the Graylog user
sudo kubectl apply -f 10-mongodb.yaml
sudo kubectl -n logging rollout status statefulset/mongodb --timeout=120s
python3 provision_internal_auth.py --stage mongo

# 5. OpenSearch (HTTPS + security plugin) and Graylog (HTTPS + internal TLS)
sudo kubectl apply -f 20-opensearch.yaml -f 30-graylog.yaml
sudo kubectl -n logging rollout status statefulset/opensearch --timeout=180s
sudo kubectl -n logging rollout status deploy/graylog --timeout=180s

# 6. Idempotent Graylog content bootstrap (HTTPS REST API on bob loopback)
python3 bootstrap_graylog.py --password-file /home/cave/graylog-admin-password   --ca-file /srv/lab/graylog-ca.crt
```

`provision_internal_auth.py` is idempotent: it reuses credentials stored in the
`graylog-db-auth` secret, preserves the existing OpenSearch user hash, creates
the MongoDB `graylog-admin` user via the localhost exception on first run, then
creates/verifies the least-privilege `graylog` user over TLS + SCRAM. It needs
Python 3 with the `bcrypt` module (`python3-bcrypt` on bob). Never commit the
generated secret values.

For an existing deployment upgrading to internal TLS, apply in the same order:
create the secrets (`gen-pki.sh`, `provision_internal_auth.py --stage
secret`), apply `10-mongodb.yaml`, run `--stage mongo`, then apply the
OpenSearch and Graylog manifests.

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

# Search Graylog over its loopback HTTPS API (verify with the lab CA)
PW=$(cat /home/cave/graylog-admin-password)
curl -s --cacert /srv/lab/graylog-ca.crt -u admin:$PW -H 'X-Requested-By: cli' --get \
  --data-urlencode 'query=streams:<stream-id> AND source:OSL-CORE1-P1' \
  --data-urlencode 'limit=5' --data-urlencode 'fields=source,timestamp,full_message' \
  https://127.0.0.1:9000/api/search/messages
```

Internal transport checks (`docs/evidence/graylog-internal-tls.out`):

```bash
# Graylog UI HTTPS (TLS 1.3/1.2 accepted; CBC/SHA1 suites rejected)
echo | openssl s_client -connect 127.0.0.1:9000 -CAfile /srv/lab/graylog-ca.crt \
  -verify_return_error -verify_ip 127.0.0.1 -tls1_3

# OpenSearch HTTPS: unauthenticated/wrong password returns 401; graylog user works
sudo kubectl -n logging port-forward --address 127.0.0.1 svc/opensearch 19200:9200 &
sudo kubectl -n logging exec opensearch-0 -- sh -c \
  'curl -s --cacert /usr/share/opensearch/config/certs/ca.crt -u graylog:"$OPENSEARCH_GRAYLOG_PASSWORD" https://127.0.0.1:9200/_cluster/health'

# MongoDB: plaintext and unauthenticated commands fail; TLS+SCRAM succeeds
sudo kubectl -n logging exec mongodb-0 -- mongosh --quiet --tls \
  --tlsCAFile /etc/mongo/tls/ca.crt --host 127.0.0.1 --port 27017 \
  --eval 'db.getSiblingDB("admin").runCommand({listDatabases:1})'
PW=$(sudo kubectl -n logging get secret graylog-db-auth -o jsonpath='{.data.mongodb-password}' | base64 -d)
sudo kubectl -n logging exec mongodb-0 -- mongosh --quiet --tls \
  --tlsCAFile /etc/mongo/tls/ca.crt --host mongodb --authenticationDatabase graylog \
  --username graylog --password "$PW" --eval 'db.adminCommand({ping:1}).ok'
```

(The MongoDB password is read from the `graylog-db-auth` secret on bob; never
embed it in shell history or Git.)

Expected negotiated results on this image: TLS 1.3 with
`TLS_AES_256_GCM_SHA384` and TLS 1.2 with
`ECDHE-RSA-AES256-GCM-SHA384`, both `Verify return code: 0 (ok)`; TLS 1.1 has
no protocol available and CBC-SHA1 fails with a handshake alert. The stream
API object IDs are in the bootstrap output
(`OK input=... index_set=... stream=...`).

For the full lab verification, run the management and network checks in
`docs/deployment.md` §7 (expected `RESULT pass=72 fail=0`), and query Graylog
for sources covering all 36 XRd routers, `OSL-CORE1-SW` and `OSL-CORE1-PC`.

## Internal transport hardening (issue #6)

Issue #6 is implemented: Graylog→OpenSearch is HTTPS with security-plugin
basic authentication (401 without valid credentials), Graylog→MongoDB uses
required TLS + SCRAM with a least-privilege user, and the Graylog UI/API is
HTTPS with the lab CA certificate. Weak protocols/ciphers (CBC/SHA1, TLS 1.0/1.1)
are explicitly rejected on each endpoint and no plaintext listener was added.
Verification evidence is in `docs/evidence/graylog-internal-tls.out` and
`docs/verification.md`. The existing syslog-over-TLS input and messages remain
operational (all 36 XRd routers and `OSL-CORE1-PC` still deliver to the stream).
