# Model-driven telemetry: `meridianciscomdt` gNMI gateway

The project is the separate `meridianciscomdt` repository
(`C:\Development\MeridianSystem\meridianciscomdt`): a Go service that dials
Cisco devices over **gNMI dial-in** using the `openconfig/gnmic` Go library
(`github.com/openconfig/gnmic/pkg/api`) and streams every received gNMI leaf to
the OpenTelemetry collector as OTLP metrics over mTLS.

```
 Cisco IOS-XE target (when gNMI-capable image available)      meridianciscomdt (k3s/telemetry)          otel-collector (k3s/telemetry)
  gNMI secure server :57400  <--- mTLS ---   gnmic pkg/api client, STREAM subscribe   --- mTLS OTLP/gRPC --->  otel-collector:4317
  lab-CA server cert, client-cert auth,        every gNMI leaf -> OTLP metric
  MGMT-IN ACL (172.20.32.1 only), DATA-IN      (gauge/sum/string value attr)
  deny on Gi2, no insecure gNMI/restconf/netconf
```

## Current status and IOS-XE gNMI image blocker (2026-12-23)

The `OSL-CORE1-XE1` c8000v (IOS-XE 17.10.01a) is deployed in the lab and its
hardening (lab PKI trustpoint, management/data ACLs, disabled
RESTCONF/NETCONF/HTTP/SCP, RFC 5425 TLS syslog, license `network-premier` /
`dna-premier` active after reload) is provisioned. **gNMI is not available on
the images currently obtainable from pnetlab**:

- **c8000v 17.10.01a** (`/opt/unetlab/addons/qemu/c8000v-17.10.01a`, the image
  used for `OSL-CORE1-XE1`): the `gnxi` / `gnmi-yang` / `grpc` CLI commands are
  unrecognised (`% Invalid input detected`) and no `gnmib` process exists; the
  Cisco 17.10 gNMI feature matrix does not list Catalyst 8000V, and the c8000v
  release notes only mention gNMI subscription enhancements from 17.14.
  `show gnxi state` fails with `Line has invalid autocommand`.
- **CSR1000v 17.03.02 (Amsterdam, reports 17.3.5)**: booted for a probe; `gnxi`
  is also unrecognised there (same feature-matrix gap for CSR1000v in that
  release). The image was removed from bob after the probe.
- **Catalyst 9000v**: the pnetlab `cat9000v-17-10-01prd7` directory is empty
  and no cat9kv/c9300 image exists on the image server.
- **IOL-L2 (`OSL-CORE1-SW`) and IOL L3 CEs**: no gNMI/MDT CLI in the IOL
  images (already documented for syslog SNMP).

This blocks the "single IOS-XE router and single IOS-XE switch" gNMI target
until a gNMI-capable IOS-XE image is supplied: a c8000v image from IOS-XE
17.14+ (or newer) or a Catalyst 9000v / C9300 image. The gateway, Helm chart,
PKI provisioning and device hardening are complete and generic; the gateway
was verified end-to-end against a local mTLS gNMI test server and the real
OpenTelemetry collector (see Verification). `OSL-CORE1-XE1` remains in the lab
as the ready IOS-XE node; updating its qcow2 and running
`provision_mdt_gnmi.py` will enable gNMI on the same IP/config.

## Security intent (AGENTS.md 4.1)

1. **Transport**: gNMI is TLS-only. No insecure gNMI listener is configured;
   `gnxi secure-server` (when supported) is the only server. Client
   certificates are required and verified against the lab CA
   (`gnxi secure-client-auth` + trustpoint `GNMI_TRUST`). RESTCONF, NETCONF
   and HTTP(S) servers are disabled on the device.
2. **PKI**: `labs/srv6ispcourse/scripts/provision_mdt_gnmi.py` (root on bob)
   issues the IOS-XE server certificate from the lab CA
   (`/srv/lab/graylog-pki`: RSA 4096, SHA-384, SAN DNS `OSL-CORE1-XE1`,
   `osl-core1-xe1`, IP `172.20.32.60`, EKU serverAuth), exports a legacy
   PKCS#12 bundle (IOS-XE 17.10 only accepts the 3DES/SHA1 PBE bundle; the
   bundle contains the server cert/key and CA chain, uses a random one-time
   password, is uploaded over SSH/SCP, imported once into trustpoint
   `GNMI_TRUST`, then deleted from bootflash; SCP server is disabled again),
   and saves the config. Private keys remain root-only on bob and never enter
   Git. On `OSL-CORE1-XE1` the trustpoint import was verified manually and
   via the script (`Trustpoint GNMI_TRUST: ... Certificate configured.`).
   The gateway's client certificates (`gnmi-client` for gNMI and
   `mdt-gateway-otel-client` for OTLP) are issued from the same lab CA by
   `infra/k8s/tools/provision_secrets.py --chart mdtgateway` into the
   out-of-band Kubernetes Secret `telemetry/mdt-gateway-tls` (applied and
   verified).
3. **ACLs**: `GigabitEthernet1` (VRF `clab-mgmt`) has `MGMT-IN` inbound:
   `10 permit tcp 172.20.32.1 -> 172.20.32.60 eq 57400` (gNMI only from the
   k3s node/lab gateway source), `15 permit tcp host 172.20.32.1 eq 6514 ->
   172.20.32.60` (return traffic for RFC 5425 TLS syslog to Graylog),
   SSH `eq 22` from `172.20.32.1` and the jump PC `172.20.32.250`, ICMP echo
   from those two hosts, and `deny ip any any log`. `GigabitEthernet2` (to
   `OSL-CORE1-SW:Ethernet0/2`, `192.0.2.1/30`) applies `DATA-IN`
   (`deny ip any any log`) inbound. IOS-XE 17.10 lacks the
   `gnxi access-list` / `gnxi vrf` service-level controls (introduced in
   26.1.1 / 17.18.2), so the interface ACLs plus the gNMI client-certificate
   requirement are the enforcement points; this is recorded as a platform
   limitation.
4. **Gateway**: `meridianciscomdt` has no insecure/skip-verify option; strict
   YAML parsing rejects unknown fields (including `insecure: true`), TLS is
   pinned to 1.2/1.3 with ECDHE+AEAD suites, and the OTLP exporter uses mTLS
   with the collector's lab-CA certificate and `otel-client` client cert. The
   only listener is `127.0.0.1:8080` (`/healthz`, `/stats`) inside the pod,
   probed with `-healthcheck`; the container runs non-root (UID 65532),
   read-only rootfs, all caps dropped.
5. **No plaintext fallback**: if the target cannot meet the TLS requirement
   there is no plaintext gNMI; the gateway logs the failure and retries.

## Lab node (`OSL-CORE1-XE1`)

- Image: `srv6ispcourse/c8000v:17.10.01a` is a thin vrnetlab image (base
  `ghcr.io/srl-labs/vrnetlab-base:0.3.0` + `launch.py` + common scripts only)
  and `build_lab.py` bind-mounts the base qcow2 read-only at
  `/c8000v-17.10.01a.qcow2`; QEMU creates a per-container overlay. This avoids
  baking the 2 GB qcow2 into Docker layers on the small root disk.
- Base qcow2: `/srv/lab/images/c8000v-17.10.01a/virtioa.qcow2` (was
  `virtioa.pnetlab-orig.qcow2`). The pnetlab qcow2 contained a saved
  `objstore:/iosxe_config` day-0 config, which made IOS-XE CVAC ignore every
  containerlab `startup-config` ISO (`%CVAC-4-FILE_IGNORED ... found
  objstore:/iosxe_config earlier`). The base was cleaned by booting it once
  with KVM, running `factory-reset all` (log: `Cleaning Object Store`) and
  letting the reset reboot complete to the console prompt before a clean
  `SIGTERM` shutdown, then zero-error checked with `qemu-img check`. Each
  fresh container now applies the containerlab day-0 config (verified:
  `CVAC Configuration has been applied`, hostname/ACL/trustpoint/syslog
  configured).
- Containerlab kind `cisco_c8000v`, type `autonomous`, management
  `172.20.32.60/22` on VRF `clab-mgmt`, `CLAB_MGMT_PASSTHROUGH=true`,
  credentials `cave` / SSH key + password (`Minions12345` like the lab).
- Data link `OSL-CORE1-SW:Ethernet0/2` <-> `OSL-CORE1-XE1:Gi2`,
  `192.0.2.1/30`, inbound `DATA-IN` deny; Ethernet0/2 description updated.
- Syslog: RFC 5425 syslog-over-TLS to Graylog `172.20.32.1:6514` with
  trustpoint `GRAYLOG_CA`; CA authenticated by `provision_syslog_ca.py`
  (`172.20.32.60: iol CA imported`), TLS-handshake return traffic allowed by
  `MGMT-IN` seq 15.
- Startup config in Git: `configs/xe/OSL-CORE1-XE1.cfg` (includes
  `platform console serial`, `license boot level network-premier addon
  dna-premier`, SSH key, TLS syslog, Gi2, `DATA-IN`/`MGMT-IN`, `do write
  memory`). `provision_mdt_gnmi.py` detects the missing `gnxi` CLI on this
  image and exits with code 3 after keeping the PKI/ACL/SCP hygiene state.

## Gateway (`meridianciscomdt`)

- Go service (`github.com/darrenstarr/meridianciscomdt`) using
  `github.com/openconfig/gnmic/pkg/api` for target creation, TLS dial-in,
  Capabilities and `SubscribeStreamChan`, and OTLP protobuf/gRPC for export.
- One STREAM subscription (IOS-XE 17.10 can drop multiple subscription
  streams; fixed in 17.12.2+). Paths/modes are in
  `infra/k8s/mdtgateway/files/config.yaml` (copied from
  `meridianciscomdt/config/meridianciscomdt.yaml`); expand the path list once
  a live gNMI target is available.
- Translation: every gNMI leaf becomes an OTLP metric. Numeric gauges;
  cumulative monotonic sums for counter-like paths (path under `counters` or
  counter-like leaf names); bool 0/1 gauges; string/bytes as a gauge with
  `value=<string>` attribute so no data is dropped. Path list keys become
  datapoint attributes (`interface.name=...`, `array_index=...` for JSON
  arrays); resource attributes include `service.name=meridianciscomdt`,
  `device.name`, `device.address`, `device.site`, `device.platform`,
  `device.os`.
- Helm chart `infra/k8s/mdtgateway/` (release `mdt-gateway`, namespace
  `telemetry`), image `meridianciscomdt:0.1.0` built and imported into k3s
  containerd (`docker.io/library/meridianciscomdt:0.1.0`). The chart is
  provisioned (`mdt-gateway-tls` Secret applied) but not deployed yet because
  no gNMI target is listening on `OSL-CORE1-XE1`; deploying it now would only
  retry against a closed port.

## Deploy / reprovision

After the lab is deployed via clab-api:

```bash
# on bob
sudo python3 /home/cave/.clab/srv6ispcourse/scripts/provision_syslog_ca.py
sudo python3 /home/cave/.clab/srv6ispcourse/scripts/provision_snmpv3.py
sudo python3 /home/cave/.clab/srv6ispcourse/scripts/provision_mdt_gnmi.py   # returns 3 until image supports gnxi
sudo python3 /home/cave/.clab/k8s/tools/provision_secrets.py --chart mdtgateway
# once a gNMI-capable IOS-XE image is installed and gnxi is up:
sudo python3 /home/cave/.clab/k8s/tools/deploy_charts.py --only mdtgateway
```

Gateway image build: `go test ./...`, `go build -o bin/meridianciscomdt
./cmd/meridianciscomdt`, `docker build -t meridianciscomdt:0.1.0 .`, then
`docker save meridianciscomdt:0.1.0 | sudo k3s ctr -n k8s.io images import -`.

## Verification

Evidence: `docs/evidence/mdt-gateway-verification.out`.

Verified 2026-12-23:
- **Gateway end-to-end (no IOS-XE gNMI target available)**: a local gNMI test
  server (`127.0.0.1:57400`, lab-CA server cert CN `OSL-CORE1-XE1`, client-cert
  verification required) streamed synthetic notifications; the gateway
  binary subscribed over mTLS, received Capabilities (gNMI 0.4.0,
  JSON_IETF), synced, translated 3 leaves per 2s notification and exported
  via mTLS OTLP/gRPC to the real `otel-collector.telemetry.svc.cluster.local:4317`
  (`10.43.216.221:4317`). Stats: hundreds of notifications/points, OTLP
  batches increasing, `otlp_errors=0`, `otlp_dropped=0`; collector debug
  exporter logged `Metrics ... metrics: 3 data points: 3` every 2 s.
  TLS checks on the gateway gNMI path: TLS 1.3 and TLS 1.2
  ECDHE-RSA-AES256-GCM-SHA384 accepted with client cert verification OK; no
  client certificate rejected (`tlsv13 alert certificate required`); TLS 1.1
  unavailable.
- **`OSL-CORE1-XE1` hardening**: CVAC applied the containerlab day-0 config;
  `MGMT-IN`/`DATA-IN` ACLs present (`show access-lists`); `GNMI_TRUST`
  trustpoint imported from the lab CA (`show crypto pki trustpoint
  GNMI_TRUST`: `Certificate configured.`); license active
  (`License Level: network-premier`, addon `dna-premier`); ports 443/830/9339/
  57400 closed (22 open from bob); `show gnxi state`/`gnxi` unsupported
  (blocker documented above).
- **Unit tests**: `go test ./...` passes config validation (rejects missing
  TLS material, insecure/skip-verify-style unknown fields, non-stream modes)
  and translation (string/numeric/counter/JSON array flattening/list key
  attributes).

Not yet verified (blocked): live IOS-XE gNMI Capabilities/Subscribe,
`show gnxi state`, and real MDT path coverage (`openconfig-*` /
`Cisco-IOS-XE-*`) on the c8000v. Run `gnmic` capability/subscribe checks and
expand `files/config.yaml` paths once a gNMI-capable IOS-XE image is supplied.

## Known gap: IOS-XE switch target

The "single IOS-XE switch" target is not available: the IOL-L2 image used for
`OSL-CORE1-SW` implements no gNMI/MDT server, and the pnetlab
`cat9000v-17-10-01prd7` directory is empty. A Catalyst 9000v (or C9300)
image is needed; the gateway and device hardening are generic and can add the
switch as a second target once an image is available.

## Incident note (2026-12-23)

While building the c8000v image, the host root disk (`/dev/md0`, holding
`/var/lib/containerd` and `/var/lib/libvirt`) reached the kubelet 10%
ephemeral-storage eviction threshold and k3s evicted pods in
`logging`/`monitoring`/`telemetry`/`gitlab` (k3s DataDir is on `/srv/lab` but
pod ephemeral usage is measured on the node rootfs). `sudo docker builder
prune -f` reclaimed 4.5 GB of unused build cache, DiskPressure cleared within
seconds and the pods rescheduled and returned Ready. No PVC data was lost.
Keep an eye on `/dev/md0` free space before Docker builds on bob.
