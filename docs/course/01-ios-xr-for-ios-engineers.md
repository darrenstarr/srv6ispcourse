# 01 — IOS-XR for IOS engineers (and where IOS-XE differs)

**Audience:** experienced IOS classic engineer (IPv4/OSPF/MPLS) who has never
operated IOS-XR.
**Lab anchor:** every XRd in `srv6ispcourse` is IOS XR `27.1.1.20I`; the CEs are
IOS-XE-family IOL `17.15.1`; `OSL-CORE1-XE1` is a c8000v IOS-XE 17.10.01a.
**Primary outcome:** work confidently in the XR CLI, understand the commit
model and process architecture, and predict where XR syntax/behaviour differs
from IOS-XE/IOS.

---

## 1. What IOS-XR is (mental model)

IOS classic is one monolithic image with a single CLI, one config file, and
(configuration-wise) a "type it and it is running" model. IOS-XR is a modular,
process-based network operating system built for high availability:

- **Control plane / data plane separation.** In hardware XR, route processors
  (RP) run the control plane and line cards (LC) do forwarding; interface names
  reflect the chassis: `GigabitEthernet0/0/0/0` is
  `rack/slot/instance/port`, and management lives at
  `MgmtEth0/RP0/CPU0/0`. XRd keeps the same naming scheme even though it is one
  container.
- **Modular processes.** Routing protocols and infrastructure run as separate
  processes (BGP, IS-IS, FIB manager, interface manager, …) coordinated by
  sysdb/process manager. In the XRd container in this lab `ps` shows processes
  such as `netio`, `ipv4_arm`, `ipv6_arm`, `ipv4_acl_mgr`, `ipv6_acl_daemon`,
  `fib_mgr`, `xlncd`, `bgp_policy_reg_agent`, `isis_policy_reg_agent`, and
  `pm_startup`/`reaperd` supervising them. A crashed protocol process does not
  necessarily take the box down; `show processes` (exec) is the XR view of
  this.
- **Candidate/committed configuration database.** You edit candidate config,
  validate/commit it, and the committed config persists automatically. Multiple
  commit histories and rollback are built in.
- **Telemetry/automation from day one.** NETCONF/YANG, gRPC/gNMI, telemetry
  and structured CLI exist natively. This lab uses them: 37 XRd routers are
  live gNMI targets (mTLS, cert-only) feeding the OTel collector, in addition
  to TLS syslog and SNMPv3/Prometheus.

### 1.1 XRd in this lab

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show version
Cisco IOS XR Software, Version 27.1.1.20I LNT
...
cisco XRd Control Plane
cisco XRd-CP-C-01 processor with 768GB of memory
OSL-CORE1-P1 uptime is 9 hours, 10 minutes
XRd Control Plane Container
```

- Image `srv6ispcourse/xrd-cp:27.1.1.20I`, a thin wrapper around
  `sbezverk/xrd-control-plane:27.1.1.20I` that sleeps `XR_BOOT_DELAY` seconds
  before starting XRd. Delay is `8 s × (router-id − 1)` so 36 routers do not
  boot simultaneously; deploy API returns in ~20 s and all XRd converge in
  ~5–7 minutes.
- Every XRd bind-mounts `configs/common/calvados_bootstrap.cfg` with
  `XR_RLIMIT=4096` (image default is 300 MB per-process data limit; Go-based
  `emsd` exceeds it if spawned, e.g. gRPC). This is why gNMI can run on all 37
  XRd without crash-loops. Startup config deliberately has **no** `grpc/`
  block; gNMI is provisioned after boot by
  `scripts/provision_mdt_gnmi_xrd.py` (see `docs/mdt-gateway.md`).
- Each XRd consumes roughly 2.5 GiB RSS and continuous host CPU; lab scale is
  sized for ~36–37 XRd on bob. This is a real classroom/ops lesson: control
  plane software costs memory even when "just simulating".
- XRd is **control-plane** XRd. It runs the real IOS-XR control plane, config
  and CLI; it is not a hardware line-rate forwarding test platform. Lab
  forwarding works in software through the container.

---

## 2. The XR CLI: prompt, modes, help, filtering

### 2.1 Prompt

```
RP/0/RP0/CPU0:OSL-CORE1-P1#
```

- `RP/0/RP0/CPU0` = route processor / RP slot / CPU. On XRd it is fixed; on
  hardware it can change (e.g. `RP/0/RSP0/CPU0`).
- In configuration mode XR shows a submode suffix, e.g.
  `RP/0/RP0/CPU0:OSL-CORE1-P1(config)#`,
  `RP/0/RP0/CPU0:OSL-CORE1-P1(config-bgp)#`.
- IOS-XE and IOL prompts look like `OSL-CORE1-XE1#` / `CE-NTNU-1#`; do not
  assume the IOS-XR prompt on those platforms.
- Exec commands are available from the top prompt. Inside config mode you can
  run an exec command with `run <command>` (IOS-XR); `do <command>` is an
  IOS/IOS-XE habit and is **not** XR syntax. `terminal length 0` (or
  `terminal length 0` via `run` from config) disables paging in scripts.

### 2.2 Useful keyboard/CLI conventions

- `?` gives context help; in XR `show ... ?` lists subcommands.
- XR filtering uses its own parser, **not Unix pipes**:
  - `show running-config router isis | include locator`
  - `show ipv6 interface brief | include Gi0`
  - `show ... | file ...`, `| utility ...` exist for advanced use.
  - `| head`, `| tail`, `| grep`, `| wc` are **not** available (tested:
    `% Invalid input detected`). This surprises people who script IOS/IOS-XE
    CLI via Linux habits.
- XR CLI read-eval is line-oriented like IOS; `commit` is explicit (next
  section).

---

## 3. The commit model (the single biggest IOS habit to unlearn)

### 3.1 Basic editing lifecycle

You edit the **target (candidate) configuration**. Nothing is active on the
router until you `commit`. The reliable teaching habit is:

```
RP/0/RP0/CPU0:OSL-CORE1-P1# configure terminal
RP/0/RP0/CPU0:OSL-CORE1-P1(config)# interface GigabitEthernet0/0/0/0
RP/0/RP0/CPU0:OSL-CORE1-P1(config-if)# description to-HAM-PE1-1 test
RP/0/RP0/CPU0:OSL-CORE1-P1(config-if)# commit
RP/0/RP0/CPU0:OSL-CORE1-P1(config-if)# end
RP/0/RP0/CPU0:OSL-CORE1-P1# show running-config interface GigabitEthernet0/0/0/0
```

- **`abort`** discards all uncommitted target configuration and returns to
  EXEC mode without asking. Use it when a commit fails or you change your mind.
- **`end`** (or `exit` from global config, or Ctrl-Z) exits configuration mode.
  If you have uncommitted changes, XR prompts:

  ```
  Uncommitted changes found, commit them before exiting(yes/no/cancel)? [cancel]:
  ```

  `yes` commits and exits, `no` exits without committing, `cancel` stays in
  config mode. The default is `cancel`, so automation must either `commit`
  first or explicitly answer the prompt.
- **`commit`** validates and merges target config into the running
  configuration; committed config persists across reloads — there is
  **no `write memory` / `copy run start` step**.
- Inside config mode, `show configuration` shows the target configuration;
  from EXEC, `show configuration` / `show running-config` show the committed
  configuration. `show configuration failed` shows the errors from the last
  failed commit.
- **`commit comment "ticket text"`** annotates the commit (visible in
  `show configuration commit list`).
- **`commit confirmed <minutes>`** (e.g. `commit confirmed 5`) commits
  temporarily; you must run `commit` again before the timer expires or XR
  auto-rolls back. Use it on remote routers when a change could cut your own
  SSH path — check exact syntax with `commit confirmed ?` on the release.
- **`show configuration commit list`** lists commit history. Observed on
  OSL-CORE1-P1 after provisioning:

```
SNo. Label/ID              User      Line                Client      Time Stamp
~~~~ ~~~~~~~~              ~~~~      ~~~~                ~~~~~~      ~~~~~~~~~~
1    1000000011            cave      vty0:node0_RP0_CPU  CLI         Wed Dec 23 11:32:47 2026
2    1000000010            cave      vty0:node0_RP0_CPU  CLI         Wed Dec 23 11:32:45 2026
...
9    1000000003            ZTP       ZTP                 CLI         Wed Dec 23 10:41:01 2026
10   1000000002            ZTP       ZTP                 CLI         Wed Dec 23 10:40:53 2026
```

  (ZTP commits are the startup config from the lab generator; later CLI
  commits are post-boot provisioning such as syslog CA import, SNMPv3 users,
  gNMI server/ACL.)
- **`rollback configuration last 1`** rolls back the most recent commit (exec
  command). Verify with `show configuration commit list` again.
- **`show configuration failed`** shows why a commit failed (syntax/semantic
  errors); `commit replace` replaces the whole committed config — use with
  extreme care (not needed in this course).
- XR validates config at commit; a bad line often fails the whole commit with
  a message and leaves the running/committed config unchanged. The lab
  provisioning scripts use this exact pattern (`show configuration failed` then
  `abort`).

### 3.2 Why this matters in the lab

- The lab startup configs are applied by containerlab/ZTP at boot; everything
  added afterwards (syslog CA import, gNMI certs/users/gRPC server/ACLs,
  SNMPv3) is a normal CLI commit and is visible in the commit history.
- Automated scripts (see `scripts/provision_mdt_gnmi_xrd.py`,
  `scripts/provision_syslog_ca.py`, `scripts/provision_snmpv3.py`) use
  `configure terminal`, issue numbered config lines, check for
  `% Invalid input`/`Incomplete`/`Ambiguous`, then `commit` and check
  `Commit completed` vs `Failed to commit` + `show configuration failed`.
- Re-running provisioning is idempotent: it checks `show running-config ...`
  first and skips already-correct blocks.

---

## 4. Configuration syntax differences (XR vs IOS-XE/IOL CE)

This table summarises what you hit when you move between the 36 XRd routers
and the 31 IOL CEs / `OSL-CORE1-XE1` in the same lab.

| Area | IOS-XR (XRd 27.1.1.20I) | IOS-XE / IOL (CEs, XE1) |
| --- | --- | --- |
| Save config | `commit` (persistent; no `wr mem` needed) | `write memory` / auto-save by containerlab startup injection |
| Prompt | `RP/0/RP0/CPU0:HOST#` + config submodes | `HOST#`, `HOST(config)#` |
| Exit config / exec | `end`; discard with `abort`; exec from config with `run <cmd>` | `end`; exec from config with `do <cmd>` |
| Interface naming | `GigabitEthernet0/0/0/0`, `MgmtEth0/RP0/CPU0/0`, `Loopback0` | `GigabitEthernet1`, `GigabitEthernet2`, `Ethernet0/1`, `Loopback0`, `Loopback10` |
| IPv6 routing switch | IPv6 routing always available (no `ipv6 unicast-routing` needed) | `ipv6 unicast-routing` needed for router IPv6 forwarding |
| VRF definition | global `vrf NAME` (with `address-family ipv4 unicast` RT import/export) + interface `vrf NAME` | `vrf definition NAME` + `address-family ipv4` RT + interface `vrf forwarding NAME` |
| BGP VRF block | under `router bgp 65000` → `vrf NAME`; `rd`, nested `address-family ipv4 unicast`, `segment-routing srv6`, `redistribute connected`, `neighbor <CE>` | under `router bgp AS` → `address-family ipv4 vrf NAME`, then `neighbor ... remote-as` inside the VRF AF |
| BGP AF activation | per-neighbor `address-family vpnv4 unicast` (and `encapsulation-type srv6`) inside `neighbor ...` | neighbor AF activation (global) / VRF AF block; no SRv6 on IOL/17.10 XE |
| IS-IS config | under `router isis 1`: `is-type`, `net`, `address-family ipv6 unicast` → `metric-style wide`, `segment-routing srv6 locator LOCN`; per-interface blocks under `router isis` with `point-to-point` + `address-family ipv6 unicast` | under `router isis`: `net`, `is-type`, `metric-style wide`; IPv6 AF under `address-family ipv6 unicast`; interfaces joined via interface `ip router isis`/`ipv6 router isis` |
| Route policy | `route-policy PASS` / `pass` / `end-policy`; RPL sets (`prefix-set`, `community-set`, …) | route-maps (`route-map PASS permit 10`) and prefix-lists |
| ACL | `ipv4 access-list NAME` with numbered entries, `deny ipv4 any any`; interface `ipv4 access-group NAME ingress` | `ip access-list extended NAME`, `deny ip any any`; interface `ip access-group NAME in` |
| Static route | `router static` → `address-family ipv4 unicast` / `ipv6 unicast` | `ip route ...` / `ipv6 route ...` |
| SSH key auth | `ssh server v2`; `ssh server username cave keystring ssh-rsa ...` (RSA only in XR keystring) | `ip ssh version 2`; `ip ssh pubkey-chain` + `key-hash ssh-rsa <MD5>` |
| Logging / PKI | `crypto ca trustpoint`, `crypto ca authenticate`, `crypto ca enroll`, `crypto ca import`; `logging tls-server NAME` | `crypto pki trustpoint` (fingerprint/`enrollment terminal`), `crypto pki authenticate`, `logging tls-profile` + `logging host ... transport tls` — **IOL L3 CE rejects TLS syslog** (documented gap), IOL-L2 switch and c8000v support it |
| Show filtering | command-output filter using `include <regex>`; no Unix pipes (`head`/`tail`/`grep` fail) | supports `include`, `section`, `begin` filters; also no Unix pipes |
| Rollback | `rollback configuration last N`, `show configuration commit list` | IOS-XE has archive/configure replace depending on platform/image; IOL none comparable |
| IS-IS CLNS show | `show clns neighbors` **invalid** on XRd 27.1.1.20I; use `show isis neighbors` / `show isis interface` | `show clns neighbors`, `show clns interface` work on classic IOS-XE/IOL |
| `show isis route` | defaults to **IPv4** and errors on an IPv6-only instance: use `show isis ipv6 route` / `show isis ipv6 topology` | IOS-XE: `show isis database`, `show ipv6 route isis`, `show isis ...` |

### 4.1 Annotated XRd config excerpt (`OSL-CORE1-P1`, router 1, RR/PE)

```
hostname OSL-CORE1-P1
!
username cave
 group root-lr
 group cisco-support
 secret Minions12345                ! lab-only credential, see docs/management.md
!
router static
 address-family ipv4 unicast
  0.0.0.0/0 MgmtEth0/RP0/CPU0/0 {{ .MgmtIPv4Gateway }}
 address-family ipv6 unicast
  ::/0 MgmtEth0/RP0/CPU0/0 {{ .MgmtIPv6Gateway }}
!
route-policy PASS                      ! RPL policy (not route-map)
 pass
end-policy
!
segment-routing srv6
 locators
  locator LOC1
   micro-segment behavior unode psp-usd
   prefix fd00:100:1::/48
!
vrf CUST-UIO                           ! global VRF + RT policy
 address-family ipv4 unicast
  import route-target
   65000:103
  export route-target
   65000:103
!
interface Loopback0
 ipv6 address fd00::1/128
 no shutdown
!
interface GigabitEthernet0/0/0/0       ! 4-tuple interface name
 description to-HAM-PE1-1 (backbone to HAM-PE1, 103.2 km)
 ipv6 address fe80::1 link-local     ! link-local only on backbone links
 no shutdown
!
interface GigabitEthernet0/0/0/5       ! CE-facing: VRF bind + IPv4 /30
 description to-CE-UIO-1 (CUST-UIO primary)
 vrf CUST-UIO
 ipv4 address 10.255.1.2 255.255.255.252
 no shutdown
!
router isis 1
 is-type level-2-only
 net 49.0001.0000.0000.0001.00
 address-family ipv6 unicast
  metric-style wide
  segment-routing srv6
   locator LOC1
!
 interface Loopback0
  passive
  address-family ipv6 unicast
 interface GigabitEthernet0/0/0/0
  point-to-point
  address-family ipv6 unicast
!
router bgp 65000
 bgp router-id 10.0.255.1
 address-family vpnv4 unicast
 neighbor fd00::2                        ! client OSL-CORE1-P2 (this router is an RR)
  remote-as 65000
  update-source Loopback0
  address-family vpnv4 unicast
   encapsulation-type srv6
   route-reflector-client               ! OSL-CORE1-P1 is one of the 3 RRs
 vrf CUST-UIO
  rd 10.0.255.1:103
  address-family ipv4 unicast
   segment-routing srv6
    locator LOC1
    alloc mode per-vrf                 ! one uDT4 SID for the whole VRF
   redistribute connected
  neighbor 10.255.1.1                   ! CE-UIO-1 eBGP
   remote-as 65105
   address-family ipv4 unicast
    route-policy PASS in
    route-policy PASS out
!
```

The full generated configs are in `labs/srv6ispcourse/configs/xrd/*.cfg` (36
files) and `configs/ce/*.partial` (31 files). Note that the `{{ .MgmtIPv4Gateway }}`
placeholders in XRd configs are substituted by containerlab at deploy time.
On the IOL CEs, containerlab also prepends its management header (user admin,
mgmt interface, `Ethernet0/0` in `clab-mgmt`), which is why CE configs are
`.partial` files.

---

## 5. Interfaces, VRFs and the management plane in this lab

- **XR management interface** `MgmtEth0/RP0/CPU0/0` sits in the **default VRF**
  here (unlike IOS-XE's dedicated management VRF style). XRd static default
  routes point out `MgmtEth` using containerlab-substituted gateways. The
  management address is set by the wrapper/containerlab, not in the generated
  config body (the `interface MgmtEth0/RP0/CPU0/0` stanza is empty).
- **Address families are per-VRF:** on `OSL-CORE1-P1`:

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show ipv4 interface brief
Interface                      IP-Address      Status          Protocol Vrf-Name
Loopback0                      unassigned      Up              Up       default
MgmtEth0/RP0/CPU0/0            172.20.32.11    Up              Up       default
GigabitEthernet0/0/0/0         unassigned      Up              Up       default
... (backbone interfaces: no IPv4 in default VRF) ...
GigabitEthernet0/0/0/4         10.255.1.2      Up              Up       CORP-IT
GigabitEthernet0/0/0/5         10.255.1.2      Up              Up       CUST-UIO
```

  Notice the **same IPv4 /30 address `10.255.1.2`** appears in two different
  VRFs — intentional address reuse. Also notice there is **no IPv4 in the
  default VRF on backbone data interfaces**; this is an IPv6-only underlay.
- **IPv6 addresses:**

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show ipv6 interface brief
Loopback0              [Up/Up]
    fe80::b8a1:d9ff:fe82:5a9        <- automatically derived link-local
    fd00::1                         <- configured ULA loopback /128
MgmtEth0/RP0/CPU0/0    [Up/Up]
    fe80::90cf:7ff:fe2d:b053
    3fff:172:20:32::13              <- management network IPv6 (documentation range)
GigabitEthernet0/0/0/0 [Up/Up]
    fe80::1                         <- configured link-local only
GigabitEthernet0/0/0/1 [Up/Up]
    fe80::1
...
```

  Every backbone interface of router 1 has `fe80::1`; this is valid because a
  link-local address is scoped to the interface. Routers are still uniquely
  identified on the shared fabric by loopback `fd00::N` and locator
  `fd00:100:N::/48`. The same configured link-local appears on router 1's
  multiple interfaces; the adjacent router sees `fe80::1` on its link and lists
  it in `show isis neighbors detail` (e.g. `IPv6 Address: fe80::1*`).
- **The management network is out-of-band:** `172.20.32.0/22` and
  `3fff:172:20:32::/64` (RFC 9637 documentation space, so it is intentionally
  not globally routable). Jump PC `172.20.32.250` sits behind the lab host
  (`ssh -J cave@10.2.0.3 cave@172.20.32.250`), with aliases in
  `/etc/ssh/ssh_config.d/20-srv6lab.conf` (`ssh OSL-CORE1-P1`,
  `ssh CE-NTNU-1`, `ssh OSL-CORE1-SW`).
- **MgmtEth ACL (`GNMI-MGMT-IN`)** is applied on every XRd (post-boot by
  `provision_mdt_gnmi_xrd.py`): TCP 57400 (gNMI) only from `172.20.32.1`,
  TCP return from source port 6514, SSH/ICMP from `172.20.32.1` and jump PC
  `172.20.32.250`, SNMP UDP/161 from monitoring sources, then deny all. This
  is why the jump PC can SSH to the baseline XRds but cannot reach gNMI 57400.

---

## 6. Users, SSH, hashing and logging in XR

- **XR local users** are configured with groups instead of a privilege number:

```
username cave
 group root-lr
 group cisco-support
 secret Minions12345
```

  `root-lr` is effectively full read-write; `cisco-support` allows support
  commands. On XE/IOL the equivalent style is `username cave privilege 15
  secret ...`.
- **XR SSH public key auth** is configured as:

```
ssh server v2
ssh server username cave
 keystring ssh-rsa AAAAB3NzaC1...
```

  Note: the lab's RSA public key is installed on all XRd and IOL devices; the
  ed25519 key is installed on the jump PC only (XR keystring in this image
  takes RSA). The private keys never live in Git; they are on bob under
  `/home/cave/.clab/srv6ispcourse-secrets/` (mounted read-only into the jump
  PC).
- **Syslog over TLS (RFC 5425)** is configured explicitly in the generator:
  `domain ipv4 host graylog... 172.20.32.1`, trustpoint `GRAYLOG_CA`,
  `logging tls-server GRAYLOG` with `min-version tls1.2`,
  `max-version tls1.3`, `trustpoint`, `tls-hostname`, source MgmtEth;
  `logging trap informational`, `logging hostnameprefix <router>`. The CA must
  be authenticated into the trustpoint once after boot
  (`scripts/provision_syslog_ca.py` answers the interactive
  `Do you accept this certificate? [yes/no]` with `yes`). Without that, XRd
  logs `Failed to find the issuer CA certificate`.
- **gNMI**: named gRPC server `GNMI` on `<mgmt-ip>:57400`, GNMI service only,
  TLS 1.2/1.3 with explicit ECDHE AEAD TLS 1.2 cipher list, `tls mutual`
  (server + client certs from the lab CA), `metadata-authentication disable`,
  client cert CN `gnmi-client` mapped to a local XR user of the same name,
  `grpc gnsi service authz default-policy allow-all` (required on 26.4.1+ or
  all RPCs return PermissionDenied). See `docs/mdt-gateway.md`.
- **SNMPv3** (not SNMP v1/v2c): XRd uses `secure-v3` with HMAC-SHA-512 auth
  and AES-256 privacy, type-6 encrypted passwords/master key; ACL `SNMP-ALLOW`
  restricts sources. Provisioned host-only by `scripts/provision_snmpv3.py`.
- **Secrets rule**: lab credentials are documented because this is a
  disposable offline lab. In production, follow §4.1 of the project
  `AGENTS.md`: private keys, SNMP keys, CA keys stay host-only, never Git;
  least privilege, TLS/SSH only, no plaintext fallback.

---

## 7. Operational traps / XRd-specific behaviours

| Behaviour | What you see | What to do |
| --- | --- | --- |
| Boot stagger | Deploy API returns fast, XRd not reachable yet; all 36 take ~5–7 min | Wait; check pings/SSH after ~6 min; don't redeploy concurrently |
| `XR_RLIMIT` | Without `XR_RLIMIT=4096` in `calvados_bootstrap.cfg`, gRPC-spawned `emsd` exceeds default 300 MB `RLIMIT_DATA` and crash-loops | Keep the bind-mount; do not re-add `grpc` config to startup config (gNMI is provisioned post-boot) |
| SSH rate limit | Rapid repeated logins get `Incoming SSH session rate limit exceeded` / resets | Space logins ≥2 s; provisioning scripts use `--workers` low |
| IOL CE EOF | Interactive IOL SSH sessions close if stdin hits EOF right after a command (IOL quirk) | Keep stdin open in scripts (e.g. pipe a `sleep` into `ssh` instead of redirecting `/dev/null`) |
| XRd `show clns` | `show clns neighbors` invalid on 27.1.1.20I | Use `show isis neighbors` / `show isis interface` |
| XR attempts at Unix `head`/`tail` | `% Invalid input detected` | Use the XR `include` filter; filter outside XR if needed |
| Link-local ping | `ping ipv6 fe80::N%Interface` fails on XRd-CP 27.1.1.20I | Ping loopback/locator; verify link-local with IS-IS/NDP shows |
| Commit failed | `Failed to commit` + errors | `show configuration failed`, then `abort`; fix and re-commit |
| Container restart | Restarting one XRd container tears down containerlab veth links / lab state | Recover with clean clab-api destroy/deploy; avoid single-node restarts |
| Type-6 key operation | An interrupted `key config-key password-encryption` operation crash-looped `type6_server` on an XRd | Do not interrupt; recover with clean deploy + rerun provisioning |
| No `wr mem` | Nothing to save; `commit` is the persistence point | Teach `commit confirmed` + rollback instead of `wr` |

---

## 8. Hands-on exercise: XR confidence drill (instructor-supervised)

Run on a non-critical router (or any router, with the rollback ready):

1. Record the starting state:
   `show configuration commit list | include 1000`
   `show running-config interface GigabitEthernet0/0/0/0`
2. Enter config, change only the interface description, **do not commit yet**:
   `configure terminal` → `interface GigabitEthernet0/0/0/0` →
   `description XR-DRILL <yourname>` → `end`.
3. Confirm the committed config is unchanged; re-enter config and `commit`
   with a comment. Show the commit list grew.
4. Verify `show running-config interface GigabitEthernet0/0/0/0` now has the
   new description.
5. Roll back: `rollback configuration last 1`; verify description is restored
   and the commit list shows a new rollback commit.
6. Try `commit confirmed 3` with a change, wait >3 minutes without confirming,
   observe automatic rollback (validate syntax with `?` on your release first).
7. Explore process/CLI differences:
   - On an XRd: `show isis ipv6 route`, `show isis ipv6 topology`,
     `show segment-routing srv6 locator`, `show segment-routing srv6 sid`.
   - On a CE/IOL: `show ip bgp summary`, `show ip route bgp`.
   - On XR try `show clns neighbors` (fails) and compare with
     `show isis neighbors`.
   - Try `show isis route` (fails with no IPv4 IS-IS instance) and explain why.
8. Check you can explain what changed in candidate vs committed config at each
   step and why no `write memory` was involved.

---

## 9. Check yourself

1. What is the XR equivalent of `wr mem`, and what command shows the last
   config change?
2. Why is `show running-config` not the place to look for an uncommitted edit?
3. What does `RP/0/RP0/CPU0` mean, and why does `GigabitEthernet0/0/0/0` have
   four numbers?
4. Why does the lab bind `calvados_bootstrap.cfg` with `XR_RLIMIT=4096` into
   every XRd?
5. Which of these are valid on XRd 27.1.1.20I: `show clns neighbors`,
   `show isis neighbors`, `show isis route`, `show isis ipv6 route`,
   `show ... | head`? Explain each.
6. Where does the management VRF live on XRd in this lab, and how is it
   protected in the gNMI-hardened setup?
7. Name three concrete syntax differences between XR and IOS-XE/IOL for the
   same intent (VRF, ACL, IS-IS). Why is knowing both important in this lab?
