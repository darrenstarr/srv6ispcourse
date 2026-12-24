# srv6ispcourse — Norwegian Mock ISP SRv6 Lab

A reproducible, large-scale Norwegian service-provider lab for an SRv6/ISP course:
**18 PoP sites (36 Cisco IOS XRd routers)**, **20 customer/edge sites (31 Cisco IOS CE routers)**,
a **site access switch** and a **Debian 12 jump PC** at OSL-CORE1, all wired as a resilient
partial mesh derived from real Norwegian site coordinates.

The lab is generated from `norwegian-isp-lab-sites.md` (the site & coordinate reference)
and deployed as containerlab lab `srv6ispcourse` through the local clab-api so it appears
in the containerlab web UI.

## Lab at a glance

| Item | Value |
| :--- | :--- |
| Backbone PoP sites | 18 (6 Core P sites, 12 Regional PE sites) |
| Backbone routers | 36 Cisco IOS XRd control-plane (`cisco_xrd`) |
| CE routers | 31 Cisco IOL 17.15.1 (`cisco_iol`, IOS-XE-family stand-in; see note below) |
| Management / access | 1 Debian 12 jump PC (`OSL-CORE1-PC`) + 1 Cisco IOL-L2 switch (`OSL-CORE1-SW`) |
| Backbone links | 38 inter-site links + 18 same-site router-pair links |
| CE access links | 53 (dual-homed campuses/hospitals, dual/single-homed utility offices, single-homed hydro plants) |
| Routing baseline | IS-IS L2 IPv6 underlay, SRv6 locators, iBGP route reflectors, BGP VPNv4 over SRv6, eBGP CEs |
| Management network | `clab-srv6ispcourse`, IPv4 `172.20.32.0/22`, IPv6 `3fff:172:20:32::/64` |
| Lab host | `cave@10.2.0.3` (containerlab API at `https://127.0.0.1:8090`) |
| Jump host login | `cave` / `Minions12345` (and SSH key) at `172.20.32.250` |

**CE platform note:** the host has `vrnetlab/cisco_iol:17.15.01` (IOS-XE 17.15.1) but no
licensed IOS-XE QEMU image (CSR1000v/Cat8000v). The CE templates are therefore built for
IOL; swapping them to a real IOS-XE image only requires changing the CE `kind`/`image` in
the generator once a suitable image is available. The IOL L3 CE image does not implement
TLS syslog (the IOL-L2 switch does); see `docs/graylog.md` and issue #2 for this gap.
A Graylog/TLS log stack runs beside the lab on `bob` (k3s); see `docs/graylog.md`.

## What is in this repository

```
norwegian-isp-lab-sites.md     Source reference: sites, coordinates, CE homing
data/
  sites.yaml                   Parsed sites/routers/homing (generated)
  topology.json                Full derived topology: routers, CEs, links, tenants (generated)
  cable-plan.csv               Every physical link with km, fiber km, one-way ms (generated)
  site-distance-matrix.csv     All-pairs great-circle km between PoP sites (generated)
tools/
  parse_sites.py               Markdown -> data/sites.yaml
  design_topology.py           Haversine mesh design, IO addresses, link plan, docs/topology.md
  build_lab.py                 Generates lab YAML, XRd/IOL/switch configs, jump-host files, scripts
  gen_docs.py                  Generates docs/addressing.md and docs/management.md
docs/
  network-design.md            Architecture, mesh rationale, resilience, protocols
  topology.md                  Generated cable plan, coordinates, CE homing, resilience proof
  addressing.md                Generated addressing plan incl. intentional conflict policy
  management.md                Generated management access / credentials / node table
  deployment.md                How to build, deploy via clab-api, clean up, troubleshoot
  course-outline.md            Suggested course modules / exercises from this baseline (draft; subject notes in docs/course/)
  course/                      Course subject notes: IOS-XR, IPv6, IS-IS single topology, SRv6, BGP L3VPN over SRv6, overlay independence/EVPN, lab command reference
  graylog.md                   Graylog/TLS log stack: architecture, PKI, access, bootstrap, verification
  monitoring.md                Prometheus + SNMP exporter: architecture, SNMPv3 security model, deployment, verification
  mdt-gateway.md               IOS-XE c8000v node and meridianciscomdt gNMI->OTLP gateway: security, deploy, verification, image gap
  verification.md              Evidence from the deployed lab
keys/                          Public keys only (RSA + ed25519); NEVER put private keys here
labs/srv6ispcourse/
  srv6ispcourse.clab.yml       Generated containerlab topology (71 nodes, 111 links)
  srv6ispcourse.clab.yml.annotations.json  Saved TopoViewer node positions (all 71 nodes)
  configs/xrd/*.cfg            36 XRd startup configs
  configs/ce/*.partial         31 IOL CE startup configs
  configs/switch/OSL-CORE1-SW.partial
  configs/xe/OSL-CORE1-XE1.cfg OSL-CORE1-XE1 c8000v IOS-XE startup config
  configs/xrd-mdt/OSL-CORE1-XR1.cfg OSL-CORE1-XR1 dedicated IOS-XR gNMI target startup config
  configs/common/calvados_bootstrap.cfg   XRd RLIMIT_DATA fix (XR_RLIMIT=4096)
  jump-pc/                     Debian 12 Dockerfile, entrypoint, authorized_keys, ssh_config
  xrd-wrapper/                 Thin XRd image wrapper adding XR_BOOT_DELAY stagger
  scripts/verify_management.sh SSH password + key verification from the jump PC
  scripts/verify_network.sh    IS-IS / BGP / CE ping verification helper
  scripts/verify_lldp.py       LLDP status/neighbour verification across all 71 nodes (XRd, IOL, XE1, jump PC)
  scripts/provision_syslog_ca.py  Import/confirm the Graylog lab CA on XRd routers, IOL-L2 switch and c8000v
  scripts/provision_snmpv3.py  Host-only SNMPv3 authPriv credential init and device provisioning (68 devices)
  scripts/provision_mdt_gnmi.py  Issue/import lab-CA server cert, enable secure gNMI if image supports gnxi
  scripts/provision_mdt_gnmi_xrd.py  Issue/sign/import XRd gNMI server cert, name gRPC server + cert-only user + MgmtEth ACL
  scripts/snmp_devices.json    Generated SNMP target inventory (names, management IPs, platform, algorithms)
  scripts/mdt_xrd_devices.json Generated IOS-XR gNMI/MDT inventory (36 XRd + OSL-CORE1-XR1)
scripts/
  deploy_lab.sh                Helper to build images and deploy via clab-api (run on lab host)
infra/k8s/                     Helm charts + shared secret/deploy tooling for the bob k3s stacks
  namespaces.yaml              Namespaces logging, monitoring, telemetry, gitlab
  tools/                       bootstrap_lab_ca.sh, provision_secrets.py, deploy_charts.py
  graylog/                     Chart for Graylog + OpenSearch + MongoDB (logging; HTTPS UI, TLS syslog 172.20.32.1:6514, TLS+auth OpenSearch/MongoDB)
  monitoring/                  Chart for Prometheus + snmp_exporter (monitoring; HTTPS UI, mTLS scrape path)
  otel/                        Chart for OpenTelemetry Collector (telemetry; mTLS OTLP 4317/4318)
  mdtgateway/                  Chart for meridianciscomdt gNMI->OTLP gateway (telemetry; mTLS gNMI + mTLS OTLP)
  gitlab/                      Chart for GitLab CE 19.5.3 (gitlab; HTTPS-only 8443 via loopback tunnel)
  README.md                    Chart, secret-requirements and migration documentation
```

## Reproduce the lab from source

```bash
python tools/parse_sites.py
python tools/design_topology.py
python tools/build_lab.py
python tools/gen_docs.py
```

Generated files are committed so the lab definition is inspectable and deployable without
regenerating. All generated text files are normalized to LF.

## Deploy (on the lab host `bob`)

See `docs/deployment.md` for details. In short:

1. Sync `labs/srv6ispcourse/` to `/home/cave/.clab/srv6ispcourse/`.
2. Put the private SSH keys (never in Git) in `/home/cave/.clab/srv6ispcourse-secrets/`
   (`id_rsa`, `id_ed25519`, mode 600).
3. Build the two local images:
   ```bash
   cd /home/cave/.clab/srv6ispcourse/xrd-wrapper && docker build -t srv6ispcourse/xrd-cp:27.1.1.20I .
   cd /home/cave/.clab/srv6ispcourse/jump-pc     && docker build -t srv6ispcourse/jump-pc:debian12 .
   ```
4. Deploy through the clab-api (so the lab is visible in the UI):
   ```bash
   curl -sk -X POST https://127.0.0.1:8090/login ... # get token
   curl -sk -X POST "https://127.0.0.1:8090/api/v1/labs/srv6ispcourse/deploy?path=srv6ispcourse%2Fsrv6ispcourse.clab.yml&includeLogs=true&timeout=5m" ...
   ```
5. Wait ~6 minutes for the staggered XRd boot (8 s between router ids) before verifying.

## Management access

- From outside the lab (via `bob`): `ssh -J cave@10.2.0.3 cave@172.20.32.250`
- From the jump PC: `ssh OSL-CORE1-P1` (alias, key auth) or `ssh cave@172.20.32.11`
- All P/PE devices: username `cave`, password `Minions12345`, plus RSA key auth.
- Verify all 36 P/PE devices with both methods:
  ```bash
  docker exec -i -u cave clab-srv6ispcourse-OSL-CORE1-PC bash -s \
    < /home/cave/.clab/srv6ispcourse/scripts/verify_management.sh
  ```
  Result: `RESULT pass=72 fail=0`.

## Design highlights

- **Resilient partial mesh**: each PoP starts with its 3 nearest neighbours (Haversine),
  then two shortest augmentation links (`TRD-CORE1–MQN-PE1` 366 km, `AES-PE1–NAM-PE1` 436 km)
  make the site graph biconnected — removing any single PoP site leaves the other 17 sites
  connected. Every site has two routers, balanced inter-site edges, a local pair link, and
  dual-homed CEs where specified.
- **Cable plan**: `data/cable-plan.csv` and `docs/topology.md` list great-circle distance,
  1.35x terrain fiber length, and one-way delay (200 km/ms) for every link.
- **Intentionally conflicting addressing**: all customer VRFs reuse the same `10.10.0.0/24`
  loopback / `10.10.x.0/24` LAN / `10.255.x.x/30` PE-CE blocks; isolation is proven by
  SRv6 L3VPN route targets and VRFs. See `docs/addressing.md`.
- **Route reflectors**: three core P1 routers (`OSL-CORE1-P1`, `BGO-CORE1-P1`, `TRD-CORE1-P1`)
  provide iBGP VPNv4 reflection; no single site failure removes all RRs.
- **Jump PC and switch**: `OSL-CORE1-PC` (Debian 12) is plugged into `OSL-CORE1-SW`
  (Cisco IOL-L2) at OSL-CORE1 and is the SSH jump host for the whole network.


