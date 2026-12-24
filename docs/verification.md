# Verification Evidence — srv6ispcourse

**Date:** 2026-12-22 (UTC)
**Lab host:** `bob` (`cave@10.2.0.3`)
**Lab:** `srv6ispcourse` deployed through clab-api (`POST /api/v1/labs/srv6ispcourse/deploy`)
**Image state:** 36 XRd wrapper (`srv6ispcourse/xrd-cp:27.1.1.20I` built from
`sbezverk/xrd-control-plane:27.1.1.20I`), 31 IOL CE (`vrnetlab/cisco_iol:17.15.01`),
1 IOL-L2 switch (`labdeploy/cisco-iol-l2:17.15.01`), 1 Debian 12 jump PC
(`srv6ispcourse/jump-pc:debian12`).

## 1. Deployment / container state

- `containerlab validate`: `Topology is valid name=srv6ispcourse nodes=69 links=110`
- clab-api deploy returned in ~23 s with no errors (253 log lines).
- `docker ps --filter label=containerlab=srv6ispcourse`: **69/69 containers Up**.
- Management network `clab-srv6ispcourse` (`172.20.32.0/22`), gateway `172.20.32.1`.
- All 36 XRd management addresses `172.20.32.11`–`.22`, `.31`–`.54` reachable from the
  lab host: `ping ok=36 bad=0`.
- XRd startup config: no `%MGBL-CONFIGCLI-3-BATCH_CONFIG_FAIL` / config inconsistency
  alarms; no `emsd` crash loops (`XR_RLIMIT=4096` bind present on all XRd nodes).

## 2. Jump host and management SSH verification

`OSL-CORE1-PC` (Debian 12) has `cave` (uid 1001) / `Minions12345`; `/home/cave/.ssh`
contains `authorized_keys` (user RSA + ed25519 public keys) and the user's private
keys bind-mounted read-only from the host secret directory. `eth1` is linked to
`OSL-CORE1-SW` `Ethernet0/1` and is `UP`/`LOWER_UP`.

- From outside the lab (Windows workstation, SSH ProxyJump through bob):
  `ssh -J cave@10.2.0.3 cave@172.20.32.250 "hostname; whoami"` →
  `OSL-CORE1-PC` / `cave` (key auth, no password prompt).
- From bob: key auth to `172.20.32.250` works (`cave`).
- From the jump PC: `OSL-CORE1-SW` reachable (`ping` 2/2, SSH key auth works),
  `ce-NTNU-1` key auth works, and all router aliases resolve via generated
  `/etc/ssh/ssh_config.d/20-srv6lab.conf`.
- Full password + key verification from the jump PC (`scripts/verify_management.sh`):

```
RESULT pass=72 fail=0
```

That is **36 P/PE routers × (password `cave`/`Minions12345` + RSA key auth)** = 72
successful logins; full output in `docs/evidence/management-ssh.out`.

## 3. Control-plane baseline

- IS-IS neighbours up on the RR sites checked (all expected adjacencies Up):
  - `OSL-CORE1-P1`: 4/4 (`OSL-CORE1-P2`, `OSL-CORE2-P1`, `OSL-PE3-2`, `HAM-PE1-1`)
  - `BGO-CORE1-P1`: 3/3 (`BGO-CORE1-P2`, `RJU-PE1-2`, `BGO-PE1-1`)
  - `TRD-CORE1-P1`: 3/3 (`TRD-CORE1-P2`, `HAM-PE1-2`, `NAM-PE1-1`)
- SRv6 locator up, e.g. `TRD-CORE1-P1`: `LOC11` `fd00:100:11::/48` Status `Up`.
- BGP VPNv4 sessions on RR `OSL-CORE1-P1`: **35 neighbours, all established with
  prefix counts** (33 clients + 2 other RRs); e.g. `fd00::2`..`fd00::36` all have
  non-zero `St/PfxRcd` and active Up/Down timers.
- CE eBGP sessions Established, e.g. `CE-NGRID-OSL1`: both neighbours
  (`10.255.1.2`, `10.255.1.6`) Established `00:17:00` / `00:16:46`, 24 prefixes each.
- PE VRF route tables show remote customer prefixes with SRv6 nexthop in default VRF
  (e.g., `TRD-CORE1-P1` `show route vrf CORP-IT ipv4 unicast`: all 8 CORP-IT office
  loopbacks/LANs learned via `fd00::<PE>` SRv6 locators).

## 4. Customer data-plane reachability over SRv6 L3VPN

CE-to-CE pings issued from the CE consoles (`ping <target> repeat 3`), verified by
`labs/srv6ispcourse/scripts/verify_network.sh`; all passed 3/3:

| Source CE | Target (loopback) | Tenant / purpose | Result |
| :--- | :--- | :--- | :--- |
| `CE-NGRID-OSL1` | `10.10.0.8` (`CE-NGRID-ALT1`) | CORP-IT Oslo ↔ Alta | 100% (3/3) |
| `CE-NGRID-OSL1` | `10.10.0.3` (`CE-NGRID-TRD1`) | CORP-IT Oslo ↔ Trondheim | 100% (3/3) |
| `CE-NGRID-OSL1` | `10.10.0.2` (`CE-NGRID-OSL2`) | CORP-IT dual-homed office pair | 100% (3/3) |
| `CE-HYDRO-KVI` | `10.10.0.5` (`CE-HYDRO-SVA`) | OT-SCADA Kvilldal ↔ Svartisen | 100% (3/3) |
| `CE-NTNU-1` | `10.10.0.2` (`CE-NTNU-2`) | Campus pair (NTNU) | 100% (3/3) |
| `CE-UIT-1` | `10.10.0.2` (`CE-UIT-2`) | Campus pair north (UiT) | 100% (3/3) |

Note: the campus pair reachability confirms the per-CE unique-AS fix (without it
eBGP AS-loop prevention suppresses the remote same-AS loopback route at the PE).

Full transcript: `docs/evidence/network-baseline.out`.

## 5. Switch / jump-PC link

- `OSL-CORE1-SW` (IOL-L2, startup config generated as `OSL-CORE1-SW.partial`) boots
  with containerlab-injected management config: mgmt IP `172.20.32.251`, SSH enabled;
  reachable from bob and from the jump PC; SSH key auth works.
- `OSL-CORE1-PC:eth1` ↔ `OSL-CORE1-SW:Ethernet0/1` link is `UP`/`LOWER_UP` (plugged in).

## 6. Observations / notes for the course

- 36 XRd routers consume ~2.5 GiB RSS each (~90 GiB total) and, in this environment,
  XRd's `xlncd` process keeps roughly 0.8–0.9 of a host core busy per router (host
  56 threads; after convergence load settles but CPU is the scaling constraint for
  larger variants). IOL CEs are ~175 MiB / ~0.01–0.1 core each.
- Boot of all 36 XRds uses a local wrapper image with staggered `XR_BOOT_DELAY`
  (8 s × router-id−1). The deploy API returns in ~20–25 s; all P/PE routers are up
  ~5 minutes later. Treat ~6–7 minutes as normal onboarding time.
- The baseline includes IPv4 customer VPNs over SRv6; IPv6 VPNs, EVPN, Flex-Algo,
  MACsec, latency impairment and site-failure exercises are proposed course modules
  (`docs/course-outline.md`).

## 7. Graylog syslog over TLS (2026-12-22)

Graylog 6.3.15 + OpenSearch 2.19.9 + MongoDB 7.0 run in namespace `logging`
on the k3s cluster on bob; `graylog-syslog` exposes only
`172.20.32.1:6514/tcp` (no UDP/TCP 514/1514). Details are in `docs/graylog.md`.

- **TLS endpoint** (`docs/evidence/graylog-tls.out`): TLS 1.3 negotiated
  `TLS_AES_256_GCM_SHA384` and TLS 1.2 negotiated
  `ECDHE-RSA-AES256-GCM-SHA384`, both `Verify return code: 0 (ok)` against
  `/srv/lab/graylog-ca.crt`; TLS 1.2 CBC-SHA1 (`ECDHE-RSA-AES128-SHA`) was
  rejected with a handshake failure alert and TLS 1.1 had no protocol
  available.
- **XRd P/PE routers (issue #1)**: generator emits explicit syslog-over-TLS
  config (domain host, trustpoint `GRAYLOG_CA`, `logging tls-server GRAYLOG`
  TLS 1.2–1.3, `MgmtEth0/RP0/CPU0/0`, hostname prefix); CA imported and
  confirmed with `yes` via `scripts/provision_syslog_ca.py`. **36/36 XRd
  routers** deliver messages over TLS and are present in Graylog with their
  router hostnames in the dedicated `srv6ispcourse` stream
  (`docs/evidence/graylog-sources.txt`).
- **IOL CE / switch (issue #2)**: the IOL-L2 switch (`OSL-CORE1-SW`) supports
  TLS syslog and delivers messages over TLS to Graylog (source
  `OSL-CORE1-SW`, stream `srv6ispcourse`). The 31 IOL L3 CE routers use
  IOS-XE 17.15.1 which rejects `logging tls-profile` and
  `logging host ... transport tls` (`% Unrecognized command`,
  `docs/evidence/graylog-iol-ce-gap.txt`); no plaintext fallback is
  configured (local console/buffer logging only) and the platform gap is
  recorded in issue #2.
- **Jump PC (issue #3)**: Debian 12 image rebuilt with rsyslog +
  rsyslog-gnutls; `omfwd`/`gtls` forwards to `172.20.32.1:6514` with
  `x509/name` server verification against the mounted lab CA and mTLS using
  the host-only client certificate/key (bind-mounted read-only). An SSH
  password login to `172.20.32.250` produced sshd messages in Graylog with
  source `OSL-CORE1-PC` in stream `srv6ispcourse`
  (`docs/evidence/graylog-sources.txt`).
- **Stream / retention / dashboard (issue #4)**: `bootstrap_graylog.py`
  idempotently maintains the TLS input, the IOL trailing-colon source
  extractor, index set `srv6ispcourse` (daily rotation P1D, 30-index
  deletion retention, 1 shard/0 replicas, writable), stream
  `srv6ispcourse` (exact `gl2_source_input` rule, removed from Default
  Stream, routed to the dedicated index set) and the
  `srv6ispcourse - Device Logs` starter dashboard cloned from Sources.
  REST verification shows 36/36 XRd routers, `OSL-CORE1-SW` and
  `OSL-CORE1-PC` in the stream, 0 non-input messages and 0 Graylog internal
  messages in the stream. Re-running the bootstrap reports all objects
  existing (idempotent).
- **Documentation (issue #5)**: `docs/graylog.md` documents architecture,
  storage, TLS/PKI model and rotation, access, bootstrap, device
  configuration and verification, plus the internal-transport hardening
  (issue #6); README/AGENTS/deployment docs updated.
- **Post-redeploy baseline**: clean clab-api redeploy (12:44 UTC, 69 nodes /
  110 links); after XRd boot `scripts/provision_syslog_ca.py` reported
  `SUMMARY total=37 imported=36 skipped=1 failed=0` (36 XRd imported, switch
  already trusted); `verify_management.sh` returned `RESULT pass=72 fail=0`
  (`docs/evidence/management-ssh.out`); `verify_network.sh` exited 0 with
  36/36 XRd management pings, IS-IS neighbours up, BGP VPNv4 baseline and all
  six CE-to-CE pings at 100% (`docs/evidence/network-baseline.out`).

## 8. Graylog internal transport TLS and authentication (issue #6)

Evidence: `docs/evidence/graylog-internal-tls.out`.

- **Graylog UI/API HTTPS:** `GRAYLOG_HTTP_ENABLE_TLS=true` with the lab server
  certificate/key (`graylog-syslog-tls`); plain HTTP on port 9000 fails
  (`curl` rc 52), while HTTPS with `/srv/lab/graylog-ca.crt` verification
  returns `ALIVE`. TLS 1.3 negotiated `TLS_AES_256_GCM_SHA384` and TLS 1.2
  negotiated `ECDHE-RSA-AES256-GCM-SHA384`, both verify OK; CBC-SHA1 and
  CBC-SHA256 suites were rejected.
- **Graylog → OpenSearch:** security plugin enabled with TLS on transport and
  HTTP using certs from `graylog-internal-tls`; explicit TLS 1.2/1.3 and
  AEAD-only cipher lists in `opensearch.yml`/JVM options. Unauthenticated and
  wrong-password requests get HTTP 401; the `graylog` user (bcrypt hash in the
  out-of-band `graylog-db-auth` secret, mapped to `all_access`) gets cluster
  health `yellow` (single node, 10 primary shards). TLS 1.3
  `TLS_AES_128_GCM_SHA256` and TLS 1.2 `ECDHE-RSA-AES256-GCM-SHA384` verify OK;
  CBC-SHA1/SHA256 suites were rejected with a handshake failure alert.
- **Graylog → MongoDB:** `mongod --auth --tlsMode requireTLS`, TLS 1.0/1.1
  disabled and explicit AEAD-only `opensslCipherConfig` /
  `opensslCipherSuiteConfig`. Plaintext client is rejected; TLS without
  credentials fails `listDatabases` with `requires authentication`; TLS+SCRAM
  with the least-privilege `graylog` user (`readWrite` on `graylog`) returns
  ping `1`. TLS 1.3 `TLS_AES_256_GCM_SHA384` and TLS 1.2
  `ECDHE-RSA-AES256-GCM-SHA384` verify OK; CBC-SHA1/SHA256 suites were
  rejected.
- **No regression:** all 36 XRd routers remain present in the
  `srv6ispcourse` stream over the existing syslog-over-TLS input; a new jump-PC
  test message arrived in the stream (`OSL-CORE1-PC`); existing Graylog
  messages (e.g. `OSL-CORE1-P1`) remain searchable over HTTPS; the Graylog web
  UI search against the `srv6ispcourse` stream executes successfully over HTTPS
  (e.g. 2,127 results for the last day after the internal TLS rollout, with the
  in-cluster `GRAYLOG_HTTP_PUBLISH_URI` set to the FQDN for verified node API
  proxying); no Graylog errors in the recent logs. Services remain ClusterIP-only
  except the existing `graylog-syslog` externalIP `172.20.32.1:6514/tcp`.

## 9. Prometheus and SNMP exporter monitoring (2026-12-23)

Stack: `prom/prometheus:v3.17.0` and `prom/snmp_exporter:v0.31.0` in the
`monitoring` namespace on bob k3s, 10 GiB local-path PVC for Prometheus,
`prometheus-tunnel.service` on bob loopback `127.0.0.1:9090`. Full evidence:
`docs/evidence/monitoring-verification.out`.

- **Coverage:** 68/68 SNMP targets up (`up{job="snmp"}`: 68 series, 0 down) —
  36 XRd (`platform="xr"`), 31 IOL CE (`platform="iol-ce"`) and
  `OSL-CORE1-SW` (`platform="iol-switch"`). `ifOperStatus` has 503 series;
  example sampled metrics: `sysName{device="CE-NTNU-1"}="CE-NTNU-1.lab"`,
  `sysUpTime{device="OSL-CORE1-P1"}=27539`, 9 interfaces on
  `OSL-CORE1-P1`, 13 on `OSL-CORE1-SW`, 7 on `CE-NTNU-1`. Prometheus
  self-scrape is up.
- **SNMPv3 security evidence:**
  - XRd (e.g. `OSL-CORE1-P1`): `show snmp user` has `User Name: snmpmon`;
    `show snmp group` shows `LAB-MON` read-only view `LAB-READ` with
    `IPv4 SNMP-ALLOW`; `show running-config snmp-server` shows
    `snmp-server user snmpmon LAB-MON secure-v3 auth sha-512 encrypted
    encryption-aes <type6> priv aes 256 encrypted encryption-aes <type6>` and
    no community statements. XRd type6 master key/AES enabled.
  - IOL CE (e.g. `CE-NTNU-1`): `show snmp user` shows
    `Authentication Protocol: SHA512`, `Privacy Protocol: AES256`, group
    `LAB-MON`; `show snmp group` shows `security model:v3 priv`, read view
    `LAB-READ`, access-list `SNMP-ALLOW`.
  - `OSL-CORE1-SW` (IOL-L2 platform gap): its image rejects SHA-2 auth
    passwords (`%Error in Authentication password`) and has no `priv` group
    support (`snmp-server group ... v3 priv` rejected); `show snmp user` shows
    `Authentication Protocol: SHA` (authNoPriv), group security model
    `v3 auth`, read view `LAB-READ`, access-list `SNMP-ALLOW`. No community
    fallback is configured.
  - ACL `SNMP-ALLOW` permits SNMP UDP/161 only from `172.20.32.1` (source seen
    at the devices from the k3s pod egress), `10.2.0.3` and the k3s pod/service
    networks `10.42.0.0/16`/`10.43.0.0/16`; everything else is denied.
  - Per-device random auth/priv passwords and the XRd master key live only in
    host-only `/home/cave/.clab/srv6ispcourse-secrets/snmpv3.json` (mode 600)
    and Kubernetes Secret `monitoring/snmp-exporter-config`; no credentials in
    Git or ConfigMaps.
- **Prometheus transport:** UI/API HTTPS-only with lab CA certificate;
  `prometheus-tunnel.service` active on `127.0.0.1:9090` (no non-loopback
  bind). TLS 1.3 `TLS_AES_128_GCM_SHA256` and TLS 1.2
  `ECDHE-RSA-AES256-GCM-SHA384` verify OK; CBC-SHA1 rejected; plain HTTP
  rejected (HTTP 400).
- **Prometheus → snmp_exporter mTLS:** without a client certificate a TLS 1.2
  handshake fails with alert 40 / `certificate required` and HTTPS returns no
  response; with the Prometheus client certificate TLS 1.3/1.2 verify OK and
  HTTPS returns `200`; CBC-SHA1 rejected. `snmp-exporter` Service is ClusterIP
  only port 9116; `monitoring-tls` and `snmp-exporter-config` are Kubernetes
  secrets.
- **Lab baseline after clean redeploy:** clean clab-api destroy/deploy of 69
  nodes / 110 links (2026-12-23 02:54 UTC, later 70 nodes / 111 links after
  `OSL-CORE1-XE1` was added); `provision_syslog_ca.py` reported
  `total=37 imported=37 failed=0` and `provision_snmpv3.py` reported
  `SUMMARY total=68 ok=68 failed=0`, proving SSH management reachability to
  all 68 devices; `verify_network.sh` exited 0 with all six CE-to-CE pings
  100% (`docs/evidence/network-baseline.out`); the earlier management baseline
  `RESULT pass=72 fail=0` remains in `docs/evidence/management-ssh.out`.

## 10. Helm migration and declarative secret provisioning (issue #11)

All four k3s stacks (`graylog`, `monitoring`, `otel-collector`, `gitlab`) are
now Helm releases installed from local charts under `infra/k8s/` and adopted
in place with `helm upgrade --install --take-ownership`. Evidence:
`docs/evidence/helm-migration-verification.out`.

- **Data safety:** ZFS snapshot `vmpool/lab@srv6-k8s-pre-helm-20261223` and
  export `/srv/lab/backups/k8s-pre-helm-20261223/resources.yaml` were taken
  before adoption. All eight PVCs kept the same volume names/UUIDs, all pods
  kept the same names/ages/restart count 0 (no recreate/restart), and chart
  PVCs carry `helm.sh/resource-policy: keep`.
- **Rendered diff before adoption:** `kubectl diff` against `helm template`
  showed only metadata additions (Helm labels/annotations and the PVC keep
  annotation); no pod template, Service, ConfigMap data or StatefulSet spec
  changes. `monitoring` `files/snmp.yml` and `files/prometheus.yml` were
  byte-identical to the live Secret/ConfigMap before adoption.
- **Secrets:** `tools/provision_secrets.py` imported all nine existing
  Secrets into the local git-ignored store `infra/k8s/.secrets/` (mode
  700/600) with no rotation; the first apply reported every Secret unchanged
  (same resourceVersions) and `--check` passed all 9 Secrets and both host
  files. Chart `secret-requirements.yaml` files declare CA certs, lab-CA key
  pairs, random credentials, bcrypt templates, host files and generated config.
- **No regression:** `verify_charts.sh` checks Helm releases/ownership, PVC
  keep policy, secret sync, ClusterIP-only Services, loopback tunnels
  (`127.0.0.1:9000/9090/8443`), and 69 lab containers; `verify-gitlab.sh` and
  `verify-otel.sh` pass with new Helm release checks; Prometheus still reports
  68/68 SNMP targets up and Graylog/GitLab health endpoints remain healthy.

## 11. IOS-XE c8000v node and `meridianciscomdt` gNMI gateway (2026-12-23)

`OSL-CORE1-XE1` (c8000v IOS-XE 17.10.01a, `172.20.32.60`, Gi2 to
`OSL-CORE1-SW:Ethernet0/2`) was added (`70 nodes / 111 links`). The base qcow2
was factory-reset to clear the pnetlab `objstore:/iosxe_config` (CVAC was
ignoring containerlab `startup-config`); the thin vrnetlab image bind-mounts
it read-only. CVAC config application, management SSH, `MGMT-IN`/`DATA-IN`
ACLs, RFC 5425 TLS syslog (Graylog CA), `GNMI_TRUST` PKCS#12 import from the
lab CA, and active `network-premier` / `dna-premier` license were verified.
Ports 443/830/9339/57400 are closed; only 22 is open from bob.

The `meridianciscomdt` gateway (Go, `openconfig/gnmic` pkg/api, OTLP/gRPC
mTLS) and its `mdtgateway` Helm chart + `telemetry/mdt-gateway-tls` Secret
were built. End-to-end verification used a local mTLS gNMI test server
(server cert CN `OSL-CORE1-XE1`, client cert required) because no available
IOS-XE image supports gNMI: c8000v 17.10.01a and CSR1000v 17.03.02/17.3.5
both reject `gnxi` (no `gnmib` process), IOL-L2/L3 have no gNMI and the
pnetlab cat9000v image directory is empty. Gateway stats reached 495+ points,
164+ OTLP batches, 0 errors/dropped; the real OTel collector debug exporter
recorded 3 metrics / 3 datapoints every 2 s; TLS 1.3 and TLS 1.2
ECDHE-AES-GCM verified, no-client-cert rejected, TLS 1.1 unavailable.
Evidence: `docs/evidence/mdt-gateway-verification.out`; runbook
`docs/mdt-gateway.md`. A gNMI-capable IOS-XE image (c8000v 17.14+ or
Catalyst 9000v/C9300) is the remaining blocker for live IOS-XE MDT.

## 12. Dedicated IOS-XR gNMI target `OSL-CORE1-XR1` and live gateway (2026-12-23)

Because no available IOS-XE image supports gNMI, a dedicated management-only
XRd 27.1.1.20I node `OSL-CORE1-XR1` (`172.20.32.61`, lab now 71 nodes / 111
links) was added. `provision_mdt_gnmi_xrd.py` generated a router-side RSA
4096 key `GNMI_KEY`, enrolled a CSR, signed it with the lab CA (SAN
`OSL-CORE1-XR1` / `osl-core1-xr1.srv6ispcourse.local` / `172.20.32.61`),
imported it into trustpoint `GNMI_TRUST`, created local user `gnmi-client`
for cert-CN mapping, configured the named gRPC server `GNMI` (port 57400,
listen `172.20.32.61`, services GNMI only, TLS 1.2/1.3 mutual with six
explicit ECDHE AEAD TLS 1.2 suites, metadata authentication disabled, gNSI
authz default-policy allow-all) and applied the `GNMI-MGMT-IN` MgmtEth ingress
ACL (only `172.20.32.1` for 57400, syslog return 6514, SSH 22 and ICMP;
deny all). The script was verified from a clean reset and on idempotent rerun.

The `mdt-gateway` Helm release (telemetry namespace) is deployed and streams
five OpenConfig state paths from `OSL-CORE1-XR1` over mTLS to the OTel
collector over mTLS: pod 1/1 Running, non-root, read-only rootfs, no Service;
gNMI 0.10.0, 1179 supported models, subscription in sync, 66 notifications /
498 points / 6 OTLP batches after 3 min with 0 errors/dropped; collector debug
exporter logs 83 metrics / 83 data points per 30 s batch. TLS 1.3 and TLS 1.2
ECDHE AES-GCM accepted with server certificate verification OK; TLS 1.1
rejected; no client certificate rejected (`tls: certificate required`);
cert-only gnmic works with no username/password; jump PC `.250` is blocked on
SSH/gNMI/ICMP by the ACL. Evidence:
`docs/evidence/mdt-gateway-xr-verification.out`; runbook
`docs/mdt-gateway.md`. `verify_charts.sh` PASS (5 releases, 71 containers);
SNMP 68/68 up. The original IOS-XE gNMI router/switch target remains blocked
by available images.

## 13. All 37 IOS-XR gNMI targets streaming to OpenTelemetry (2026-12-23)

`provision_mdt_gnmi_xrd.py` was extended to provision every IOS-XR lab
device (36 P/PE XRd + dedicated `OSL-CORE1-XR1`, inventory
`scripts/mdt_xrd_devices.json`) with the hardened gNMI profile (per-router
RSA 4096 key and lab-CA-signed cert in `GNMI_TRUST`, local cert-CN user
`gnmi-client`, named gRPC server `GNMI` on 57400 bound to the mgmt IP,
TLS mutual 1.2/1.3 with six explicit ECDHE AEAD TLS1.2 suites, metadata auth
disabled, gNSI authz default-policy allow-all, `GNMI-MGMT-IN` MgmtEth ACL
with gNMI only from `172.20.32.1` and SSH/ICMP from `172.20.32.1` and the
jump PC `.250` plus SNMP UDP/161 from monitoring sources). Provisioning:
`SUMMARY total=37 ok=37 failed=0`; all 37 TCP/57400 reachable.

The `mdt-gateway` Helm release was upgraded to revision 2 with all 37 targets
(5 OpenConfig state paths each, sample 30s, batch 10000, resources
200m/128Mi requests and 1000m/512Mi limits). Pod Running 1/1, 37
`gNMI client created`, 37 `subscription in sync`, 0 subscription errors,
0 ERROR-level logs; stats at ~60s: 2144 notifications, 18004 points, 37
syncs, 0 OTLP errors/dropped; OTel collector logs 37 resource metrics /
9002 metrics / 9002 data points per 30 s batch; pod ~21-41m CPU, ~28 MiB
memory. Jump PC gNMI to `OSL-CORE1-XR1` and `OSL-CORE1-P1` is blocked by the
ACL while jump PC SSH to baseline XRds remains available for lab management.
Evidence: `docs/evidence/mdt-gateway-all-xrd-verification.out`. After the redeploy the baseline stacks were restored: `provision_syslog_ca.py` `SUMMARY total=39 imported=39 skipped=0 failed=0` and `provision_snmpv3.py` `SUMMARY total=68 ok=68 failed=0`; Prometheus SNMP targets 68/68 up.

## 14. LLDP enabled on all 71 lab nodes (2026-12-24)

LLDP is now enabled on every lab node; no CDP configuration was found in the
repository or devices. Generator (`tools/build_lab.py`) changes were
regenerated into the lab configs:

- **37 XRd routers** (36 P/PE + dedicated `OSL-CORE1-XR1`): global `lldp` in
  every startup config (`configs/xrd/*.cfg`, `configs/xrd-mdt/OSL-CORE1-XR1.cfg`).
- **31 IOL CEs, IOL-L2 switch `OSL-CORE1-SW`, c8000v `OSL-CORE1-XE1`**:
  `lldp run` in startup configs (IOL CEs/switch `.partial`, XE `.cfg`).
- **Debian jump PC `OSL-CORE1-PC`**: `lldpd` installed in the jump-pc image
  (`srv6ispcourse/jump-pc:debian12` rebuilt with `lldpd`), entrypoint starts
  `/usr/sbin/lldpd` before sshd (creates `/run/lldpd`). The running container
  was also patched with `lldpd` and the updated entrypoint so it is active
  immediately and survives a container restart.
- Added read-only verification script
  `labs/srv6ispcourse/scripts/verify_lldp.py` (queries every node over SSH and
  `lldpcli` in the jump PC container): `SUMMARY total=71 enabled=71 failed=0`.
- Verified data-link and host neighbours, e.g.:
  - `OSL-CORE1-P1`: 6 LLDP neighbours on its 6 data interfaces (4 backbone +
    `CE-NGRID-OSL1` + `CE-UIO-1`);
  - `TRD-CORE1-P1`: 8 neighbours (4 backbone/pair + 4 CE attachments);
  - `CE-NTNU-1`: `Status: ACTIVE`; sees `TRD-CORE1-P1` on `Et0/1`,
    `HAM-PE1-1` on `Et0/2`, and management-network peers on its `Et0/0`
    management port (the clab management network is one flat L2 bridge);
  - `OSL-CORE1-SW`: sees `OSL-CORE1-PC` on `Et0/1`, `OSL-CORE1-XE1` on
    `Et0/2` (plus mgmt-network peers on `Et0/0`);
  - `OSL-CORE1-XE1`: active on Gi1/Gi2; `OSL-CORE1-PC` (`lldpcli`) sees the
    switch on `eth1` and mgmt peers on `eth0`;
  - `OSL-CORE1-XR1`: `lldp` configured/enabled (0 neighbours as the
    dedicated management-only node).

Evidence: `docs/evidence/lldp-verification.out` (all-node summary plus
representative `show lldp neighbors` / `lldpcli` transcripts).

