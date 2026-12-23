# Prometheus and SNMP Exporter

The `srv6ispcourse` lab network is monitored from the k3s cluster on `bob`
(`cave@10.2.0.3`) by a dedicated Prometheus + `snmp_exporter` stack in the
`monitoring` namespace. The monitoring Helm chart, secret requirements, module
definitions and render script live in `infra/k8s/monitoring/`; shared
provisioning/deploy scripts live in `infra/k8s/tools/`; the device-side SNMPv3
credentials are provisioned from a host-only secret on bob.

The stack follows the encryption-first policy in `AGENTS.md` §4.1: SNMPv3
authPriv wherever the platform supports it, TLS for the Prometheus UI/API,
mutual TLS between Prometheus and `snmp_exporter`, no public listeners, and no
credentials or private keys in Git.

## Scope and summary

- **Monitored devices:** all **68 SNMP-capable lab network devices** — 36 XRd
  P/PE routers, 31 IOL L3 CE routers and `OSL-CORE1-SW`. `OSL-CORE1-PC` is a
  Debian host and is not SNMP-managed by this stack.
- **Scrape module:** `lab_mib` in `infra/k8s/monitoring/snmp-exporter/modules.yml`,
  combining the standard `system` and IF-MIB `if_mib` modules (39 interface
  metrics plus 12 system metrics, including `sysName`, `sysUpTime`,
  `ifOperStatus`, `ifAdminStatus`, `ifHCInOctets`, `ifHCOutOctets`, interface
  errors/discards and `ifAlias`). The module definitions were extracted from the
  upstream `prom/snmp_exporter:v0.31.0` `snmp.yml`.
- **Prometheus:** `prom/prometheus:v3.17.0`, 15-day local TSDB retention on a
  10 GiB `local-path` PVC; scrape interval 60 s, timeout 30 s.
- **SNMP exporter:** `prom/snmp_exporter:v0.31.0`, ClusterIP only, TLS/mTLS only.

## Security model

### SNMPv3 from devices to `snmp_exporter`

- **XRd P/PE and IOL L3 CE routers (67 devices):** SNMPv3 **authPriv** with
  **HMAC-SHA-512 authentication** and **AES-256 privacy** (the strongest
  algorithms supported by these platforms), a unique random auth and priv
  password per device, username `snmpmon`, group `LAB-MON`.
  - XRd uses the `secure-v3` CLI (`snmp-server user ... secure-v3 auth sha-512
    clear encryption-aes ... priv aes 256 clear encryption-aes ...`) and an XRd
    type-6 AES master key (`key config-key password-encryption` +
    `password6 encryption aes`) so passwords are stored encrypted and shown as
    type-6 ciphertext in the running configuration.
  - IOL L3 CE uses IOS-XE `snmp-server user ... v3 auth sha-2 512 ... priv aes
    256 ...`.
- **OSL-CORE1-SW (IOL-L2 image) — platform gap:** the available
  `labdeploy/cisco-iol-l2:17.15.01` image accepts the SHA-2 CLI help but rejects
  SHA-2 authentication passwords (`%Error in Authentication password`) and has
  no `priv`/authPriv group support (`snmp-server group ... v3 priv` is rejected;
  group levels are `auth`/`noauth` only). The highest supported configuration is
  therefore SNMPv3 **authNoPriv with HMAC-SHA (SHA-1) authentication**, read-only
  view and source ACL. No plaintext community fallback is used. This gap should
  be revisited if a newer IOL-L2 image supports SHA-2/AES privacy.
- **Credentials:** `provision_snmpv3.py --init` creates
  `/home/cave/.clab/srv6ispcourse-secrets/snmpv3.json` (mode 600, owned by cave,
  outside Git) with the username, unique per-device auth/priv passwords and the
  XRd master key. `snmp_exporter` receives the same values only through the
  Kubernetes Secret `snmp-exporter-config/snmp.yml`; the rendered config is
  never committed.
- **Least privilege:** no SNMPv1/v2c communities are configured. SNMP access on
  every device is restricted to a read-only view (`LAB-READ`: system,
  interfaces and ifX MIBs) with no write/notify view. The ACL `SNMP-ALLOW`
  permits SNMP UDP/161 only from the lab host bridge gateway
  `172.20.32.1` (source seen by the devices from the k3s pod egress), the lab
  host `10.2.0.3`, and the k3s pod/service CIDRs `10.42.0.0/16`/`10.43.0.0/16`;
  everything else is denied. XRd logs requests against the ACL.

### Transport to/from the monitoring stack

- **Prometheus UI/API:** HTTPS only (`--web.config.file`), certificate
  `prometheus.monitoring.svc.cluster.local` signed by the lab CA (SANs include
  Prometheus service names, `localhost` and `127.0.0.1`), TLS 1.2 minimum / 1.3
  preferred, ECDHE+AEAD cipher list. Plain HTTP gets a 400 (no plaintext
  listener) and the Service is ClusterIP only. On bob,
  `prometheus-tunnel.service` forwards `127.0.0.1:9090` to the service; nothing
  binds a non-loopback host address.
- **Prometheus → snmp_exporter:** HTTPS with **mutual TLS**. `snmp_exporter`
  requires and verifies a client certificate signed by the lab CA
  (`client_auth_type: RequireAndVerifyClientCert`); Prometheus presents the
  `prometheus` certificate/key (EKU `clientAuth`+`serverAuth`). TLS 1.2 minimum
  / 1.3 preferred and ECDHE+AEAD cipher list; CBC-SHA1/SHA256 suites are
  rejected. The `snmp-exporter` Service is ClusterIP only port 9116; kubelet
  probes use TCP reachability because the HTTP handler requires a client
  certificate.
- **Secrets:** `monitoring-tls` and `snmp-exporter-config` are declared in
  `infra/k8s/monitoring/secret-requirements.yaml` and provisioned on bob by
  `infra/k8s/tools/provision_secrets.py` from the lab CA
  `/srv/lab/graylog-pki` (root-only, mode 700), existing Kubernetes Secrets or
  the generated `files/snmp.yml`. `monitoring-tls` contains `ca.crt`,
  `prometheus.crt/key`, `snmp-exporter.crt/key`; a git-ignored local store
  under `infra/k8s/.secrets/` keeps copies mode 600. Private keys never enter
  Git or ConfigMaps.
- **Deployment:** Helm release `monitoring` in namespace `monitoring` from
  `infra/k8s/monitoring/`; `prometheus-data` carries
  `helm.sh/resource-policy: keep`. The migration adopted the existing
  resources into Helm without recreating the PVC or restarting pods.

## Deployment and operations

### 1. Sync files to bob

From the repository root on Windows:

```powershell
# lab definition + provisioning scripts
tar -czf "$env:TEMP\srv6ispcourse-lab.tgz" -C labs\srv6ispcourse .
scp "$env:TEMP\srv6ispcourse-lab.tgz" cave@10.2.0.3:/tmp/
ssh cave@10.2.0.3 "tar -xzf /tmp/srv6ispcourse-lab.tgz -C /home/cave/.clab/srv6ispcourse && rm /tmp/srv6ispcourse-lab.tgz"

# all lab k8s charts/scripts (graylog, monitoring, otel, gitlab, tools)
tar -czf "$env:TEMP\srv6-k8s.tgz" -C infra k8s
scp "$env:TEMP\srv6-k8s.tgz" cave@10.2.0.3:/tmp/
ssh cave@10.2.0.3 "rm -rf /home/cave/.clab/k8s.new && mkdir -p /home/cave/.clab/k8s.new && tar -xzf /tmp/srv6-k8s.tgz --strip-components=1 -C /home/cave/.clab/k8s.new && rm /tmp/srv6-k8s.tgz && rm -rf /home/cave/.clab/k8s && mv /home/cave/.clab/k8s.new /home/cave/.clab/k8s"
```

The lab `labs/srv6ispcourse/scripts/snmp_devices.json` inventory is generated by
`tools/build_lab.py` from `data/topology.json` (no credentials).

### 2. Provision SNMPv3 on the devices (on bob)

The provisioning script uses `python3-pexpect` and SSH `cave` credentials. Run
after every clean lab deployment (the SNMPv3 config is applied at runtime and is
not stored in the Git-managed startup configs so passwords never enter Git):

```bash
# First time only: create host-only per-device credentials (mode 600)
python3 /home/cave/.clab/srv6ispcourse/scripts/provision_snmpv3.py --init

# Apply SNMPv3 views/groups/users/ACLs to all 68 devices
python3 /home/cave/.clab/srv6ispcourse/scripts/provision_snmpv3.py --workers 5

# If only the SNMP source ACL needs refreshing (e.g. after an exporter change)
python3 /home/cave/.clab/srv6ispcourse/scripts/provision_snmpv3.py --acl-only --workers 6
```

The script logs per-device results and a `SUMMARY total=68 ok=68 failed=0`.
XRd commits are slow on the loaded host (tens of seconds per device) and two
commits are used per XRd (type-6 AES enablement first, then the encrypted user),
so allow several minutes. If an XRd master-key operation is interrupted, the
`type6_server` process can crash-loop; a clean clab-api destroy + deploy (and
re-running the provisioning scripts) restores it. Do **not** `docker restart` an
individual XRd container: that tears down its containerlab veth links and
breaks backbone connectivity until the lab is redeployed.

### 3. Monitoring PKI and configuration (on bob)

Run from `/home/cave/.clab/k8s` after syncing `infra/k8s`:

```bash
sudo kubectl apply -f namespaces.yaml

# Render files/snmp.yml (credential source) and files/prometheus.yml from
# devices + host-only SNMPv3 credentials; nothing is applied directly
sudo python3 monitoring/render_monitoring_config.py

# Provision declared Secrets (imports existing Secrets on first run) and deploy
sudo python3 tools/provision_secrets.py
sudo python3 tools/deploy_charts.py --only monitoring
sudo kubectl -n monitoring rollout status deploy/snmp-exporter --timeout=120s
sudo kubectl -n monitoring rollout status deploy/prometheus --timeout=120s
```

Install the loopback tunnel for the Prometheus UI:

```bash
sudo cp /home/cave/.clab/k8s/monitoring/prometheus-tunnel.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now prometheus-tunnel.service
```

After changing the device inventory or SNMP credentials: re-run
`provision_snmpv3.py` (if device side changed), then
`monitoring/render_monitoring_config.py`, then
`tools/provision_secrets.py` and `tools/deploy_charts.py --only monitoring`
(or `helm upgrade`), and restart the deployments if the mounted
Secret/ConfigMap changed
(`sudo kubectl -n monitoring rollout restart deploy/snmp-exporter deploy/prometheus`).

### Certificate rotation

`provision_secrets.py` reuses existing certificates from its local
git-ignored store under `infra/k8s/.secrets/` (imported from Kubernetes or
`/srv/lab/graylog-pki` on first run). To rotate, delete only the specific
`monitoring-tls` local store entry (or `prometheus.*`/`snmp-exporter.*` legacy
files not yet imported), re-run `provision_secrets.py` to issue new
lab-CA-signed certificates, then restart both deployments. If the lab CA
changes, update `/srv/lab/graylog-ca.crt`, the `graylog-ca.crt`
copy/fingerprint used by devices, and the device trustpoints.

## Access and verification

### Prometheus UI/API

```powershell
ssh -L 9090:127.0.0.1:9090 cave@10.2.0.3
# open https://127.0.0.1:9090/ (trust /srv/lab/graylog-ca.crt or accept warning)
```

CLI queries on bob:

```bash
# ready/healthy (HTTPS with CA verification)
curl -s --cacert /srv/lab/graylog-ca.crt https://127.0.0.1:9090/-/ready

# all SNMP targets up
curl -s --cacert /srv/lab/graylog-ca.crt --get \
  --data-urlencode 'query=up{job="snmp"}' https://127.0.0.1:9090/api/v1/query

# sample metrics
curl -s --cacert /srv/lab/graylog-ca.crt --get \
  --data-urlencode 'query=sysName{device="CE-NTNU-1"}' https://127.0.0.1:9090/api/v1/query
curl -s --cacert /srv/lab/graylog-ca.crt --get \
  --data-urlencode 'query=ifOperStatus{device="OSL-CORE1-P1"}' https://127.0.0.1:9090/api/v1/query
```

Useful PromQL for the course:

- `up{job="snmp"}` — per-device SNMP scrape health (68 series expected).
- `sysUpTime{job="snmp"}` — device uptime.
- `ifOperStatus{job="snmp"}` / `ifAdminStatus{job="snmp"}` — interface state.
- `rate(ifHCInOctets{job="snmp"}[5m])*8` — interface inbound bits/s.
- `ifInErrors{job="snmp"}` / `ifOutDiscards{job="snmp"}` — interface errors.
- `sysName{job="snmp"}` — device names and labels (`platform`, `site`, `role`,
  `tenant`).

### Security checks

```bash
# Prometheus UI: TLS 1.3/1.2 verify OK, CBC-SHA1 rejected, plain HTTP rejected
echo | openssl s_client -connect 127.0.0.1:9090 -CAfile /srv/lab/graylog-ca.crt \
  -verify_return_error -verify_ip 127.0.0.1 -tls1_3

# snmp_exporter requires a verified client certificate (mTLS):
# without a client cert using TLS 1.2 -> handshake failure; with the Prometheus
# client cert -> verify OK and HTTP 200
sudo kubectl -n monitoring port-forward --address 127.0.0.1 svc/snmp-exporter 19116:9116 &
echo | openssl s_client -connect 127.0.0.1:19116 -CAfile /srv/lab/graylog-ca.crt \
  -verify_ip 127.0.0.1 -min_protocol TLSv1.2 -max_protocol TLSv1.2
sudo curl -s --cacert /srv/lab/graylog-ca.crt \
  --cert /srv/lab/graylog-pki/prometheus.crt --key /srv/lab/graylog-pki/prometheus.key \
  https://127.0.0.1:19116/ -o /dev/null -w '%{http_code}\n'   # 200

# Device config evidence
# IOL CE: Authentication Protocol: SHA512, Privacy Protocol: AES256
# OSL-CORE1-SW: Authentication Protocol: SHA, no Privacy Protocol (platform gap)
# XRd: show running-config snmp-server shows secure-v3 user with type6 encrypted
#      clear/priv passwords; show snmp group shows LAB-MON / LAB-READ / ACL.
```

Full verification output is captured in
`docs/evidence/monitoring-verification.out`; design notes and the IOL-L2
platform gap are recorded in `docs/verification.md` and the AGENTS Progress Log.
