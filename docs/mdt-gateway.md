# Model-driven telemetry: `meridianciscomdt` gNMI gateway (live IOS-XR target)

The project is the separate `meridianciscomdt` repository
(`C:\Development\MeridianSystem\meridianciscomdt`): a Go service that dials
Cisco devices over **gNMI dial-in** using the `openconfig/gnmic` Go library
(`github.com/openconfig/gnmic/pkg/api`) and streams every received gNMI leaf to
the OpenTelemetry collector as OTLP metrics over mTLS.

```
 IOS-XR 27.1.1.20I (XRd OSL-CORE1-XR1)        meridianciscomdt (k3s/telemetry)          otel-collector (k3s/telemetry)
  gRPC named server GNMI :57400  <--- mTLS ---  gnmic pkg/api client, STREAM subscribe   --- mTLS OTLP/gRPC --->  otel-collector:4317
  lab-CA server cert (router RSA 4096),         every gNMI leaf -> OTLP metric
  cert-only auth via CN=gnmi-client,            (gauge/sum/string value attr)
  GNMI-MGMT-IN ACL (172.20.32.1 only)
```

## Current status (2026-12-23)

- **Live target: `OSL-CORE1-XR1`, a dedicated XRd 27.1.1.20I node**
  (`172.20.32.61`, management network only, no data link to the baseline
  routers). It was added specifically for gNMI/MDT because IOS-XR supports
  gNMI dial-in (Capabilities/Get/Set/Subscribe, SAMPLE/ON_CHANGE/
  TARGET_DEFINED; 1179 YANG models and gNMI 0.10.0 advertised). The gateway
  deployment and its Helm chart are live and streaming to the OTel collector.
- **Original IOS-XE router/switch requirement remains blocked** by images:
  c8000v 17.10.01a, CSR1000v 17.03.02 (reports 17.3.5) and IOL-L2/L3 have no
  `gnxi`/`gnmib` gNMI implementation, and the pnetlab `cat9000v-17-10-01prd7`
  image directory is empty. `OSL-CORE1-XE1` (c8000v) stays in the lab as the
  hardened, gNMI-ready IOS-XE node; supplying a c8000v IOS-XE 17.14+ or
  Catalyst 9000v/C9300 image would let us add an IOS-XE target to the same
  gateway (`provision_mdt_gnmi.py` is ready for the `gnxi` CLI path).

## Security intent (AGENTS.md 4.1)

1. **Transport**: gNMI is TLS-only on port 57400. The IOS-XR named gRPC
   server `GNMI` exposes only the `GNMI` service, is bound to
   `listen-addresses 172.20.32.61`, and has TLS enabled (`tls mutual`, TLS
   min 1.2 / max 1.3). TLS 1.2 cipher suites are explicitly restricted
   (`tls cipher default disable` then enable only the six ECDHE AEAD suites:
   `ecdhe-rsa/ecdsa-chacha20-poly1305`, `ecdhe-rsa/ecdsa-aes128-gcm-sha256`,
   `ecdhe-rsa/ecdsa-aes256-gcm-sha384`); TLS 1.3 uses its fixed AEAD suites.
   There is no plaintext gNMI listener; `show emsd server all detail` confirms
   TLS-Mutual, TLS 1.2–1.3, trustpoint `GNMI_TRUST`, metadata authentication
   disabled, and only the six safe TLS 1.2 ciphers operational.
2. **PKI (server)**: the trusted router RSA 4096 key `GNMI_KEY` is generated
   on `OSL-CORE1-XR1` (private key never leaves the router);
   `provision_mdt_gnmi_xrd.py` configures trustpoint `GNMI_TRUST`
   (`enrollment terminal`, `subject-name CN=OSL-CORE1-XR1`,
   `rsakeypair GNMI_KEY`), authenticates the lab CA, runs
   `crypto ca enroll GNMI_TRUST` to get a CSR, signs it with the lab CA
   (`/srv/lab/graylog-pki`, SHA-384, SAN DNS `OSL-CORE1-XR1`,
   `osl-core1-xr1.srv6ispcourse.local`, IP `172.20.32.61`, EKU serverAuth)
   and imports the certificate with `crypto ca import ... certificate`. The
   revocation challenge is stored host-only
   (`/srv/lab/graylog-pki/gnmi-server-OSL-CORE1-XR1.challenge`, mode 600).
3. **PKI (client) + authentication**: `tls mutual` requires a client
   certificate signed by the lab CA. This IOS-XR 27.1 release maps the client
   certificate CN to a local XR username and therefore requires platform
   metadata authentication to be disabled for cert-only mode
   (`metadata-authentication disable`). The gateway's existing `gnmi-client`
   client certificate (CN `gnmi-client`, issued by
   `provision_secrets.py` into the `telemetry/mdt-gateway-tls` Secret) maps
   to a local XR user `gnmi-client` (`group root-lr`, `group cisco-support`;
   its random secret is stored host-only in
   `/srv/lab/graylog-pki/gnmi-xr1-user.secret`, unused for gNMI). No
   username/password is configured in the gateway or Secret. Connections
   without a client certificate are rejected (`tls: certificate required`).
   Because IOS-XR 26.4.1+ denies all gRPC RPCs when no gNSI authorization
   policy is installed, the script sets
   `grpc gnsi service authz default-policy allow-all` (the only service
   exposed on the server is `GNMI`).
4. **ACLs**: `ipv4 access-list GNMI-MGMT-IN` is applied ingress on
   `MgmtEth0/RP0/CPU0/0`: permits only TCP 57400 from `172.20.32.1`
   (gateway/k3s node source), TCP source port 6514 return from `172.20.32.1`
   (RFC 5425 TLS syslog from Graylog), SSH 22 from `172.20.32.1`, ICMP from
   `172.20.32.1`, and `deny ipv4 any any`. Verified from the jump PC
   (`172.20.32.250`): SSH, gNMI and ICMP to `172.20.32.61` are blocked; from
   bob (`172.20.32.1`) they are allowed.
5. **Gateway**: `meridianciscomdt` has no insecure/skip-verify option; strict
   YAML parsing rejects unknown fields (including `insecure: true`), TLS is
   pinned to 1.2/1.3 with ECDHE+AEAD suites, and the OTLP exporter uses mTLS
   with the collector's lab-CA certificate and `otel-client` client cert. The
   only listener is `127.0.0.1:8080` (`/healthz`, `/stats`) inside the pod,
   probed with `-healthcheck`; the container runs non-root (UID 65532),
   read-only rootfs, all caps dropped.
6. **No plaintext fallback**: if the target cannot meet the TLS requirement
   there is no plaintext gNMI; the gateway logs the failure and retries.

## Lab nodes

### `OSL-CORE1-XR1` (dedicated IOS-XR MDT/gNMI target)

- Containerlab kind `cisco_xrd`, image `srv6ispcourse/xrd-cp:27.1.1.20I`
  (wrapper with `XR_RLIMIT=4096` calvados bootstrap bind), mgmt
  `172.20.32.61/22`, `XR_BOOT_DELAY=0`, no data links (management-only).
- Startup config `configs/xrd-mdt/OSL-CORE1-XR1.cfg`: hostname,
  `username cave` + SSH RSA key, `domain name srv6ispcourse.local`, static
  mgmt default route template, RFC 5425 TLS syslog to Graylog
  (`GRAYLOG_CA` trustpoint, `logging tls-server GRAYLOG`), no NETCONF/RESTCONF.
- Provisioned by `labs/srv6ispcourse/scripts/provision_mdt_gnmi_xrd.py`
  (root on bob, idempotent): validates/generates key/cert/trustpoint/user,
  applies the gRPC server config and ACL, commits and prints the resulting
  grpc/ACL config. Re-run after every redeploy.
- `provision_syslog_ca.py` now includes `.61` in its XRd list
  (`SUMMARY total=39 ...`).

### `OSL-CORE1-XE1` (IOS-XE c8000v, kept ready)

- Thin vrnetlab image `srv6ispcourse/c8000v:17.10.01a` binding the cleaned
  qcow2 `/srv/lab/images/c8000v-17.10.01a/virtioa.qcow2` read-only (original
  pnetlab qcow2 at `virtioa.pnetlab-orig.qcow2`; factory-reset cleaned
  `objstore:/iosxe_config` that made CVAC ignore containerlab start config).
- Mgmt `172.20.32.60`, Gi2 `192.0.2.1/30` to `OSL-CORE1-SW:Ethernet0/2`,
  `platform console serial`, `license network-premier addon dna-premier`,
  `MGMT-IN`/`DATA-IN` ACLs, TLS syslog, `GNMI_TRUST` PKCS#12 import and
  `provision_mdt_gnmi.py` (exits 3 on 17.10.01a because `gnxi` is absent).
  It is not a gNMI target until a gNMI-capable IOS-XE image is supplied.

## Gateway (`meridianciscomdt`)

- Go service (`github.com/darrenstarr/meridianciscomdt`) using
  `github.com/openconfig/gnmic/pkg/api` for target creation, TLS dial-in,
  Capabilities and `SubscribeStreamChan`, and OTLP protobuf/gRPC export.
- One STREAM subscription with OpenConfig state subtrees:
  `/openconfig-interfaces:interfaces/interface/state`,
  `/openconfig-system:system/state`,
  `/openconfig-platform:components/component/state`,
  `/openconfig-network-instance:network-instances/network-instance/state`,
  `/openconfig-lldp:lldp/interfaces/interface/state`, sample interval 30s.
  Paths/modes live in `infra/k8s/mdtgateway/files/config.yaml` (copied from
  `meridianciscomdt/config/meridianciscomdt.yaml`).
- Translation: every gNMI leaf becomes an OTLP metric. Numeric gauges;
  cumulative monotonic sums for counter-like paths; bool 0/1 gauges;
  string/bytes as a gauge with `value=<string>` attribute so no data is
  dropped. Path list keys become datapoint attributes (`interface.name=...`,
  `array_index=...` for JSON arrays); resource attributes include
  `service.name=meridianciscomdt`, `device.name=OSL-CORE1-XR1`,
  `device.address`, `device.site=OSL-CORE1`, `device.platform=XRd`,
  `device.os=IOS-XR 27.1.1.20I`.
- Helm chart `infra/k8s/mdtgateway/` (release `mdt-gateway`, revision 1,
  namespace `telemetry`), image `meridianciscomdt:0.1.0` imported into k3s
  containerd; out-of-band Secret `telemetry/mdt-gateway-tls` holds the lab CA,
  `gnmi-client` cert/key and `otel-client` cert/key. No Service; pod is
  Running 1/1 with read-only rootfs, non-root 65532, all caps dropped.

## Deploy / reprovision

After the lab is deployed via clab-api:

```bash
# on bob
WORKERS=2 python3 /home/cave/.clab/srv6ispcourse/scripts/provision_syslog_ca.py
python3 /home/cave/.clab/srv6ispcourse/scripts/provision_snmpv3.py
sudo python3 /home/cave/.clab/srv6ispcourse/scripts/provision_mdt_gnmi_xrd.py
sudo python3 /home/cave/.clab/srv6ispcourse/scripts/provision_mdt_gnmi.py   # IOS-XE, returns 3 until image supports gnxi
sudo python3 /home/cave/.clab/k8s/tools/provision_secrets.py --chart mdtgateway
sudo python3 /home/cave/.clab/k8s/tools/deploy_charts.py --only mdtgateway
sudo python3 /home/cave/.clab/k8s/tools/provision_secrets.py --check
```

Gateway image build: `go test ./...`, `go build -o bin/meridianciscomdt
./cmd/meridianciscomdt`, `docker build -t meridianciscomdt:0.1.0 .`, then
`docker save meridianciscomdt:0.1.0 | sudo k3s ctr -n k8s.io images import -`.

## Verification

Evidence:
- `docs/evidence/mdt-gateway-xr-verification.out` (live XRd target)
- `docs/evidence/mdt-gateway-verification.out` (gateway test server + c8000v hardening, earlier)

Verified 2026-12-23:
- **Live gNMI dial-in on `OSL-CORE1-XR1`**: gateway pod Running 1/1; log shows
  `gNMI client created`, `subscription started ... paths:5`,
  `gNMI capabilities ... gNMI 0.10.0 encodings [4,3,2] supported_models:1179`,
  `subscription in sync`; `/stats` via logs: after 3 min `gnmi_notifications:66`,
  `gnmi_points:498`, `otlp_batches:6`, `otlp_errors:0`, `otlp_dropped:0`.
  The real OTel collector debug exporter logs `metrics: 83 data points: 83`
  every 30 s.
- **TLS**: TLS 1.3 (`TLS_AES_128_GCM_SHA256`/X25519MLKEM768) and TLS 1.2
  (`ECDHE-RSA-AES256-GCM-SHA384`, X25519 temp key) accepted with server cert
  CN `OSL-CORE1-XR1` verification OK; TLS 1.1 rejected; gnmic without a
  client certificate fails with `tls: certificate required`; gnmic with the
  lab `gnmi-client` cert and no username/password succeeds (cert-only, CN
  mapped to XR user `gnmi-client`). `show emsd server all detail` confirms
  TLS-Mutual, min 1.2/max 1.3, only the six safe ECDHE AEAD TLS 1.2 suites
  operational, `metadata-authentication disabled`, services `GNMI`, listen
  address `172.20.32.61`.
- **ACL**: `show access-lists GNMI-MGMT-IN` shows the 5 rules with matches on
  57400/6514/22; jump PC `.250` is blocked on SSH/gNMI/ICMP; bob `.1`
  allowed.
- **Certificate**: `show crypto ca certificates GNMI_TRUST` shows lab CA
  (SHA-1 `04C6BF7E...`) and router cert Subject
  `unstructuredName=OSL-CORE1-XR1.srv6ispcourse.local,CN=OSL-CORE1-XR1`,
  Issuer `CN=srv6ispcourse Graylog Lab CA`, valid to 2029-03-27, associated
  trustpoint `GNMI_TRUST`.
- **Provisioning reproducibility**: reset XR1 crypto/grpc/user/ACL/domain and
  reran `provision_mdt_gnmi_xrd.py`: generated 4096-bit key, enrolled/signed/
  imported cert, created cert-mapped user, configured gRPC + ACL, committed;
  second run skipped all steps (idempotent).
- **Chart/lab sanity**: `verify_charts.sh` PASS (5 Helm releases, namespace
  ownership, secrets, 71 lab containers Up); `provision_secrets.py --check`
  passes; SNMP targets 68/68; syslog CA 36 XRd + switch + XE + XR1.

Not yet verified: live IOS-XE gNMI (still blocked by images) and the
"single IOS-XE switch" target (IOL-L2 has no gNMI; no cat9kv/c9300 image).

