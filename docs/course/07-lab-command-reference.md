# 07 — Lab command reference, platform quirks and evidence map

**Audience:** instructor and students operating the `srv6ispcourse` lab on
bob. Every command in the "verified" tables below was run on the live lab
(XRd 27.1.1.20I, IOL 17.15.1 CEs/IOL-L2 switch) while writing these notes.
Commands marked "general" are standard XR/IOS syntax included for orientation
but not necessarily part of the verification transcript.

---

## 1. Access and orientation

| What | How |
| --- | --- |
| From the workstation to the jump PC | `ssh -J cave@10.2.0.3 cave@172.20.32.250` |
| On bob, to the jump PC | `ssh cave@172.20.32.250` |
| From the jump PC to any lab node | `ssh OSL-CORE1-P1`, `ssh OSL-PE1-1`, `ssh CE-NTNU-1`, `ssh OSL-CORE1-SW` (aliases in `/etc/ssh/ssh_config.d/20-srv6lab.conf`; key auth using `/home/cave/.ssh/id_rsa`) |
| From bob directly to device mgmt | `sshpass -p Minions12345 ssh -tt -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null cave@172.20.32.<ip>` (XRds `.11–.22`, `.31–.54`, `.61`; CEs `.101–.131`; switch `.251`; jump PC `.250`; XE1 `.60`) |
| Credentials | `cave` / `Minions12345` (lab-only; documented in `docs/management.md`). Private keys live host-only under `/home/cave/.clab/srv6ispcourse-secrets/`. |
| Deployed lab on bob | `/home/cave/.clab/srv6ispcourse/` (configs, scripts, clab YAML, annotations), synced from `labs/srv6ispcourse/` in this repo |
| clab-api | `https://127.0.0.1:8090`, user `cave` / `Minions12345` (see `AGENTS.md`, `scripts/deploy_lab.sh`) |
| Lab host | `cave@10.2.0.3` ("bob") |

**XR first commands:** `terminal length 0` to disable paging in scripts;
`show version`, `show running-config`, `show configuration commit list`.

---

## 2. IOS-XR command reference (verified in this lab)

### 2.1 General / config

| Command | Purpose / notes |
| --- | --- |
| `configure terminal` → `commit` → `end` | Edit candidate config, commit (persistent; no `write memory`), exit |
| `abort` | Discard uncommitted changes and leave config mode |
| `show running-config` / `show configuration` | Committed config; supports sections e.g. `show running-config router isis`, `... interface GigabitEthernet0/0/0/0`, `... username cave`, `... grpc`, `... ipv4 access-list GNMI-MGMT-IN` |
| `show configuration failed` | Reasons a commit failed |
| `show configuration commit list` | Commit history (SNo, Label/ID, User, Line, Client, Time) — verified; e.g. ZTP startup commit + later provisioning commits |
| `rollback configuration last 1` | Revert the last commit (general; verify on release) |
| `terminal length 0` | Disable CLI paging |
| `show version` | IOS XR 27.1.1.20I, `cisco XRd Control Plane`, `XRd-CP-C-01`, uptime |
| `show ipv4 interface brief` | Interface, IPv4 address, status, protocol, VRF — proves no IPv4 in default VRF on backbone links and duplicate `/30` reuse across VRFs |
| `show ipv6 interface brief` | IPv6 addresses per interface (link-local + ULA/docs + mgmt) |
| `show ipv6 neighbors` | ND cache: peer link-local, link-layer, state `REACH`/`GLEAN`, interface |
| `ping ipv6 fd00::25 repeat 1` | IPv6 loopback ping (100%, observed 16 ms) |
| `ping ipv6 fe80::19%GigabitEthernet0/0/0/0 repeat 1` | **Fails on XRd-CP 27.1.1.20I** (`unknown getaddrinfo() error` / host not known); use IS-IS/NDP shows for link-local |
| `show processes` | XR process/daemon overview (general). Container process list on bob was verified via `docker exec ... ps` showing `netio`, `ipv4_arm`, `ipv6_arm`, `ipv4_acl_mgr`, `ipv6_acl_daemon`, `fib_mgr`, `xlncd`, `bgp_policy_reg_agent`, `isis_policy_reg_agent`, etc. |
| `show logging` with XR `include ISIS` filter (general) | Log messages; XR supports the `include` filter after a show command, not Unix pipes like `head`/`tail` |
| `show lldp neighbors` | LLDP neighbours on every data interface (device ID, local interface, hold-time, capability, port ID); enabled globally with `lldp` (`show running-config lldp`) |

### 2.2 IS-IS

| Command | What it shows (verified) |
| --- | --- |
| `show isis neighbors` | System Id, interface, SNPA (`*PtoP*`), State Up, Holdtime (counts down from 30), Type L2, IETF-NSF Capable, total count (4 on OSL-CORE1-P1) |
| `show isis neighbors detail` | Adds Area Address (`49.0001`), IPv6 Address (`fe80::N*`), Topologies (`'IPv6 Unicast'`), Uptime |
| `show isis interface` | Per-interface state: media P2P, level-2-only (Configured level-1-2), adjacency count/flaps, hello 10s ×3, hello padding, CLNS I/O state/MTU 1497/SNPA/All ISs, IPv6 unicast topology, metric 10/10, forwarding address, global prefix none; Loopback0 passive |
| `show isis database` | LSDB summary: LSPID, SeqNumber, ChkSum, Holdtime Remain/Rcvd, ATT/P/OL; `*` local LSP; 36 total L2 LSPs, 1 local |
| `show isis database detail OSL-CORE1-P1.00-00` | Full TLV decode: Area Address, LSP MTU, NLPID 0x8e, MT IPv6 Unicast, IPv6 Address, Hostname, Router Cap, **SRv6 Locator TLV** `fd00:100:1::/48 Metric: 1 Algorithm: 0`, Metric 10 IS-Extended neighbours, Metric 0 loopback `/128`, Metric 1 locator `/48` |
| `show isis database detail OSL-PE1-2.00-00` | Same for a remote LSP (locator `fd00:100:14::/48`, loopback `fd00::14`) |
| `show isis ipv6 topology` | SPF tree for IPv6 Unicast: system id, metric, next-hop, interface, SNPA (e.g. AES-PE1-1 metric 50 via 3 equal next hops) |
| `show isis ipv6 route` | Computed IPv6 prefixes from IS-IS: `C`/`L2`, `[metric/distance]` (e.g. `[10/115]`), ECMP next hops; max parallel paths 8 |
| `show isis ipv6 route fd00:100:25::/48` | Prefix-specific: `L2 fd00:100:25::/48 [51/115]` with three ECMP next hops (verified) |
| `show isis segment-routing srv6 locators` | `IS-IS 1 SRv6 Locators`: Name, ID, Algo, Prefix, Status (`LOC1 ... fd00:100:1::/48 Active`) |
| `show route ipv6 unicast fd00:100:25::/48` | Installed IPv6 route: `Known via "isis 1", distance 115, metric 51, SRv6-locator, type level-2`, Routing Descriptor Blocks with three equal next hops |
| `show isis route` | **Fails** (`% No IS-IS instances are configured to run IPv4 Unicast`) — this is an IPv6-only IS-IS instance; use `show isis ipv6 route` |
| `show clns neighbors` | **Invalid on XRd-CP 27.1.1.20I** (`% Invalid input detected`); XR uses `show isis neighbors`/`show isis interface` |

### 2.3 SRv6

| Command | What it shows (verified) |
| --- | --- |
| `show segment-routing srv6 locator` | Name, ID, Algo, Prefix, Status (`Up`), Flags (`U`) — e.g. `LOC1 fd00:100:1::/48 Up U` |
| `show segment-routing srv6 sid` | Per-locator SIDs: `uN (PSP/USD)` (owner `sidmgr`), `uA (PSP/USD)` per IS-IS interface (owner `isis-1`), `uDT4` per VRF (owner `bgp-65000`), state `InUse` |
| `show cef vrf CUST-UIO 10.10.0.2/32` | `SRv6 Headend`, `via fd00:100:2::/128, recursive`, `next hop VRF - 'default'`, `next hop fd00:100:2::/128 via fd00:100:2::/48`, `SRv6 H.Encaps.Red SID-list {fd00:100:2:e001::}`, hash interface/address |
| `show cef vrf CUST-UIO 10.10.0.2/32 detail` | Same with extra internal flags/LDI details (verified) |
| `show route vrf CUST-UIO ipv4 unicast` | VRF IPv4 RIB: local eBGP via CE `/30`, connected/local `/30`, remote VPNv4 routes via `fd00::N (nexthop in vrf default)` |
| `show route vrf CUST-NMBU ipv4 unicast` | Compare overlapping addresses in another VRF (isolation proof) |
| `show route ipv6 unicast fd00:100:N::/48` | Locator route with distance 115, metric (10×hops+1), ECMP next hops |

### 2.4 BGP / VPNv4 / RR

| Command | What it shows (verified) |
| --- | --- |
| `show bgp vpnv4 unicast summary` | VPNv4 neighbor summary; on RR OSL-CORE1-P1: 35 neighbors (33 clients + 2 RRs) all Established, prefix counts; on client OSL-PE1-2: 3 RRs Established |
| `show bgp vpnv4 unicast rd 10.0.255.2:103 10.10.0.2/32` | RD-qualified VPNv4 entry. On originating PE OSL-CORE1-P2: `SRv6-VPN SID: fd00:100:2:e001::/64`, `Format: f3216`, RT `65000:103`, AS path 65106, external path. On RR: 3 paths (client + two other RR reflections) with originator/cluster info |
| `show bgp vpnv4 unicast rd 10.0.255.2:103` | Prefix list for an RD (3 prefixes / 9 paths on RR for `CUST-UIO` on OSL-CORE1-P2) |
| `show bgp vpnv4 unicast 10.10.0.2/32` | **Empty** (`%% Network not in table`): VPNv4 needs RD or use VRF view |
| `show bgp vrf CUST-UIO summary` | VRF BGP summary: RD `10.0.255.1:103`, router-id, CE neighbor (e.g. `10.255.1.1` AS 65105, 2 prefixes) |
| `show bgp vrf CUST-UIO 10.10.0.2/32` | Imported path(s): best path via `fd00::2` (metric 10) over `fd00::14` (metric 30) for dual-homed CE-UIO-2; RT, SID locator, `imported` flag, source RD |
| `show bgp vrf CUST-UIO 10.10.0.2/32 detail` | Adds SRv6 L3 Service TLV detail: `SID Locator: fd00:100:2::/48, RIB metric: 11`, `Sid: fd00:100:2::(Transposed)`, `Behavior:63`, SID structure `[Loc-blk,Loc-node,Func,Arg]:[32,16,16,0]` |
| `show bgp vrf CUST-UIO neighbors` | Full neighbor detail for CE eBGP (AS, state, timers, capabilities, policy PASS in/out, prefix counts, local/foreign address) |
| `show bgp vrf CUST-UIO 10.10.0.1/32 detail` (on OSL-PE1-2) | Reflected path: `Originator: 10.0.255.13`, `Cluster list: 10.0.255.1`, best #2 via `fd00::13` metric 10 |
| `show bgp vrf CORP-IT summary` / `... OT-SCADA summary` (generic pattern) | Same VRF view for the other tenants; per-VRF RD `<PE RID>:201` / `:202` |

### 2.5 Mgmt/security/telemetry XR configs (post-boot)

| Config / command | Notes |
| --- | --- |
| `show running-config grpc` / `show running-config ipv4 access-list GNMI-MGMT-IN` | Named gRPC server `GNMI` on 57400, TLS mutual, cert-only, allow-all gNSI authz; MgmtEth ACL (57400 only from `.1`, syslog 6514 return, SSH/ICMP from `.1` and `.250`, SNMP UDP/161 from monitoring, deny all) |
| `show access-lists GNMI-MGMT-IN` | ACL counters (general XR) |
| `show crypto ca certificates GNMI_TRUST` | Router cert (CN=hostname, SAN hostname + mgmt IP) and CA in trustpoint `GNMI_TRUST` |
| `show snmp user`, `show snmp group`, `show running-config snmp-server` | SNMPv3 authPriv SHA-512/AES-256 (`snmpmon`, view `LAB-READ`, ACL `SNMP-ALLOW`) (see `docs/monitoring.md`) |
| `show running-config logging` | `logging tls-server GRAYLOG` (TLS 1.2–1.3, trustpoint `GRAYLOG_CA`, hostname `graylog...`, source MgmtEth) |
| `show configuration commit list` | Shows provisioning commits (syslog CA, SNMPv3, gNMI) |

### 2.6 IOS-XE / IOL (CEs, switch, XE1) commands verified

| Command | Notes |
| --- | --- |
| `show ip bgp summary` | On CE-UIO-1: router-id 10.10.0.1, local AS 65105, two PE neighbors (`10.255.1.2`, `10.255.1.6`) Established, 5 prefixes each |
| `show ip route bgp` | CE-UIO-1: `10.10.0.2/32 [20/0] via 10.255.1.2`, `10.255.2.0/30 via 10.255.1.2`, `10.255.2.4/30 via 10.255.1.2` (primary PE selected) |
| `ping 10.10.0.2 repeat 3` | CE-UIO-1 → CE-UIO-2: 100% (3/3), 2/2/4 ms |
| `show ip bgp <prefix>` (general) | Inspect AS path/next hop/local-pref for a prefix (useful for AS-loop exercise) |
| `show ip interface brief` / `show ip route` / `show running-config` (general) | Standard IOS-XE/IOL commands |
| `show version` | IOL 17.15.1 / c8000v 17.10.01a (see `docs/mdt-gateway.md` for XE details) |
| `show lldp` / `show lldp neighbors` | Global LLDP status (`Status: ACTIVE`, 30 s/120 s timers) and neighbours on CEs, switch and XE1; enabled with `lldp run` in config |
| `lldpcli show neighbors` / `lldpcli show neighbors ports eth1` | On the Debian jump PC (or `sudo docker exec clab-srv6ispcourse-OSL-CORE1-PC /usr/sbin/lldpcli ...` from bob): LLDP neighbours incl. switch on `eth1` and management peers on `eth0` |

**CE/IOL quirks:** IOL SSH sessions close if stdin hits EOF right after a
command — keep stdin open (`{ sleep 10; } | ssh ...`) in scripts. IOL L3 CE
image rejects TLS syslog commands (`logging tls-profile` /
`logging host ... transport tls`), so CEs do local logging only (documented gap
in `docs/graylog.md` / issue #2); the IOL-L2 switch `OSL-CORE1-SW` supports TLS
syslog. Containerlab prepends the CE management header and puts `Ethernet0/0`
in `clab-mgmt`; data ports are `Ethernet0/1`.. (CE) or `Ethernet0/1`.. (switch
in the flat lab VLAN).

---

## 3. Things that fail (and why) — quick list

| What you tried | Result / why | Do instead |
| --- | --- | --- |
| `show clns neighbors` on XRd | `% Invalid input detected` | `show isis neighbors` / `show isis interface` |
| `show isis route` on XRd | `% No IS-IS instances are configured to run IPv4 Unicast` | `show isis ipv6 route`, `show isis ipv6 topology` |
| Using Unix `head`/`tail`/`grep` after `show ...` on XR | `% Invalid input detected` | XR filter: `show ...` with the `include <regex>` filter; filter outside XR |
| `show bgp vpnv4 unicast 10.10.0.2/32` | `%% Network not in table` — VPNv4 is RD-qualified | `show bgp vpnv4 unicast rd <RD> <prefix>` or `show bgp vrf <VRF> <prefix>` |
| `ping ipv6 fe80::19%GigabitEthernet0/0/0/0` on XRd-CP | `ping6: unknown getaddrinfo() error` | `ping ipv6 fd00::N` for reachability; `show isis neighbors detail`/`show ipv6 neighbors` for link-local |
| `show route 10.10.0.1` on XR (default VRF) | Empty / not the VPN route | `show route vrf <VRF> ipv4 unicast` |
| `end` in XR config with uncommitted changes | Prompt `Uncommitted changes found, commit them before exiting(yes/no/cancel)? [cancel]` | `commit` then `end`; or answer `no` to discard; `abort` discards directly |
| `write memory` habit | Not needed on XR; `commit` persists | `commit`, `show configuration commit list` |
| `do show ...` inside XR config | Not XR syntax (IOS/IOS-XE style) | `run show ...` inside XR config |
| Restarting one XRd container | Tears down containerlab veth links / lab state | Do not; use clean clab-api destroy + deploy (no parallel lifecycle ops, no `reconfigure=true`) |
| Interrupting `key config-key password-encryption` on XRd | Previously crash-looped `type6_server`; earlier incident required clean redeploy | Avoid interrupting; recover via clean clab-api destroy/deploy + rerun provisioning |
| Rapid SSH logins to XRd | `Incoming SSH session rate limit exceeded` | Space logins ≥2 s; provisioning scripts use low `--workers` |

---

## 4. Verification scripts and evidence map

| Script / evidence | What it verifies |
| --- | --- |
| `labs/srv6ispcourse/scripts/verify_management.sh` | From the jump PC: password + key login to 36 XRd → `RESULT pass=72 fail=0` (`docs/evidence/management-ssh.out`) |
| `labs/srv6ispcourse/scripts/verify_network.sh` | From bob: 36 XRd mgmt pings; IS-IS neighbors on RRs; SRv6 locators; BGP VPNv4 summary; six CE-to-CE pings (CORP-IT Oslo↔Alta/Trondheim/Oslo pair, OT-SCADA Kvilldal↔Svartisen, campus NTNU/UiT pairs) — see `docs/evidence/network-baseline.out` |
| `docs/verification.md` | Running evidence log: deployment, management, baseline, Graylog TLS, monitoring, OTel, GitLab, Helm migration, Telemetry/MDT all-XRd |
| `docs/evidence/mdt-gateway-all-xrd-verification.out` | 37/37 XRd gNMI target TCP 57400 reachability, provisioning summary, gateway 37 clients/37 syncs/0 errors, stats, jump-PC gNMI blocked / SSH preserved |
| `docs/evidence/mdt-gateway-xr-verification.out` | Single-XRd TLS/auth/ACL detail (TLS 1.3/1.2 accepted, TLS 1.1/no-client-cert rejected, cert-only auth, ACL) |
| `docs/topology.md`, `docs/cable-plan.csv`, `data/cable-plan.csv` | Topology, distances, fiber km, one-way ms, site-removal resilience proof |
| `docs/addressing.md` | Full addressing/tenant/CE tables |
| `docs/network-design.md` | Design rationale, mesh algorithm, intentional conflicting addressing |
| `docs/graylog.md`, `docs/monitoring.md`, `docs/opentelemetry.md`, `docs/gitlab.md`, `docs/mdt-gateway.md` | Observability/security stack runbooks |
| `docs/course/*.md` | These subject notes (this directory) |

---

## 5. Observability and security stack in one page (for the operations module)

Everything below is live in k3s on bob beside the 71-node lab:

| Stack | Namespace / release | Purpose / endpoint | Runbook |
| --- | --- | --- | --- |
| Graylog + OpenSearch + MongoDB | `logging` / `graylog` | TLS syslog RFC 5425 endpoint `172.20.32.1:6514` for 37 XRd + switch + jump PC; HTTPS UI tunnel `127.0.0.1:9000`; internal TLS+auth | `docs/graylog.md` |
| Prometheus + snmp_exporter | `monitoring` / `monitoring` | SNMPv3 (authPriv SHA-512/AES-256 on XRd/IOL CE, switch platform gap authNoPriv SHA) polling 68 devices; HTTPS UI `127.0.0.1:9090`; mTLS scrape path | `docs/monitoring.md` |
| OpenTelemetry Collector | `telemetry` / `otel-collector` | OTLP gRPC 4317 / HTTP 4318 with mTLS (client cert required); debug exporter (no long-term backend yet) | `docs/opentelemetry.md` |
| `meridianciscomdt` gNMI gateway | `telemetry` / `mdt-gateway` (rev 2) | Dial-in gNMI mTLS from all **37 XRd** (per-router RSA 4096 + lab-CA cert, cert-only auth CN `gnmi-client`, explicit TLS 1.2/1.3 ECDHE AEAD, `GNMI-MGMT-IN` ACL); 5 OpenConfig state paths, 30s sample, batch 10000; 37/37 in sync, 0 errors/dropped; OTLP mTLS to collector | `docs/mdt-gateway.md` |
| GitLab CE | `gitlab` / `gitlab` | HTTPS-only 8443 via loopback tunnel, 19.5.3 CE | `docs/gitlab.md` |
| Lab CA / PKI | host `/srv/lab/graylog-pki` (root 700; keys host-only) | CA for Graylog/syslog, monitoring, OTel, gNMI server/client, GitLab certs | `AGENTS.md`, `infra/k8s/README.md` |

Security rules that apply to the course labs (per `AGENTS.md` §4.1): intent
before config, strongest encryption available (TLS 1.3/1.2 ECDHE+AEAD, SSH
keys, mTLS), no plaintext fallback, no vendor-default crypto, verify negotiated
parameters, keys never in Git. The lab's TLS syslog/SNMPv3/gNMI/OTLP/GitLab
setup demonstrates each rule with evidence. Known platform gaps are documented
rather than silently downgraded: IOL L3 CE lacks TLS syslog (local logging
only), IOL-L2 switch lacks SNMPv3 SHA-2/privacy (authNoPriv SHA only), c8000v
17.10.01a lacks gNMI (XE target blocked until a newer image).

---

## 6. Lab lifecycle and post-boot provisioning (instructor)

Generated files in Git are the source of truth. Rebuild/redeploy flow (also in
`AGENTS.md`, `docs/deployment.md`):

```bash
python tools/parse_sites.py
python tools/design_topology.py
python tools/build_lab.py
python tools/gen_docs.py
```

Then on bob, sync `labs/srv6ispcourse/` to `/home/cave/.clab/srv6ispcourse/`
(avoid syncing while a deploy is running), build wrapper/jump-PC images if
changed, and deploy/destroy **only through clab-api** (`scripts/deploy_lab.sh`
or the API calls in `AGENTS.md`). Rules learned the hard way:

- Deploy API returns in ~20 s; XRd boot stagger (`XR_BOOT_DELAY = 8 s × (id−1)`)
  means wait ~5–7 min for all 36 XRd. Check IS-IS/BGP convergence before
  provisioning.
- Never run lifecycle operations concurrently (parallel sync/destroy/deploy
  caused missing topology files/root-owned dirs). Never use `reconfigure=true`
  on a large lab; use clean `DELETE ?cleanup=true` + fresh deploy.
- Post-boot provisioning scripts (root on bob, idempotent, re-run after every
  redeploy):
  1. `scripts/provision_syslog_ca.py` (import/confirm Graylog CA on 39
     devices: 37 XRd + switch + XE1; `WORKERS=2` to avoid SSH rate limits).
  2. `scripts/provision_snmpv3.py` (`--init` once to generate host-only
     `/home/cave/.clab/srv6ispcourse-secrets/snmpv3.json`; applies 68 devices).
  3. `scripts/provision_mdt_gnmi_xrd.py --workers 6` (all 37 XRd: per-router
     RSA 4096 key, trustpoint `GNMI_TRUST`, lab-CA-signed cert, user
     `gnmi-client`, gRPC server `GNMI`, ACL; `SUMMARY total=37 ok=37 failed=0`).
  4. `scripts/provision_mdt_gnmi.py` (IOS-XE path; exits 3 on current c8000v
     17.10.01a because `gnxi` is absent — image gap).
- Avoid interrupting XRd type-6 key/master-key operations (can crash-loop
  `type6_server`); if anything goes wrong, recover with a clean clab-api
  destroy/deploy and rerun provisioning.
- Host disk: `/home/cave` is on the smaller system disk; watch disk space
  before builds (kubelet eviction incident in `AGENTS.md`). Clean XRd
  `xr-storage` dirs with `sudo rm -rf` after containers are removed.

---

## 7. Fast troubleshooting decision trees

### 7.1 A CE pair cannot ping across the VPN

1. **CE side:** `show ip bgp summary` — are both eBGP sessions Established?
   `show ip route bgp` — is the remote prefix present with a next hop?
2. **PE VRF:** `show bgp vrf <VRF> summary` (CE session), `show route vrf
   <VRF> ipv4 unicast` (is the route imported? does it show `fd00::N (nexthop
   in vrf default)`?).
3. **VPNv4 control plane:** `show bgp vpnv4 unicast summary` (client: 3 RRs;
   RR: 35 neighbors), `show bgp vpnv4 unicast rd <RD> <prefix>` on
   originating PE/RR — SRv6-VPN SID present? RT correct?
4. **Locator/underlay:** `show route ipv6 unicast fd00:100:N::/48` (or
   `show isis ipv6 route`), `show isis neighbors` — is remote locator
   reachable?
5. **SID/CEF:** egress `show segment-routing srv6 sid` (uDT4 for VRF InUse);
   ingress `show cef vrf <VRF> <prefix>` (SRv6 Headend, H.Encaps.Red SID-list
   matching egress SID, hashed interface).
6. **Egress VRF/return:** egress `show route vrf <VRF> <prefix>` (CE/connected
   route?); repeat from the other side; check CE AS loops (`show ip bgp
   <prefix>`) and MTU.

### 7.2 IS-IS adjacency/prefix problem

1. `show isis interface` — interface enabled, point-to-point, CLNS I/O up,
   IIH received/sent, adjacency count/flaps.
2. `show isis neighbors detail` — area match (`49.0001`), level L2, IPv6
   address, topologies.
3. `show isis database detail <self>` — own LSP has expected IS-Extended
   neighbours, loopback prefix, **SRv6 Locator** line, locator IPv6 prefix.
4. `show isis database detail <remote>` — remote sees you/your locator?
5. `show isis ipv6 route` / `show isis ipv6 topology` / `show route ipv6
   unicast` — SPF result and RIB install.
6. `show isis segment-routing srv6 locators` — locator Active (if missing,
   check `show segment-routing srv6 locator` and the IS-IS IPv6 AF locator
   config).

### 7.3 gNMI/telemetry target missing or errors

- On bob: `sudo docker ps` for lab containers; check device TCP 57400
  reachable from `.1` (bob) — the ACL permits only `172.20.32.1` (source seen
  by devices) to 57400; jump PC `.250` is intentionally blocked.
- From device: `show running-config grpc`, `show running-config ipv4
  access-list GNMI-MGMT-IN`, `show crypto ca certificates GNMI_TRUST`,
  `show configuration commit list`.
- On k3s: `sudo kubectl -n telemetry get pods -l app=mdt-gateway`, logs for
  `gNMI client created` / `subscription in sync` / errors; collector logs
  (`docs/mdt-gateway.md` has the full command set).
- Re-run `provision_mdt_gnmi_xrd.py --only <HOST>` after any redeploy or
  config rollback; it is idempotent.

### 7.4 Node/container missing after deploy

- Do not redeploy concurrently; check clab-api deploy response/logs;
  `docker ps -a` for `Created`/`Exited` containers; follow the clean recovery
  in `AGENTS.md` §4.3 (`docker rm -f`, `docker network rm clab-…`,
  `sudo rm -rf` root-owned `clab-…` dir), then redeploy via clab-api and rerun
  post-boot provisioning.

---

## 8. Lab hygiene for class

- Instructor keeps the 71-node lab deployed on bob; students work from the
  jump PC (`ssh -J cave@10.2.0.3 cave@172.20.32.250`) and use the aliases.
- Before any student-initiated config change: teach `commit confirmed` /
  `rollback configuration last 1`, and work on a lab copy or annotated
  exercise. For failure labs, either design them to be reversible (shut/no
  shut an interface on a non-critical node) or be prepared to redeploy via
  clab-api (~6–7 min) and rerun the three provisioning scripts.
- Never edit generated files by hand; change `tools/*.py` and regenerate.
- Preserve the known-good baseline: after the class/day, run
  `scripts/verify_network.sh` from bob (CE-to-CE pings and IS-IS/BGP checks)
  and `verify_management.sh` from the jump PC (`RESULT pass=72 fail=0`), or
  restore from Git/deploy pipeline.
