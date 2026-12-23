# 03 — IS-IS single topology: CLNS, NETs, LSPs, wide metrics and SRv6 locators

**Audience:** IOS engineer who knows OSPF, wants to understand IS-IS from the
packet/PDU and database up, and is about to run it on IOS-XR (with IOS-XE
neighbours in other labs).
**Lab anchor:** all 36 XRd routers are Level-2-only IS-IS process 1, IPv6
unicast only, wide metrics, loopback `fd00::N/128` passive, `fd00::N` link-local
on every P2P link, SRv6 locator `fd00:100:N::/48` advertised in IS-IS.
**Primary outcome:** read the lab's IS-IS database and explain every field;
explain NET/TLV/wide/single-topology; localise IS-IS faults on XR/XE; explain
how SRv6 locators become reachable.

---

## 1. Why IS-IS, and what "CLNS" means here

IS-IS (Intermediate System to Intermediate System, ISO/IEC 10589) is a
link-state IGP originally written for the **ISO connectionless network stack
(CLNS/CLNP)**, not for IP. It was later extended to carry IP and IPv6
reachability (integrated IS-IS). This history explains the vocabulary that
confuses IOS engineers:

- **IS** = Intermediate System (router); **ES** = End System (host).
- **CLNS** = Connectionless-mode Network Service; **CLNP** = the ISO
  connectionless network protocol (analogue of IP). IS-IS PDUs are carried
  directly in data-link frames using CLNS/ISO addressing, not inside IP
  packets.
- **NSAP** = Network Service Access Point address (ISO address, hex with
  dots). A router's **NET** (Network Entity Title) is an NSAP whose NSEL
  (selector byte) is `00`.
- **SNPA** = Subnetwork Point of Attachment (the data-link identity: MAC on a
  LAN, `*PtoP*` on a point-to-point link in XR's display).
- **PDUs**:
  - **IIH** — IS-IS Hello (P2P IIH or LAN Level-1/Level-2 IIH): discovers
    neighbours, carries area/system-id, hello/hold timers, padding, point-to-point
    adjacency state.
  - **LSP** — Link State PDU: one router's (or DIS pseudonode's) link-state
    advertisement, flooded to all routers in the level. Contains TLVs.
  - **CSNP** — Complete Sequence Number PDU: summary of the whole LSDB
    (LSPID, sequence, checksum, lifetime) used to sync databases.
  - **PSNP** — Partial Sequence Number PDU: used for acknowledgements/requests
    (and periodic on P2P for database sync).
- Everything about the topology is in **TLVs** inside LSPs. Once you can read
  an LSP, IS-IS stops being mysterious.

In this lab `show isis interface` explicitly shows the CLNS layer:

```
GigabitEthernet0/0/0/0      Enabled
  ...
  Media Type:               P2P
  Level-2
    Adjacency Count:        1
    Adjacency Flaps:        0
    Hello Interval:         10 s
    Hello Multiplier:       3
    Hello Padding:          Always
  CLNS I/O
    Protocol State:         Up
    MTU:                    1497
    SNPA:                   aac1.abdc.4c73
    Layer-2 Multicast:
      All ISs:              Listening
  IPv6 Unicast Topology:    Enabled
    Adjacency Formation:    Running
    Prefix Advertisement:   Running
    Metric (L1/L2):         10/10
  IPv6 Address Family:      Enabled
    Protocol State:         Up
    Forwarding Address:     fe80::1
    Global Prefix:          None (No global IPv6 addresses are configured)
```

Interpretation:

- Adjacencies are CLNS-level (Layer-2 multicast to "All ISs", `*PtoP*`
  media); IPv6 is a separate address family *carried on top of* that topology.
- `SNPA: aac1.abdc.4c73` is the peer's/interface MAC for the P2P link; the
  neighbour table shows `*PtoP*` because P2P circuits are identified by the
  circuit/peer, not a LAN pseudo-node.
- `MTU: 1497` under **CLNS I/O** is the maximum IS-IS PDU size on the circuit,
  not the IPv6 interface MTU. Do not misread it as the link MTU.
- `Forwarding Address: fe80::1` is the IPv6 link-local address used as next
  hop; `Global Prefix: None` confirms there is no global/ULA address on the
  backbone interface.
- `Metric (L1/L2): 10/10` is the default IS-IS interface metric (10) for both
  levels; since `is-type level-2-only` is configured globally, only Level-2 is
  used (the line `Circuit Type: level-2-only (Configured: level-1-2)` means the
  interface default was overridden by the process's level-2-only setting).

**XR platform note:** on XRd 27.1.1.20I, `show clns neighbors` is **invalid**
(`% Invalid input detected`). XR moves the useful state under `show isis`
(`show isis neighbors`, `show isis interface`, `show isis database`). Classic
IOS/IOS-XE still has `show clns neighbors` / `show clns interface`; when
teaching a mixed XR/XE lab, show both and explain the mapping.

---

## 2. NET anatomy in this lab

A NET is `AFI . area . system-id . NSEL`; in the lab every router has:

```
49.0001.0000.0000.000N.00          (written with dots every 2 bytes in config;
                                    XR displays parts as 49.0001, 6-byte system ID, 00)
```

Take `OSL-CORE1-P1` (router number `N = 1`):

| Part | Value | Meaning |
| --- | --- | --- |
| AFI | `49` | Local/private ISO authority format (the common choice for private routing domains) |
| Area address | `49.0001` | The IS-IS area (XR shows `Area Address: 49.0001` in every LSP and `Area: 49.0001` on interfaces) |
| System ID | `0000.0000.0001` | 6 bytes, unique within the domain; built from the router number `N` |
| NSEL | `00` | Selector `00` = this NSAP identifies a router (NET) |

Router 11 (`TRD-CORE1-P1`) has `49.0001.0000.0000.000b.00` (`b` = 11), and its
LSP is `TRD-CORE1-P1.00-00` (XR shows the dynamic hostname from TLV 137 and,
for the local LSP, the router hostname). Router 14 (`OSL-PE1-2`) has system ID
`0000.0000.000e`.

Why the NET matches the other identifiers: the generator uses the same router
index `N` for loopback `fd00::N/128`, locator `fd00:100:N::/48`, BGP router-id
`10.0.255.N`, and NET system ID. This makes cross-protocol troubleshooting
trivial: a route to `fd00:100:25::/48` or a SID under it belongs to router 25
(`AES-PE1-1`), whose loopback is `fd00::25` and whose LSP is
`AES-PE1-1.00-00`.

Design rules:

- System ID must be unique in the domain; area address must match on a link for
  an adjacency to form (all 36 routers are in area `49.0001`, Level-2-only).
- A system ID is usually derived from a loopback IPv4 address or router ID;
  here it is deliberately derived from `N` so students can map it by eye.
- Changing the NET changes the router's identity in the LSDB (new LSP, old LSP
  purged/aged) — do not change it casually in production.

---

## 3. Adjacencies and IIH behaviour

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show isis neighbors
IS-IS 1 neighbors:
System Id           Interface              SNPA           State Holdtime Type IETF-NSF
OSL-CORE1-P2        Gi0/0/0/3              *PtoP*         Up    24       L2   Capable
OSL-CORE2-P1        Gi0/0/0/1              *PtoP*         Up    22       L2   Capable
OSL-PE3-2           Gi0/0/0/2              *PtoP*         Up    25       L2   Capable
HAM-PE1-1           Gi0/0/0/0              *PtoP*         Up    23       L2   Capable

Total neighbor count: 4
```

- **Hello interval 10 s × multiplier 3 → 30 s hold time**; observed Holdtime
  counts down 22–29. Adjacency drops after 30 s without IIH.
- **`point-to-point` network type** is configured on every backbone interface
  (`router isis` → interface → `point-to-point`). This avoids DIS election,
  LAN IIH, pseudonode LSPs and periodic CSNP complexity. Every LSP in the lab
  is `.00-00` (no pseudonode), hence exactly **36 LSPs for 36 routers**.
- **Loopback0 is passive** (`passive` under `router isis` → `interface
  Loopback0`); it advertises the prefix `fd00::N/128` without forming
  adjacencies.
- **`show isis neighbors detail`** adds the area, the neighbour's IPv6
  link-local address (marked with `*` when it is the forwarding/next-hop
  address), supported topologies (`'IPv6 Unicast'`) and uptime:

```
OSL-CORE1-P2        Gi0/0/0/3              *PtoP*         Up    22       L2   Capable
  Area Address:    49.0001
  IPv6 Address:    fe80::2*
  Topologies:      'IPv6 Unicast'
  Uptime:          09:14:04
```

- Hello padding is `Always` (shown in `show isis interface`). On P2P links it
  has little cost; on real networks, mismatched MTU can break large padded
  IIHs — a classic IS-IS troubleshooting item. If you ever see an adjacency
  stuck INIT, check MTU consistently.

---

## 4. The Link-State Database (LSDB) and LSP format

### 4.1 Summary database

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show isis database
  IS-IS 1  (Level-2)  Link State Database
                                                             Holdtime
LSPID                                  SeqNumber   ChkSum  Remain/Rcvd  ATT/P/OL
-----                                  ---------   ------  ------ ----    -----
OSL-CORE1-P1.00-00                   * 0x00000031  0x5903     792/*       0/0/0
OSL-CORE1-P2.00-00                     0x00000032  0x3808     638/1200    0/0/0
OSL-CORE2-P1.00-00                     0x00000030  0x3211     526/1200    0/0/0
...
TOS-PE1-2.00-00                        0x00000030  0x609d     592/1200    0/0/0

 Total Level-2 LSP count: 36     Local Level-2 LSP count: 1
```

How to read the columns:

| Column | Meaning |
| --- | --- |
| `LSPID` | `<system-id>.<pseudonode-id>-<fragment>`; router LSPs from P2P-only topology are `<hostname>.00-00`. The `*` marks the local router's own LSP |
| `SeqNumber` | 32-bit sequence number, incremented whenever this LSP's contents change (observed `0x00000030`/`0x31`/`0x32`: convergence/startup changes) |
| `ChkSum` | Fletcher checksum over the LSP body; inconsistency indicates corruption |
| `Holdtime Remain/Rcvd` | Remaining lifetime / lifetime received (default 1200 s); local LSP shows `792/*` because there is no "received" value for your own LSP; every router re-originates before expiry, so the database doesn't age out while healthy |
| `ATT/P/OL` | Attached bit, Partition-repair bit, Overload bit — all 0 here (L2-only, no L1 leakage/partition repair, no overload) |
| `Total Level-2 LSP count: 36` | One LSP per router (all P2P, no pseudonodes, one fragment each) |

### 4.2 Detailed LSP (the heart of IS-IS troubleshooting)

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show isis database detail OSL-CORE1-P1.00-00
  IS-IS 1  (Level-2)  Link State Database
LSPID                                  SeqNumber   ChkSum  Holdtime... ATT/P/OL
OSL-CORE1-P1.00-00                   * 0x00000031  0x5903     791/*       0/0/0
  Area Address:   49.0001
  LSP MTU:        1492
  NLPID:          0x8e
  MT:             IPv6 Unicast                                 0/0/0
  IPv6 Address:   fd00::1
  Hostname:       OSL-CORE1-P1
  Router Cap:     0.0.0.0 D:0 S:0
  SRv6 Locator:   MT (IPv6 Unicast) fd00:100:1::/48 D:0 Metric: 1 Algorithm: 0
  Metric: 10         MT (IPv6 Unicast) IS-Extended OSL-CORE1-P2.00
  Metric: 10         MT (IPv6 Unicast) IS-Extended OSL-CORE2-P1.00
  Metric: 10         MT (IPv6 Unicast) IS-Extended OSL-PE3-2.00
  Metric: 10         MT (IPv6 Unicast) IS-Extended HAM-PE1-1.00
  Metric: 0          MT (IPv6 Unicast) IPv6 fd00::1/128
  Metric: 1          MT (IPv6 Unicast) IPv6 fd00:100:1::/48
```

Map each line to its TLV / meaning:

| Output line | TLV / concept | Meaning |
| --- | --- | --- |
| `Area Address: 49.0001` | TLV 1 (Area Addresses) | Router's area; must match for adjacency |
| `LSP MTU: 1492` | TLV 14 (LSP Buffer Size) | Max LSP size this router originates |
| `NLPID: 0x8e` | TLV 129 (Protocols Supported) | 0x8e = IPv6 (0xcc = IPv4); says this router supports IPv6 on this topology |
| `MT: IPv6 Unicast 0/0/0` | TLV 229 (Multi-Topology) | Supported topology: IPv6 Unicast (MTID 0? XR prints the AF name); XR labels AF-scoped TLVs with the topology |
| `IPv6 Address: fd00::1` | TLV 232 (IPv6 Interface Address) | Router's own IPv6 address on the topology (Loopback0) |
| `Hostname: OSL-CORE1-P1` | TLV 137 (Dynamic Hostname) | Human-readable name mapped to system ID; used in CLI displays |
| `Router Cap: 0.0.0.0 D:0 S:0` | TLV 242 (Router Capability) | Capability flags; carries sub-TLVs such as SRv6 Capabilities (sub-TLV 25) |
| `SRv6 Locator: MT (IPv6 Unicast) fd00:100:1::/48 D:0 Metric: 1 Algorithm: 0` | **TLV 27 (SRv6 Locator, RFC 9352)** | Advertises the local SRv6 locator as a covering prefix for SIDs; D=0 (not down-leaked), metric 1, algorithm 0 (IGP SPF) |
| `Metric: 10 ... IS-Extended OSL-CORE1-P2.00` (4 lines) | TLV 22 (Extended IS Reachability) | The four P2P neighbours (one per backbone interface) with wide metric 10 and neighbour system IDs |
| `Metric: 0 ... IPv6 fd00::1/128` | TLV 236 (IPv6 Reachability) | Local loopback prefix with metric 0 (directly attached) |
| `Metric: 1 ... IPv6 fd00:100:1::/48` | TLV 236 (IPv6 Reachability) | Locator prefix also advertised as an IPv6 prefix with metric 1 (RFC 9352 says locators for algorithms 0/1 SHOULD also be in a prefix TLV for legacy routers) |

Remote LSPs look the same modulo identity, e.g. `OSL-PE1-2.00-00`:

```
OSL-PE1-2.00-00   0x00000032  0x8f45  1004/1200  0/0/0
  Area Address:   49.0001
  NLPID:          0x8e
  MT:             IPv6 Unicast
  IPv6 Address:   fd00::14
  Hostname:       OSL-PE1-2
  Router Cap:     0.0.0.0 D:0 S:0
  SRv6 Locator:   MT (IPv6 Unicast) fd00:100:14::/48 D:0 Metric: 1 Algorithm: 0
  Metric: 10         MT (IPv6 Unicast) IS-Extended OSL-PE1-1.00
  Metric: 10         MT (IPv6 Unicast) IS-Extended OSL-PE2-1.00
  Metric: 10         MT (IPv6 Unicast) IS-Extended RJU-PE1-1.00
  Metric: 0          MT (IPv6 Unicast) IPv6 fd00::14/128
  Metric: 1          MT (IPv6 Unicast) IPv6 fd00:100:14::/48
```

**Important:** the SRv6 locator appears in the LSP only if the IS-IS IPv6
address-family is configured with `segment-routing srv6 locator <NAME>` and the
locator exists under global `segment-routing srv6 locators`. If the locator is
misconfigured, the LSP line disappears and remote routers lose reachability to
all SIDs under it — a classic "BGP route is present but CEF has no SID
encapsulation" symptom (see note 05).

Reading LSP detail is also the first check for missing adjacency/prefix: if
router A's LSP does not list router B in `IS-Extended`, the adjacency is not
Up. If a prefix TLV is missing, check the interface's `address-family ipv6
unicast` and passive/active settings.

---

## 5. SPF, metrics and ECMP

### 5.1 SPF view

`show isis ipv6 topology` prints the shortest-path tree for IPv6 Unicast
(trimmed):

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show isis ipv6 topology
IS-IS 1 paths to IPv6 Unicast (Level-2) routers
System Id          Metric    Next-Hop           Interface       SNPA
OSL-CORE1-P1       --
OSL-CORE1-P2       10        OSL-CORE1-P2       Gi0/0/0/3       *PtoP*
OSL-CORE2-P1       10        OSL-CORE2-P1       Gi0/0/0/1       *PtoP*
OSL-CORE2-P2       20        OSL-CORE2-P1       Gi0/0/0/1       *PtoP*
OSL-CORE2-P2       20        HAM-PE1-1          Gi0/0/0/0       *PtoP*
...
OSL-PE1-1          20        OSL-CORE1-P2       Gi0/0/0/3       *PtoP*
OSL-PE1-1          20        OSL-CORE2-P1       Gi0/0/0/1       *PtoP*
...
AES-PE1-1          50        OSL-PE3-2          Gi0/0/0/2       *PtoP*
AES-PE1-1          50        OSL-CORE2-P1       Gi0/0/0/1       *PtoP*
AES-PE1-1          50        HAM-PE1-1          Gi0/0/0/0       *PtoP*
...
```

`show isis ipv6 route` prints the IPv6 prefixes IS-IS computes (trimmed):

```
IS-IS 1 IPv6 Unicast routes
Codes: ... L2 - level 2 ...
Maximum parallel path count: 8

C  fd00::1/128
     is directly connected, Loopback0
L2 fd00::2/128 [10/115]
     via fe80::2, GigabitEthernet0/0/0/3, OSL-CORE1-P2, Weight: 0
L2 fd00::3/128 [10/115]
     via fe80::3, GigabitEthernet0/0/0/1, OSL-CORE2-P1, Weight: 0
L2 fd00::4/128 [20/115]
     via fe80::19, GigabitEthernet0/0/0/0, HAM-PE1-1, Weight: 0
     via fe80::3, GigabitEthernet0/0/0/1, OSL-CORE2-P1, Weight: 0
...
```

- XR prints `[metric / administrative distance]` in `show isis ipv6 route`;
  IS-IS distance is 115. `show route ipv6 unicast` shows the installed route
  with "distance 115, metric …".
- **Metric arithmetic in this lab**: every interface has default metric 10
  (no per-interface metric configured), loopback prefix advertised metric 0,
  locator prefix advertised metric 1. So a path to another router is
  `10 × hops`, and a path to its locator is `10 × hops + 1`.
  Example: `show route ipv6 unicast fd00:100:25::/48` (AES-PE1-1, 5 hops away):

```
Routing entry for fd00:100:25::/48
  Known via "isis 1", distance 115, metric 51, SRv6-locator, type level-2
  Installed ... for 09:05:17
  Routing Descriptor Blocks
    fe80::19, from fd00::25, via GigabitEthernet0/0/0/0
      Route metric is 51
    fe80::3, from fd00::25, via GigabitEthernet0/0/0/1
      Route metric is 51
    fe80::18, from fd00::25, via GigabitEthernet0/0/0/2
      Route metric is 51
  No advertising protos.
```

  `metric 51 = 5 hops × 10 + 1 locator metric`; three equal-cost next hops
  (via HAM-PE1-1, OSL-CORE2-P1, OSL-PE3-2) show ECMP (maximum parallel path
  count 8). `SRv6-locator` in the route type confirms the prefix came from the
  SRv6 Locator TLV (and is also covered by prefix TLV 236).
- **Metrics are not latency-aware in this lab.** The topology generator knows
  great-circle km and fiber km / one-way ms (`data/cable-plan.csv`), but no
  metric is applied to IS-IS interfaces, so path selection is hop count
  (all links cost 10). This is a deliberate gap for a later lesson: apply
  latency/terrain-based wide metrics or Flex-Algo and compare paths. Wide
  metrics support large values (TLV 22: 24-bit; TLV 135/236: 32-bit), which is
  one reason narrow style is insufficient for modern designs.

### 5.2 How the SRv6 locator joins the IGP

- Global: `segment-routing srv6` → `locators` → `locator LOC1` →
  `micro-segment behavior unode psp-usd` → `prefix fd00:100:1::/48`.
- IS-IS: `router isis 1` → `address-family ipv6 unicast` →
  `segment-routing srv6` → `locator LOC1`.
- Result: IS-IS advertises the locator in the SRv6 Locator TLV (TLV 27) and as
  an IPv6 prefix (TLV 236 metric 1). Verify with:

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show isis segment-routing srv6 locators
IS-IS 1 SRv6 Locators
Name                  ID       Algo  Prefix                    Status
------                ----     ----  ------                    ------
LOC1                  1        0     fd00:100:1::/48           Active
```

- The locator route is what allows every other router's CEF to resolve the
  remote uDT4 SID (`fd00:100:N:e00X::`) via `fd00:100:N::/48` in the default
  VRF. Without it, BGP VPNv4 routes can still exist but encapsulation fails
  (`show cef vrf ...` unresolved).
- IS-IS also owns the adjacency SIDs (`uA`); per-VRF service SIDs (`uDT4`) are
  owned by BGP (`bgp-65000`). See `show segment-routing srv6 sid` in note 04.

---

## 6. Wide metrics, single topology, and XR vs XE

### 6.1 Narrow vs wide metrics

| | Narrow (legacy) | Wide (this lab) |
| --- | --- | --- |
| TLVs | 2 (IS neighbours), 128 (IP reachability), 130 (NSAP reachability) | 22 (Extended IS reachability), 135 (Extended IP reachability), 236 (IPv6 reachability), 237 (MT IPv6) |
| Metric size | 6-bit default metric (max 63), plus 8-bit delay/expense/error | 24-bit link metric (TLV 22) / 32-bit prefix metric (TLV 135/236), far larger range; sub-TLVs (e.g. SRv6 End.X SID, admin groups, bandwidth) only fit wide |
| IPv6/SRv6 | Not suitable; cannot carry SRv6 Locator TLV (TLV 27) / End SID sub-TLVs | Required for SRv6 locators/SIDs and modern traffic engineering; used here |
| Config | `metric-style narrow` / `transition` (also possible on IOS-XE) | `metric-style wide` (explicit in every XRd config; mandatory for SRv6) |

The course line "**XR is wide, XE isn't always wide**" is about defaults and
consistency:

- Every XRd config in this lab explicitly sets `metric-style wide` under
  `router isis 1 address-family ipv6 unicast`; XR's modern feature set (IPv6,
  SRv6 locator TLV, SRv6 End/End.X SID sub-TLVs) is built on wide TLVs.
- On IOS-XE/classic IOS, IS-IS supports `metric-style narrow|wide|transition`
  and defaults have varied by release/platform. A router configured narrow (or
  left with a default that is not wide) will not carry the wide TLVs/SRv6
  locator correctly, and its IPv6 metrics may not interoperate as expected with
  an XR wide domain. **Always configure `metric-style wide` explicitly on XE
  and verify what TLVs are in the LSP.**
- You can see the effect in XR's LSP detail: `Metric: 10 ... IS-Extended` and
  `IPv6 fd00:100:1::/48` come from wide TLVs 22/236; the SRv6 Locator is TLV 27.

### 6.2 Single-topology IPv6-only vs multi-topology

- **This lab is single-topology IPv6-only.** The config has `router isis 1` →
  `is-type level-2-only` → `net ...` → `address-family ipv6 unicast` with
  `metric-style wide` and `segment-routing srv6 locator LOC1`. There is **no**
  IPv4 address family under IS-IS (`show isis route` fails with `% No IS-IS
  instances are configured to run IPv4 Unicast` — use `show isis ipv6 route` /
  `show isis ipv6 topology`). Every interface is enabled only for IPv6 unicast
  (`point-to-point` + `address-family ipv6 unicast`).
- XR prints `MT: IPv6 Unicast` and tags each TLV `MT (IPv6 Unicast)`: that is
  XR showing the address-family/topology context of the reachability TLVs.
  It does **not** mean two separate IPv4/IPv6 SPFs are running; there is only
  one topology, IPv6 Unicast, and one LSDB of 36 LSPs.
- **Single-topology** (classic IS-IS for dual-stack, RFC 5308): IPv4 and IPv6
  share the same topology/SPF; an adjacency/interface is either up for both or
  down for both, and metrics apply to both. It is simple and works when both
  protocols run over the same links (or when you are IPv6-only as here).
- **Multi-topology** (RFC 5120): TLVs carry explicit MT IDs so IPv4 and IPv6
  can have independent topologies/metrics/paths (e.g. IPv6-only links, separate
  SPFs per AF). It requires `multi-topology` configuration and explicit MT IDs
  in TLVs.
- Why choose single-topology here: the underlay is IPv6-only, SRv6 locators and
  loopbacks are IPv6; there is no IPv4 underlay to confuse; fewer moving parts
  and 36 LSPs. Students should still know the difference because real ISP cores
  often run IPv4+IPv6 and may choose MT-ISIS for independent traffic
  engineering.

---

## 7. Troubleshooting IS-IS (XR commands, then XE mapping)

### 7.1 XR command ladder

| Step | Command | What to look for |
| --- | --- | --- |
| 1. Link/interface | `show isis interface` | Interface Enabled; `Adjacency Formation: Enabled`; `Media Type: P2P`; `CLNS I/O Protocol State: Up`; IIH sent/received; `Adjacency Count: 1`; `Adjacency Flaps: 0` |
| 2. Neighbours | `show isis neighbors`, `show isis neighbors detail` | State Up, holdtime counting, Type L2, Area Address matches, IPv6 Address `fe80::N*`, Topologies `'IPv6 Unicast'` |
| 3. LSDB summary | `show isis database` | 36 LSPs, local LSP `*`, sequence numbers advancing after changes, checksums sane, holdtime remaining > 0 |
| 4. Own LSP | `show isis database detail <self>.00-00` | Area/NLPID/IPv6 address/hostname; all expected `IS-Extended` neighbours; loopback prefix `fd00::N/128`; locator prefix `fd00:100:N::/48`; `SRv6 Locator` TLV present |
| 5. Remote LSP | `show isis database detail <remote>.00-00` | Remote has your LSP/neighbours? Locator present? Prefix metrics as expected? |
| 6. SPF | `show isis ipv6 topology`, `show isis ipv6 route [prefix]` | Expected metric and next hops; ECMP count; prefix present with correct metric |
| 7. RIB | `show route ipv6 unicast [prefix]` | "Known via isis 1", distance 115, metric, installed next hops; locator route tagged `SRv6-locator` |
| 8. SRv6 link | `show isis segment-routing srv6 locators`, `show segment-routing srv6 sid` | Locator Active; `uA` SIDs owned by `isis-1` for each interface; `uN` in sidmgr |
| 9. Logs | `show logging` with the XR `include ISIS` filter (or plain `show logging`) | Adjacency down/up events, authentication/TLV errors (no authentication configured in lab) |

### 7.2 Common faults and what they look like

| Symptom | Likely cause | Check / fix |
| --- | --- | --- |
| No neighbour on an interface | Missing `point-to-point`? No `address-family ipv6 unicast` on interface? Interface down? Mismatched area/NET? Level mismatch (L1 vs L2-only)? | `show isis interface`, `show running-config router isis`, `show isis neighbors detail` |
| Neighbour up, prefixes missing | `Loopback0` not passive or missing AF (`address-family ipv6 unicast` under `interface Loopback0`); interface not in IS-IS | `show isis database detail <self>` — look for TLV 236 `IPv6 fd00::N/128` |
| Locator not advertised | Missing `segment-routing srv6 locator LOCN` under IS-IS IPv6 AF, or locator not configured globally (`show segment-routing srv6 locator` shows no Up) | Add config under `router isis 1 address-family ipv6 unicast segment-routing srv6 locator LOCN`; verify `show isis segment-routing srv6 locators` and LSP TLV 27 |
| Distant routes exist but SRv6 encapsulation unresolved | Remote locator route missing in RIB (`show route ipv6 unicast fd00:100:N::/48`) or CEF recursion broken | Check IS-IS route; check `show segment-routing srv6 sid` on remote; check `show cef vrf ...` |
| IS-IS route exists but not installed | Route preference/conflict, missing next hop resolution, or IPv4/IPv6 command mix-up (`show isis route` says no IPv4 IS-IS) | Use `show isis ipv6 route`, `show route ipv6 unicast`, check interaction with other protocols |
| Adjacency flaps | MTU/padding mismatch, loss, rate limit (lab SSH? no), process restarts, duplicate system ID/area | `show isis interface` (`Adjacency Flaps`, IIH counters), logs, `show isis database` |
| XR vs XE confusion | Using `show clns neighbors` on XR (invalid), or `show isis route` expecting IPv6, or forgetting `metric-style wide` on XE | Use the per-platform commands above; configure `metric-style wide` on XE |

### 7.3 Command/config differences XR vs IOS-XE (CE/IOL)

| Task | IOS-XR (XRd) | IOS-XE/classic (for comparison) |
| --- | --- | --- |
| Process config | `router isis 1` → `is-type level-2-only`, `net`, `address-family ipv6 unicast` → `metric-style wide`, `segment-routing srv6 locator LOC1`; per-interface under `router isis` with `point-to-point` + `address-family ipv6 unicast`; loopback `passive` | `router isis` → `net`, `is-type`, `metric-style wide`; `address-family ipv6 unicast`; interfaces joined with `ip router isis` / `ipv6 router isis`; `passive-interface Loopback0` |
| Show neighbours | `show isis neighbors`, `show isis interface` (`show clns neighbors` invalid on XRd 27.1) | `show clns neighbors`, `show clns interface`, `show isis neighbors` |
| Show database | `show isis database [detail <LSPID>]` | `show isis database [detail]` |
| IPv6 route/topology | `show isis ipv6 route`, `show isis ipv6 topology`; bare `show isis route` looks for IPv4 and errors on IPv6-only | `show ipv6 route isis`, `show isis topology` (platform dependent) |
| Locator | `show isis segment-routing srv6 locators`, `show isis database detail` | Platform-dependent; verify wide TLVs/SRv6 support first |

---

## 8. Hands-on exercises

1. **Read your own LSP.** Pick a router (`OSL-CORE1-P1`). Run
   `show isis database` and `show isis database detail OSL-CORE1-P1.00-00`.
   Label every line with its TLV/meaning using the table in §4.2. How many
   LSPs are in the Level-2 LSDB, and why is it exactly 36?
2. **From name to system ID.** From `OSL-PE1-2.00-00`, write its NET (hint:
   router 14 = `0x0e`), its loopback, its locator, its BGP RID and its LSP
   ID. Then find its SRv6 Locator line and metric.
3. **Trace a locator through SPF.** On OSL-CORE1-P1:
   - `show isis ipv6 topology` — find `AES-PE1-1` (router 25). What metric?
     Which next hops?
   - `show route ipv6 unicast fd00:100:25::/48` — explain metric 51 and the
     three routing descriptor blocks.
   - `show isis ipv6 route fd00:100:25::/48` — compare `[51/115]` and the
     three next hops with the RIB entry (`show route ipv6 unicast`).
4. **Adjacency details.** Run `show isis neighbors detail` on OSL-CORE1-P1
   and map each link-local `fe80::N` to the neighbour's hostname, loopback,
   locator and interface. Confirm with `show ipv6 neighbors`.
5. **Why does `show isis route` fail?** Run it, capture the exact message
   (`% No IS-IS instances are configured to run IPv4 Unicast`), then run
   `show isis ipv6 route` and explain the single-topology IPv6-only design.
6. **Locator failure thought experiment.** What commands would show the
   problem if `segment-routing srv6 locator LOC1` were removed from
   `router isis 1 address-family ipv6 unicast` on router 25? Which routes
   disappear on OSL-CORE1-P1 and what would `show cef vrf CUST-UIO 10.10.0.2/32`
   complain about? (Do not break the shared lab; reason from the LSP/route
   outputs and the locator TLV mechanics.)
7. **Wide vs narrow / XR vs XE.** On an XE/IOL node (if you add one to an IS-IS
   exercise), inspect the config for `metric-style`; explain what would be
   missing from the LSP if it were narrow and why SRv6 locator TLV cannot be
   carried.
8. **Metric design.** The cable plan (`data/cable-plan.csv`) has km/ms values
   for every backbone link. Propose wide-metric values or a separate topology
   that would make IS-IS prefer low-latency paths for the hydropower OT sites;
   list the commands you would verify afterwards.

---

## 9. Check yourself

1. Decompose `49.0001.0000.0000.0019.00`: which part is AFI, area, system ID,
   NSEL? Which router number is it?
2. What are IIH, LSP, CSNP and PSNP? Why does the lab have no pseudonode LSPs?
3. In `show isis database`, what do the `*`, `SeqNumber`, `ChkSum` and
   `Holdtime Remain/Rcvd` fields tell you? What are ATT, P and OL?
4. Name the TLV that carries the SRv6 locator and the TLV that carries the
   P2P neighbour list. Where in the XR CLI do you verify both?
5. What is the difference between the SRv6 locator TLVs and the IPv6
   reachability TLV for the locator prefix? Why are both advertised?
6. Why is the route to `fd00:100:25::/48` metric 51 and not 50?
7. Explain single-topology vs multi-topology IS-IS, and why this lab is
   IPv6-only single topology. Why does `show isis route` fail while
   `show isis ipv6 route` works?
8. Why is "XR is wide, XE isn't always wide" true, and what breaks if an
   IOS-XE router is left in narrow metric style?
9. A remote locator `fd00:100:14::/48` is missing from OSL-CORE1-P1's RIB.
   List the IS-IS commands you run, in order, and what you expect to see at
   each step to decide whether the problem is adjacency, LSP, TLV, SPF or
   installation.
10. What layer does IS-IS use to communicate (CLNS/NSAP vs IP/IPv6)? Why does
    `show isis interface` show `CLNS I/O` even for an IPv6-only IS-IS?
11. Name two commands that work on IOS-XE for IS-IS but fail on XRd
    27.1.1.20I, and the XR equivalents.
