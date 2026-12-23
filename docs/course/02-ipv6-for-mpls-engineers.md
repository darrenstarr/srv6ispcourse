# 02 — IPv6 for MPLS/IPv4 engineers

**Audience:** IOS engineer who knows IPv4 addressing, ARP and OSPF, and wants
just enough IPv6 to operate and design this ISP fabric.
**Lab anchor:** the entire 36-router underlay in `srv6ispcourse` is IPv6.
Backbone links carry **only link-local IPv6**; routed addresses are ULA
`fd00::/8`; the management network uses `172.20.32.0/22` and `3fff:172:20:32::/64`.
**Primary outcome:** explain link-local vs ULA vs global, verify IPv6
adjacency/neighbours on XR, explain headers/ND/MTU, and reason about real
internet IPv6 allocation and filtering.

---

## 1. The mental-model shift

IPv4 brain: "Every interface has an IPv4 address; ARP maps it to a MAC; routers
have an address on each link; the internet runs on global unicast addresses."

IPv6 reality:

1. **An IPv6-enabled interface always has a link-local address** (`fe80::/10`,
   almost always a `/64` per link). It is not routable beyond the link; it is
   used for ND (neighbour discovery), router discovery, and frequently for
   routing-protocol adjacencies and next hops. There is **no ARP**; IPv6 uses
   Neighbor Discovery over ICMPv6 with solicited-node multicast.
2. **There is no broadcast.** IPv6 uses multicast (`ff00::/8`) — all-nodes
   `ff02::1`, all-routers `ff02::2`, solicited-node `ff02::1:ffXX:XXXX`.
3. **Routed internal addresses are optional.** An ISP can run a routed core on
   link-local (`fe80::/10`) at every hop plus ULA (`fc00::/7`, locally
   `fd00::/8`) for loopbacks/locators. That is exactly what this lab does.
4. **Global unicast (`2000::/3`) is for the internet edge and customer
   reachability.** Global routing has its own allocation hierarchy, filtering,
   RPKI and multihoming discipline.
5. **Fragmentation is end-to-end.** Routers do not fragment; they send ICMPv6
   Packet Too Big and rely on Path MTU Discovery. Minimum IPv6 link MTU is
   1280 bytes. Encapsulation (SRv6) adds 40 bytes of outer IPv6 header (plus
   SRH if used), so MTU planning is a design input, not an afterthought.

---

## 2. IPv6 address ranges that matter in an ISP course

| Prefix | Name | Notes |
| --- | --- | --- |
| `::/128`, `::1/128` | unspecified, loopback | Never configured on interfaces as routable; `::1` is host loopback |
| `2000::/3` | Global Unicast (GUA) | The only prefix range routed on the public internet today (plus any future IANA allocations) |
| `2001:db8::/32` | Documentation | RFC 3849; older docs prefix |
| `3fff::/20` | Documentation | RFC 9637 (2024), larger docs block; **this lab's management IPv6 `3fff:172:20:32::/64` lives here** |
| `fc00::/7` | Unique Local Address (ULA) | RFC 4193; bit 7 (`L`) = 0 (`fc00::/8`) reserved, `L` = 1 (`fd00::/8`) locally assigned with a 40-bit Global ID |
| `fd00::/8` | Locally assigned ULA | Not globally routable; filter at internet borders; used in this lab for loopbacks and SRv6 locators |
| `fe80::/10` | Link-local unicast | One per interface; `fe80::/64` is typical on a single link; never forwarded by routers |
| `ff00::/8` | Multicast | `ff02::/16` link-local scope; `ff02::1` all nodes, `ff02::2` all routers on a link, `ff02::1:ff00:0/104` solicited-node multicast |
| `64:ff9b::/96` | Well-known NAT64 prefix | Only if you run NAT64 translation (not in this lab) |
| `::ffff:0:0/96` | IPv4-mapped IPv6 | Representation/translation aid; not a routable address plan |

Key design consequence: ULA (`fc00::/7`) gives you internal routable space
without asking anyone, but **is not reachable from the internet**. If an SRv6
locator needs to be reachable across an internet exchange/another AS, use
globally allocated space (PA or PI) instead; inside one administrative domain,
ULA is fine. In this offline lab every underlay address is ULA/link-local.

---

## 3. The lab's IPv6 address plan (and where it lives)

| Object | Prefix / address | Scope | Source |
| --- | --- | --- | --- |
| Backbone P2P links | `fe80::N` on router `N`'s interfaces | link-local only | `labs/srv6ispcourse/configs/xrd/*.cfg` |
| Loopback0 | `fd00::N/128` | ULA, routed by IS-IS | same |
| SRv6 locator | `fd00:100:N::/48` | ULA, advertised by IS-IS and used as SID locator | same |
| BGP peer addresses | `fd00::N` (Loopback0) | iBGP multiprotocol over IPv6 loopbacks | BGP config |
| Customer overlay | IPv4 only in baseline (`10.10.0.0/8`, `10.255.0.0/16`, repeated per VRF) | VPNv4 inside SRv6 | `configs/xrd`, `configs/ce` |
| Management IPv4 | `172.20.32.0/22` | OOB management | containerlab network |
| Management IPv6 | `3fff:172:20:32::/64` (e.g. `3fff:172:20:32::13` is shown on OSL-CORE1-P1's MgmtEth) | OOB management, RFC 9637 documentation space | containerlab |
| Router-id (BGP) | `10.0.255.N` (IPv4 format, not a reachable address) | BGP control plane | generator |

Why this plan is a good teaching example:

- **Almost no global addresses exist anywhere in the fabric.** Only link-local
  on the P2P links plus ULA loopbacks/locators. The underlay routes completely.
- The locator encodes the router number: `fd00:100:25::/48` belongs to
  router 25 (`AES-PE1-1`); the loopback `fd00::25/128` and BGP RID `10.0.255.25`
  use the same `N`. Students can look at a SID and find the router.
- Loopbacks (`fd00::N/128`) are outside the locator aggregate
  (`fd00:100:N::/48`), so prefix/lookup ambiguity between loopback and locator
  never occurs. (If you put loopbacks inside the locator, they would collide
  with SID space reallocation rules.)
- The management network is intentionally in RFC 9637 documentation space
  (`3fff::/20`); it is non-routable by definition and separate from the mock
  ISP underlay. Students should learn to recognise `3fff::/20` as "do not
  advertise, filter as bogon" on the internet.

### 3.1 Looking at it live (OSL-CORE1-P1)

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show ipv6 interface brief
Loopback0              [Up/Up]
    fe80::b8a1:d9ff:fe82:5a9
    fd00::1
MgmtEth0/RP0/CPU0/0    [Up/Up]
    fe80::90cf:7ff:fe2d:b053
    3fff:172:20:32::13
GigabitEthernet0/0/0/0 [Up/Up]
    fe80::1
GigabitEthernet0/0/0/1 [Up/Up]
    fe80::1
GigabitEthernet0/0/0/2 [Up/Up]
    fe80::1
GigabitEthernet0/0/0/3 [Up/Up]
    fe80::1
```

Notes to call out in class:

- Loopback0 has an **automatically derived** link-local
  (`fe80::b8a1:d9ff:fe82:5a9`, EUI-64 style with `ff:fe` in the middle) and
  the configured `fd00::1/128`.
- Every backbone interface of router 1 is configured with the **same**
  link-local `fe80::1`. This is legal: link-local addresses are scoped to the
  interface, not the node. Neighbours still reach router 1 by its loopback
  `fd00::1` / locator `fd00:100:1::/48`.
- Management is dual-stack (`172.20.32.11` over IPv4; `3fff:172:20:32::13`
  over IPv6 on this router) and uses MgmtEth, separate from data.
- Backbone interfaces show no global/ULA data address because the underlay is
  link-local + ULA loopback/locator only.

Compare with the default-VRF IPv4 table on the same router:

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show ipv4 interface brief
Interface                      IP-Address      Status          Protocol Vrf-Name
Loopback0                      unassigned      Up              Up       default
MgmtEth0/RP0/CPU0/0            172.20.32.11    Up              Up       default
GigabitEthernet0/0/0/0         unassigned      Up              Up       default
GigabitEthernet0/0/0/1         unassigned      Up              Up       default
GigabitEthernet0/0/0/2         unassigned      Up              Up       default
GigabitEthernet0/0/0/3         unassigned      Up              Up       default
GigabitEthernet0/0/0/4         10.255.1.2      Up              Up       CORP-IT
GigabitEthernet0/0/0/5         10.255.1.2      Up              Up       CUST-UIO
```

The default VRF has **no IPv4 addresses on backbone data links**; the only
data IPv4 live in customer VRFs on CE-facing ports. This is the foundation for
the overlay-independence discussion in note 06.

---

## 4. Link-local, Neighbor Discovery and router discovery

### 4.1 What IPv6 does on a link

- **Neighbor Solicitation / Neighbor Advertisement** (ICMPv6 types 135/136)
  replace ARP. A host sends to the solicited-node multicast address derived
  from the target's last 24 bits (e.g. `ff02::1:ff00:0019` for `...::19`);
  the target replies with its link-layer address.
- **Router Solicitation / Router Advertisement** (types 133/134) let hosts
  discover default routers and on-link prefixes; SLAAC uses RA prefix/64 plus
  interface identifier; RA also carries flags for stateful DHCPv6.
- **Duplicate Address Detection (DAD)** runs on tentative addresses via NS; a
  duplicate is detected before the address becomes usable.
- **MLD** (multicast listener discovery) is the IPv6 analogue for multicast
  group membership; IS-IS uses its own link-layer multicast ("All ISs") and
  CLNS, not IP multicast, for its PDUs.

### 4.2 Reading link-local state on XR

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show ipv6 neighbors          (trimmed)
IPv6 Address                             Age  Link-layer Add State Interface
fe80::19                                 152  aac1.ab4a.1962 REACH Gi0/0/0/0
fe80::3                                  8    aac1.ab4a.d282 REACH Gi0/0/0/1
fe80::18                                 36   aac1.ab7c.dcc6 REACH Gi0/0/0/2
fe80::2                                  46   aac1.abf9.80da REACH Gi0/0/0/3
...
3fff:172:20:32::1                        39   ee1e.9235.0626 REACH Mg0/RP0/CPU0/0
... GLEAN entries for mgmt subnet ...
```

- The four entries matching the four backbone interfaces are the IS-IS
  neighbours' link-local addresses (`fe80::19` = HAM-PE1-1, `fe80::3` =
  OSL-CORE2-P1, `fe80::18` = OSL-PE3-2, `fe80::2` = OSL-CORE1-P2). State `REACH`
  means ND resolved the MAC; `GLEAN` on MgmtEth entries means a subnet route
  gleaned from received packets/ND for management.
- `show isis neighbors detail` is often easier than NDP for on-link peers:

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show isis neighbors detail
IS-IS 1 neighbors:
System Id           Interface              SNPA           State Holdtime Type IETF-NSF
OSL-CORE1-P2        Gi0/0/0/3              *PtoP*         Up    22       L2   Capable
  Area Address:    49.0001
  IPv6 Address:    fe80::2*
  Topologies:      'IPv6 Unicast'
  Uptime:          09:14:04
...
```

- Ping test: `ping ipv6 fd00::25 repeat 1` from OSL-CORE1-P1 succeeded
  (`Success rate is 100 percent (1/1)`, 16 ms — loopback of AES-PE1-1,
  router 25). Use loopback/locator addresses for reachability tests.

**XRd-CP quirk to teach:** on IOS-XE you can `ping ipv6 fe80::2` with an
interface/zone; on XRd-CP 27.1.1.20I in this lab `ping ipv6` does not offer an
interface selector (`ping ipv6 ?` shows only `WORD`), and
`ping ipv6 fe80::19%GigabitEthernet0/0/0/0` fails with
`ping6: unknown getaddrinfo() error` / host not known. Verify link-local state
with `show isis neighbors detail` and `show ipv6 neighbors`, and ping the
routable loopback/locator.

### 4.3 `ipv6 unicast-routing` (XR vs XE/IOL)

- IOS-XR has IPv6 routing available without a global `ipv6 unicast-routing`
  command; routing is enabled per address-family/interface (e.g.
  `router isis ... address-family ipv6 unicast`, interface `ipv6 address`).
- IOS-XE/classic IOS requires `ipv6 unicast-routing` for the device to route
  IPv6 traffic (and per-interface `ipv6 enable`/`ipv6 address`). This is one of
  the XR-vs-XE syntax/enablement differences to expect when you swap platforms;
  it is not needed on the 31 IOL CEs because they run IPv4-only customer VPNs
  and use IPv4 BGP uplinks.

---

## 5. IPv6 header, extension headers, MTU and PMTUD

### 5.1 Header essentials

- Fixed 40-byte IPv6 header: version, traffic class, flow label, payload
  length, **next header**, hop limit, source address (128), destination
  address (128). No header checksum (error detection is left to link layer and
  upper-layer checksums); no router fragmentation fields; fragmentation is an
  extension header.
- **Next Header** is a chain: e.g. IPv6 → TCP (6), UDP (17), ICMPv6 (58),
  IPv4 (4), IPv6 (41), Routing Header (43), Fragment (44), Hop-by-Hop (0),
  Destination Options (60). Order and parsing of a chain is part of forwarding
  and filtering; hardware may skip or drop extension headers.
- **SRv6 uses the Routing Header type 4** (SRH) when a segment list is carried
  in the packet; its header is next header 43. In this lab's per-VRF L3VPN
  service there is exactly one service SID, so XR uses reduced encapsulation
  (`H.Encaps.Red SID-list {one SID}`) with **no SRH**: the outer IPv6
  destination is the SID and the next header is the inner payload type (IPv4
  = 4). See note 04 and the `show cef vrf` output.

### 5.2 MTU and PMTUD

- Every link on an IPv6 path must support at least **1280 bytes**; the lab's
  container links are Ethernet-like with ~1500 MTU.
- Routers **do not fragment** forwarded packets. If a packet is larger than
  the outgoing MTU, the router drops it and sends **ICMPv6 Packet Too Big**
  (type 2) with the next-hop MTU. The source must fragment (if allowed) or
  adapt; this is Path MTU Discovery.
- Operational rule: **never filter all ICMPv6** — you break PMTUD and ND.
  Rate-limit/police ICMPv6 instead; permit Packet Too Big, NS/NA, RS/RA (on
  appropriate links). In this lab management ACLs allow ICMP from the lab
  host/jump PC; underlay is unfiltered.
- SRv6 MTU math:
  - IPv4-in-IPv6 L3VPN: outer IPv6 header = **40 bytes**; inner IPv4 packet
    unchanged. Effective MTU seen by CE payload = underlay MTU − 40.
  - If an SRH is present (multiple segments/SRv6 TE): SRH = 8 bytes fixed
    header + 16 bytes per segment (last segment may be omitted/optimized in
    reduced encapsulation) → account for that plus 40 bytes.
  - Production designs raise core MTU (e.g. 1600+) or clamp TCP MSS; IPv6 has
    no router fragmentation fallback if PTB is filtered. Lab pings are small
    and do not exercise this; treat it as a design discussion and optional
    `ping ... size ...` lab (keep sizes within lab MTU).

---

## 6. Global internet routing: what an ISP engineer must know

This is the "fc00::/7 when you need routing, global internet routing" part.
Students do not need to run BGP to the internet in this offline lab, but they
must be able to design and defend a global IPv6 plan.

### 6.1 Allocation hierarchy

- **IANA → RIRs** (for Norway: RIPE NCC) → **LIR/ISP** → **end users**.
- An ISP typically receives a **provider-aggregatable (PA)** prefix, commonly
  `/29`–`/32` from its RIR (RIR policy is "SLA to LIR" allocation; sizes vary).
  Larger ISPs may hold multiple allocations.
- **PA vs PI**: PA space belongs to the provider and must be renumbered if
  changing transit provider; PI space is assigned directly (via a sponsoring
  LIR) and can be multihomed to multiple providers, at the cost of deaggregated
  global routing table entries and provider-independent routing policy.
- Common hierarchy inside a `/32`:
  - PoP/region: e.g. `/36`–`/40`
  - Site/router loopback+infrastructure pools: `/44`–`/48`
  - **Each site/LAN: `/48`** (classic site allocation; large orgs may get
    `/48` or larger; residential /56 is common)
  - **Each subnet: `/64`** — required for SLAAC/ND on a link; do not subnet
    below `/64` for LANs
  - Point-to-point links: `/127` (RFC 6164 "using 127-bit IPv6 prefixes on
    inter-router links") *if numbered*, or **unnumbered link-local only** as
    this lab's underlay does. `/126` and `/112` are considered harmful
    (waste and operational quirks).
- This lab analogue: 36 routers get 36 locator `/48`s (`fd00:100:N::/48`)
  because each locator is a separate SRv6 domain prefix; loopbacks are
  `fd00::N/128` from a separate range. With a real `/32`, 36 `/48`s are a
  tiny fraction of 65,536 `/48`s; you would aggregate all locators at the
  border (or at least within each PoP) to keep the DFZ table small.

### 6.2 Routing, filtering and security at the internet edge

- **BGP for IPv6** uses MP-BGP AFI 2 (IPv6 unicast), SAFI 1. Next hops are
  IPv6; eBGP sessions can use link-local (with `ebgp-multihop`/interface
  config as needed) or global addresses; iBGP usually uses loopbacks.
- **Filtering (ingress/egress)**:
  - Only advertise your allocated PA/PI prefixes (and any customer PI with
    authorisation/IRR/ROA); never advertise more-specifics unless intended
    (traffic engineering/anycast).
  - **Never accept** from customers/peers: default route unless agreed, ULA
    `fc00::/7`, link-local `fe80::/10`, multicast `ff00::/8`, documentation
    `2001:db8::/32` and `3fff::/20`, loopback `::1/128`, IPv4-mapped
    `::ffff:0:0/96`, unallocated/bogon space, and RIR-unallocated space where
    appropriate. Inbound prefix filters should match exact expected max-prefix
    lengths (e.g. customer /48…/32) and max-prefix counts.
  - **RPKI** (Resource Public Key Infrastructure) with ROAs: validate origin
    AS against the RPKI ROA; drop invalid; log/allow unknown. **IRR** objects
    (RIPE database) remain useful for prefix/AS authorisation and automation.
  - **uRPF** (BCP 84): strict uRPF where symmetry is guaranteed (customer
    edge, single-homed), loose/feasible-path uRPF in asymmetric/multihomed
    core; filter bogon source addresses at edges.
  - **RA/ND hardening** at the access edge: RA guard, ND inspection, DHCPv6
    guard; never let customer RAs inject on provider links. Lab has no L2
    customer access, so treat as production checklist.
- **Multihoming**: PI prefix or PA from two providers; BGP best-path/AS-path
  prepending, MED, local-pref; careful with RPKI ROAs having maxLength; keep
  aggregation; no NAT66 in the provider core (prefix translation/NPTv6 breaks
  end-to-end and RPKI/PMTUD assumptions).
- **Address planning for operations**: stable `/48` per site/locator, `/64`
  per LAN, DNS AAAA/PTR, reverse DNS (`ip6.arpa`), NMS allow-lists (like the
  lab's static management ACLs), documenting prefix ownership and purpose.
- **AS numbers**: 4-byte ASNs are the norm in the public internet; the lab
  uses AS 65000 (provider) and private 65101–65131 for CEs (offline lab; these
  are in the 2-byte private range 64512–65534, not public internet ASNs).
  Private 4-byte range is 4200000000–4294967294; private ASes must be stripped
  before internet advertisement unless using local-AS/confederation designs.

### 6.3 A worked exercise: allocate the lab from a real `/32`

Assume the ISP receives `2001:db8:1000::/32` (documentation space, used here
only for arithmetic):

1. Reserve `2001:db8:1000:0100::/48` for loopbacks? Or use one `/48` per
   router? There are 36 routers; with locator `/48` per router you need 36
   `/48`s — use `2001:db8:1000:0000::/44` (16 `/48`s) … `...:0001::/44` … e.g.
   allocate `2001:db8:1000:<N>::/48` for locator `N` (N = 1..36), but that
   would consume one `/48` per router from a `/32`; aggregate all into
   `2001:db8:1000::/32` at the edge. This mirrors the lab's `fd00:100:N::/48`.
2. Allocate a separate `/48` for infrastructure loopbacks if you want one
   summary route for all loopbacks: e.g. `2001:db8:1000:1000::/48`, with
   `2001:db8:1000:1000::N/128` per router (careful: a `/128` for router 10
   means address `...:1000::10`, not `...:0000:0010`; either is valid).
3. P2P links: leave link-local-only (like the lab) or number from a `/48`
   with `/127`s (`2001:db8:1000:2000::/127`, `::2/127`, …).
4. Customer LANs: delegate a `/48` per customer/site from your PA space (or
   PI), and use one `/64` per LAN. In this lab customers are IPv4-only; note 06
   discusses VPNv6.
5. Internet edge: announce the `/32` (or your PA allocation) and any customer
   PI; do not announce ULA/link-local/docs; filter RPKI/IRR/bogons inbound and
   outbound.

The exercise should make students realise **more addresses does not mean no
planning**: /48-per-locator, /64-per-LAN and summarisation boundaries still
matter for FIB scale, SID allocation, filtering and troubleshooting.

---

## 7. Where IPv6 shows up in the lab's control and data planes

- **IS-IS**: runs over CLNS (`show isis interface` shows CLNS I/O) using
  link-local IPv6 as the interface address; IPv6 unicast AF carries the
  loopback `/128` and SRv6 locator `/48`. See note 03.
- **SRv6**: locators are IPv6 ULA; SIDs are 128-bit IPv6 destinations; outer
  IPv6 header is added to customer IPv4 packets. See note 04.
- **BGP**: iBGP VPNv4 sessions are over IPv6 loopbacks `fd00::N`
  (`neighbor fd00::N`, `update-source Loopback0`); the VPNv4 next hop is the
  originating PE's IPv6 loopback (`fd00::N`), resolved in the default VRF via
  IS-IS locator/loopback routes. See note 05.
- **CEs**: IPv4 eBGP over the PE–CE `/30` links; they know nothing about
  IPv6. The PE encapsulates their IPv4 traffic inside IPv6 SRv6.
- **Management**: dual-stack OOB; Cisco XR MgmtEth `3fff:172:20:32::N`
  address, IPv4 `172.20.32.N`; ACLs and gNMI are configured on IPv4 mgmt.
- **Troubleshooting flow**: when an IPv6-related issue appears, ask:
  (1) Is the interface up and link-local present? (`show ipv6 interface brief`)
  (2) Is ND resolved to the peer? (`show ipv6 neighbors` /
  `show isis neighbors detail`) (3) Is the prefix in IS-IS? (`show isis ipv6
  route` / `show isis database detail`) (4) Is it installed in RIB? (`show
  route ipv6 unicast <prefix>`) (5) Is the remote locator reachable for SRv6
  encapsulation? (`show cef vrf ...` recursion on locator).

---

## 8. Hands-on exercises

1. **Decode the plan.** On `OSL-CORE1-P1`: run `show ipv6 interface brief`,
   `show ipv6 neighbors`, `show isis neighbors detail`. Map each neighbour
   link-local `fe80::N` to the router name (`N` in `data/topology.json` /
   `docs/addressing.md`) and to the loopback `fd00::N`. Why is `fe80::1`
   repeated on four interfaces?
2. **Link-local-only underlay proof.** On `OSL-CORE1-P1`:
   `show ipv4 interface brief` (no IPv4 in default VRF on data ports) versus
   `show ipv6 interface brief` (link-local on every backbone port, ULA on
   loopback). Explain how IS-IS builds a 36-router topology from this.
3. **Ping loopback and locator space.** `ping ipv6 fd00::25 repeat 1` works.
   Try `ping ipv6 fe80::19%GigabitEthernet0/0/0/0 repeat 1` and record the
   failure; explain why link-local reachability is still proven by
   `show isis neighbors detail` and `show ipv6 neighbors`. (If you need a
   link-local ping, do it from an IOS-XE/IOL node with an interface/zone
   option, or from Linux inside a container.)
4. **Three scopes.** List three addresses on OSL-CORE1-P1: link-local
   (`fe80::1`), ULA (`fd00::1` and locator `fd00:100:1::/48`), management
   documentation IPv6 (`3fff:172:20:32::13`, RFC 9637). State where each may
   be forwarded and where it must be filtered.
5. **Design drill.** From a `/32`, produce an 18-site plan with one `/48`
   locator per backbone router (36) and one `/48` loopback pool; write the
   summary routes advertised at the edge and the inbound filter list
   (allow only your `/32` and customer PI; deny ULA/link-local/docs/multicast/
   default unless agreed). Compare with the ULA lab plan.
6. **MTU arithmetic.** For a CE packet of 1500 bytes inside SRv6 L3VPN with a
   single uDT4 SID (no SRH) on a 1500-byte underlay, what happens? What if a
   multi-segment SRH with 3 segments is added? Discuss PTB/ICMPv6 filtering.

---

## 9. Check yourself

1. Why can the lab run IS-IS on P2P links with only `fe80::N` addresses? What
   is the role of `fd00::N/128` then?
2. What is the difference between `fc00::/7` and `fd00::/8`? Why must ULA not
   appear on the public internet?
3. `3fff:172:20:32::/64` — which IANA prefix block is this from, and why is
   that appropriate for lab management?
4. Which IPv6 addresses are on Loopback0 of OSL-CORE1-P1 and why are there
   two? Where does the `fe80::b8a1:d9ff:fe82:5a9` come from?
5. What replaces ARP in IPv6, and which multicast address is used for a
   neighbour solicitation for `fd00::25`?
6. Why must routers not fragment forwarded IPv6 packets, and what breaks if
   you filter ICMPv6 Packet Too Big?
7. Give the allocation sizes for: customer site, LAN, numbered P2P link
   (RFC 6164), unnumbered P2P link. What is the minimum IPv6 link MTU?
8. Name four categories of prefixes you must filter from an internet BGP
   session, and two mechanisms for origin validation.
9. Why does the lab use IPv6 loopback `fd00::N` as BGP next hop/update source
   while customer routes are IPv4? (Preview of note 06.)

---

## 10. References (further reading)

- RFC 8200 — IPv6 specification; RFC 4291 — addressing architecture
- RFC 4193 — Unique Local IPv6 Unicast Addresses (`fc00::/7`)
- RFC 9637 — Expanding the IPv6 Documentation Space (`3fff::/20`);
  RFC 3849 — `2001:db8::/32`
- RFC 4861 — Neighbor Discovery for IP version 6; RFC 4862 — SLAAC; RFC 4443 —
  ICMPv6
- RFC 6164 — Using 127-Bit IPv6 Prefixes on Inter-Router Links
- RFC 6480 / RFC 6811 — RPKI and BGP Prefix Origin Validation
- RFC 8704 / BCP 84 — Enhanced Feasible-Path uRPF (network operator guidance)
- RFC 8986 — Segment Routing over IPv6 (SRv6) Network Programming (SID
  behaviors, SRH)
- RFC 9352 — IS-IS Extensions to Support SRv6
