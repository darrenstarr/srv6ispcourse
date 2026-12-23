# 04 — SRv6 explained: like MPLS, but not; like GRE, but not; and where the imports/exports really are

**Audience:** IOS engineer comfortable with MPLS L3VPN and GRE tunnels, new to
Segment Routing over IPv6.
**Lab anchor:** all 37 XRd routers have locator `fd00:100:N::/48`; IS-IS
advertises locators; BGP VPNv4 allocates per-VRF `uDT4` SIDs from the locator;
CEF on the ingress PE shows `SRv6 Headend` and
`SRv6 H.Encaps.Red SID-list {fd00:100:2:e001::}`.
**Primary outcome:** explain SRv6 from SID to packet; decode locators/SIDs and
behaviors; explain how locators are exported by IS-IS and service SIDs by BGP;
explain why SRv6 is not MPLS and not GRE; list the real import/export points
and debug a failing SID path.

---

## 1. The one-sentence mental model

**SRv6 is source routing in the IPv6 data plane:** a 128-bit **SID**
(Segment Identifier) in the IPv6 destination address tells the receiving router
which **endpoint behavior** to execute on the packet. The **locator** part of
the SID is a normal IPv6 prefix advertised by the IGP, so packets reach the
router that owns the SID using ordinary IPv6 routing/ECMP. There are no MPLS
labels, no LDP, no RSVP-TE and no tunnel interfaces: the IPv6 destination
itself carries the instruction, and an optional **Segment Routing Header
(SRH, IPv6 routing header type 4)** carries a *list* of segments when more
than one instruction is needed.

In this lab the baseline uses SRv6 for **BGP L3VPN (VPNv4)**:

- The **underlay** is IS-IS IPv6 with one locator per router.
- Each PE allocates one **per-VRF uDT4 SID** per customer VRF from its locator.
- BGP VPNv4 advertises that SID with each customer route (instead of an MPLS
  VPN label).
- The ingress PE looks up the customer VRF route, encapsulates the IPv4 packet
  in an outer IPv6 header whose destination is the remote PE's uDT4 SID, and
  forwards it over ordinary IS-IS routes to the remote locator.
- The egress PE sees its own SID as destination, executes uDT4 (decapsulate,
  look up the IPv4 table of that VRF), and forwards the inner IPv4 packet to
  the CE.

Everything else in this note elaborates that model and what it means in
practice.

---

## 2. "Like MPLS, but not"

| | MPLS (L3VPN) | SRv6 (this lab) |
| --- | --- | --- |
| Data-plane instruction | 20-bit labels in a 32-bit shim header; stack of labels | 128-bit IPv6 SID in the destination address (or in SRH segment list) |
| Transport reachability | LDP/RSVP-TE/SR-MPLS label distribution across links; label swap per hop | Ordinary IPv6 routing (IS-IS) to the **locator**; packet is routed on the IPv6 DA |
| Core state | Label bindings/ILM per LSP; per-hop LFIB swap operations | **No per-flow/transport state in core**: core routers route locator prefixes; only the endpoint executes the local SID behavior |
| Service instruction | VPN label (one per VRF/prefix, bound by BGP VPNv4) | uDT4 service SID (per-VRF here), carried in BGP VPNv4 by the SRv6 L3 Service TLV |
| Segment routing | SR-MPLS: SID = MPLS label, SRH analogue = label stack; LDP not required | SRv6: SID = IPv6 address, segment list = SRH or just the DA for one SID |
| Multiprotocol payload | MPLS VPN can carry IPv4/IPv6/L2 (6PE/6VPE/EVPN) | SRv6 can carry IPv4/IPv6/L2 (VPNv4, VPNv6, EVPN) |
| Failure/debug mental model | "What labels are bound? Where is the LSP? Is the VPN label present?" | "Is the locator in IS-IS/RIB? Is the SID allocated and advertised? Does CEF show H.Encaps with the right SID? Does the egress own that SID?" |
| Control-plane protocols | IGP + LDP/RSVP-TE + BGP | IGP (IS-IS) + BGP; no LDP/RSVP for basic SRv6 |

**What is genuinely the same:** both are *segment routing* ideas — the ingress
encodes the path/service as a sequence of instructions; both support L3VPN
with BGP (RD/RT, VPNv4, route reflectors); both are protocol-agnostic
transports (the payload does not have to be IPv4); both have ECMP, MTU and
troubleshooting concerns.

**What is genuinely different:**

- MPLS needs a **label distribution/signaling** machinery (LDP, RSVP-TE, or
  SR-MPLS with IGP SID extensions + label stacks) and forwarding entries in the
  core for transport labels. SRv6's transport is **the IPv6 routing table**;
  a core router only needs a route to the locator prefix (plus ECMP rules).
- A label is a link-local/global 20-bit identifier needing a binding table; a
  SID is a full IPv6 address with structure and endpoint behavior.
- MPLS stack processing is a separate forwarding operation; SRv6 endpoint
  processing is part of IPv6 destination lookup at the owning router. Only
  when a segment list is present does the packet carry an SRH (and then every
  router in the list must be SRv6-capable).
- In SRv6, **SIDs are only routable via a covering locator** (RFC 9352):
  receiving routers install the locator route, not individual SIDs from other
  routers. This is why locator advertisement and summary design matter.

**Classroom caution:** XR's VPNv4 output still prints `Received Label 0xe0010`
for a path with `encapsulation-type srv6`. That is a legacy field in the BGP
path display, not an MPLS packet label. The authoritative service instruction
for SRv6 is the SID shown by `show bgp vpnv4 unicast rd ...` (`SRv6-VPN SID`),
`show bgp vrf ... detail` (SRv6 L3 Service TLV) and CEF
(`SRv6 H.Encaps.Red SID-list {…}`). Do not tell students "SRv6 uses MPLS
labels underneath" based on that line.

---

## 3. "Like GRE, but not"

| | GRE tunnel | SRv6 |
| --- | --- | --- |
| Configuration unit | A tunnel interface per tunnel (`interface Tunnel0`, `tunnel source`, `tunnel destination`) | A locator/SID; no tunnel interfaces |
| Encapsulation | Outer IPv4/IPv6 + GRE header + inner packet | Outer IPv6 header (40 bytes) with DA = SID; optional SRH if a segment list is used; inner packet unchanged |
| Path selection | Follows the underlay IGP route to the tunnel endpoint; no per-flow/segment pathway; source routing not native | IGP routes locator; SRH can encode a **segment list** (path/instructions); endpoint behaviors program services |
| State | Tunnel interface/keepalive/MTU state on endpoints; static 4-tuple; N tunnels = N logical interfaces | No tunnel interface state; SIDs are local forwarding entries; BGP/IGP distribute reachability; SID list is in the packet |
| Services | Tunnel carries any packet, but you build VRF/overlay on top separately | Endpoint behaviors directly implement decapsulation, VRF lookup (End.DT4/DT6), L2 lookup (End.DT2*), adjacency steering (End.X), etc. |
| MTU | Outer header + GRE overhead; you must clamp MSS/raise MTU; keepalive/TTL issues | Outer IPv6 header 40 bytes (+ SRH if used); also requires MTU/PMTUD discipline; no GRE keepalive to manage but SID path failures show as drops/unreachable (no built-in "tunnel down" alarm for a SID) |
| Security/filtering | Tunnel endpoints can be filtered by protocol 47 / outer addresses | SRH is routing header 43; filtering/ACL/SRH validation is a design topic; packets to local SIDs must be accepted only from expected underlay sources in a hostile network |

In short: SRv6 is **encapsulation + routing + network programming**, not a
tunnel interface. The "outer IPv6 header around the customer packet" intuition
is correct and useful (hence "like GRE"), but there is no Tunnel0 to shut
down, no GRE keepalive, and no static endpoint pair; the endpoint is a SID
inside a routable locator, and the path/instruction can be a segment list.

**Packet shape in this lab (single-SID L3VPN):**

```
+--------------------------------------------------------------+
| Outer IPv6 header (40 bytes)                                 |
|   src = ingress PE loopback/address (fd00::N)                |
|   dst = remote uDT4 SID (e.g. fd00:100:2:e001::)             |
|   next header = 4 (IPv4)  <- no SRH because single SID       |
+--------------------------------------------------------------+
| Inner IPv4 packet (customer src/dst, unchanged)              |
+--------------------------------------------------------------+
```

When a segment list with multiple segments is used, an SRH (next header 43,
routing type 4) is inserted between the outer IPv6 header and the payload; it
carries the segment list and Segments Left; the outer DA is the first segment
to process. The baseline lab does not use SRH; it uses single-SID reduced
encapsulation (`H.Encaps.Red`), which is a great place to start before
discussing SRv6 traffic engineering/Flex-Algo.

---

## 4. SID anatomy in this lab

### 4.1 Locator, function, argument

```
fd00:100:2:e001::  =  locator fd00:100:2::/48  +  function e001  +  argument 0
```

XR's BGP detail prints the SID structure as
`Length [Loc-blk,Loc-node,Func,Arg]:[32,16,16,0]` and, on the originating PE,
`SRv6-VPN SID: fd00:100:2:e001::/64` with `Format: f3216`:

| Field | Bits | Value in example | Meaning |
| --- | ---: | --- | --- |
| Locator block | 32 | `fd00:0100` | Part of the locator from the global block (`fd00:100::/32`-like block) |
| Locator node | 16 | `0002` | Router `N = 2` (`OSL-CORE1-P2`) |
| Function | 16 | `e001` | Local function/behavior (per-VRF uDT4 here) |
| Argument | 0 | — | No argument bits in this allocation |

- The **48-bit locator** (`32 + 16`) is `fd00:100:2::/48`. It is routed by
  IS-IS. All SIDs allocated from this locator share the locator prefix, so the
  core only needs a route to the /48 (plus more-specifics if you design them).
- The **function** identifies the behavior locally. XR allocates function
  values dynamically from the locator (`e000`, `e001`, `e002`, …), so **SIDs
  change per router and per configuration order**. Never assume the same SID
  across routers; always read it.
- The `/64` in `SRv6-VPN SID: .../64` covers locator (48) + 16-bit function;
  argument bits are zero here.

### 4.2 Observed SID table (OSL-CORE1-P1, router 1)

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show segment-routing srv6 locator
Name                  ID       Algo  Prefix                    Status   Flags
LOC1                  1        0     fd00:100:1::/48           Up       U

RP/0/RP0/CPU0:OSL-CORE1-P1# show segment-routing srv6 sid
*** Locator: 'LOC1' ***
SID                         Behavior          Identification                    Owner               State  RW
fd00:100:1::                uN (PSP/USD)      'default':1                       sidmgr              InUse  Y
fd00:100:1:e000::           uA (PSP/USD)      [Gi0/0/0/3, Link-Local]:0         isis-1              InUse  Y
fd00:100:1:e001::           uA (PSP/USD)      [Gi0/0/0/1, Link-Local]:0         isis-1              InUse  Y
fd00:100:1:e002::           uDT4              'CUST-UIO'                        bgp-65000           InUse  Y
fd00:100:1:e003::           uDT4              'CORP-IT'                         bgp-65000           InUse  Y
fd00:100:1:e004::           uA (PSP/USD)      [Gi0/0/0/2, Link-Local]:0         isis-1              InUse  Y
fd00:100:1:e005::           uA (PSP/USD)      [Gi0/0/0/0, Link-Local]:0         isis-1              InUse  Y
```

The table is a complete map of what router 1 does for SIDs in its locator:

| SID | Behavior | Owner | What it does |
| --- | --- | --- | --- |
| `fd00:100:1::` | `uN (PSP/USD)` | `sidmgr` | Node endpoint behavior (micro-segment uN, equivalent in role to End/uN with PSP/USD); local SID for the node |
| `fd00:100:1:e000::` … `e001::`, `e004::`, `e005::` | `uA (PSP/USD)` | `isis-1` | Adjacency SIDs (micro-segment adjacency), one per IS-IS interface/link-local neighbour (here Gi0/0/0/3, 0/1, 0/2, 0/0); IS-IS advertises them (End.X-style behavior) for adjacency steering |
| `fd00:100:1:e002::` (`CUST-UIO`) and `e003::` (`CORP-IT`) | `uDT4` | `bgp-65000` | Per-VRF Decapsulation + IPv4 table lookup (End.DT4-style): remove outer IPv6 header, look up destination IPv4 prefix in the named VRF |

Key facts to teach:

- **"u" names are XR's micro-segment behavior names** for standard SRv6
  behaviors (`uN` ~ End, `uA` ~ End.X adjacency, `uDT4` ~ End.DT4). The
  locator is configured with `micro-segment behavior unode psp-usd`, which
  enables PSP/USD (Penultimate Segment Pop / Ultimate Segment Decapsulation)
  so the last segment can remove the outer header instead of carrying it to
  the final destination host.
- **Owners tell you the control plane:** `sidmgr` allocates/owns node SID;
  `isis-1` allocates/owns adjacency SIDs derived from IS-IS interfaces; and
  `bgp-65000` allocates/owns per-VRF service SIDs from the locator configured
  in the BGP VRF (`segment-routing srv6 locator LOC1` + `alloc mode per-vrf`).
- **Per-VRF allocation:** each VRF gets one uDT4 SID on that router; all
  prefixes of that VRF share it (analogous to one VPN label per VRF in MPLS).
  Different routers get different SIDs: on OSL-CORE1-P2, `CUST-UIO` is
  `fd00:100:2:e001::` and `CORP-IT` is `fd00:100:2:e002::`; on OSL-PE1-2
  (router 14), `CUST-UIO` is `fd00:100:14:e002::` and `CUST-NMBU` is
  `fd00:100:14:e003::`.
- **State `InUse` / RW `Y`:** SID is programmed and read-write capable;
  `show segment-routing srv6 locator` shows `Up` and flags `U` (locator in
  use).

### 4.3 Locator visibility in IS-IS

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show isis segment-routing srv6 locators
IS-IS 1 SRv6 Locators
Name                  ID       Algo  Prefix                    Status
------                ----     ----  ------                    ------
LOC1                  1        0     fd00:100:1::/48           Active
```

and in the LSP: `SRv6 Locator: MT (IPv6 Unicast) fd00:100:1::/48 D:0 Metric: 1
Algorithm: 0` plus `Metric: 1 ... IPv6 fd00:100:1::/48` (see note 03). The
locator route on a remote router is an IS-IS IPv6 route with `SRv6-locator`
type; e.g. on OSL-CORE1-P1, `show route ipv6 unicast fd00:100:25::/48` shows
distance 115, metric 51, 3 ECMP next hops.

---

## 5. Control plane: locators, SIDs and "imports/exports"

There are **four distinct import/export mechanisms** students will meet. Do
not blur them — each has a different failure mode.

### 5.1 IGP locator export/import (reachability of SIDs)

- **Export:** the local locator is defined globally (`segment-routing srv6
  locators locator LOCN prefix fd00:100:N::/48`) and attached to IS-IS under
  `router isis 1 address-family ipv6 unicast segment-routing srv6 locator
  LOCN`. IS-IS originates TLV 27 (SRv6 Locator) and a covering IPv6 prefix
  (TLV 236, metric 1) in the router's LSP.
- **Import:** every other router's IS-IS SPF computes a route to the locator
  prefix and installs it in the IPv6 RIB (tagged `SRv6-locator`). That route is
  what lets CEF resolve any SID under that locator.
- **Where to look:** `show isis segment-routing srv6 locators`,
  `show isis database detail <router>.00-00` (SRv6 Locator TLV),
  `show isis ipv6 route`, `show route ipv6 unicast <locator>`.
- **Failure signature:** remote SIDs not reachable; `show route ipv6 unicast
  <locator>` missing; CEF shows SRv6 Headend but unresolved/drop or no
  adjacency; BGP routes can still be present! Locator advertisement missing is
  a very common "BGP looks fine but ping fails" cause.

### 5.2 BGP VRF service-SID allocation and export/import (L3VPN service)

- On the PE, the BGP VRF has:

```
router bgp 65000
 vrf CUST-UIO
  rd 10.0.255.1:103
  address-family ipv4 unicast
   segment-routing srv6
    locator LOC1
    alloc mode per-vrf
   redistribute connected
```

- **Allocation:** BGP asks sidmgr for a uDT4 SID from `LOC1` for this VRF
  (`e002::` in the example). The SID belongs to `bgp-65000`.
- **Export into VPNv4:** when a customer IPv4 prefix is in the VRF (connected
  or learned via eBGP from the CE) and is advertised to VPNv4, BGP attaches:
  RD (`10.0.255.1:103`), RT extended community (`RT:65000:103`), and the
  **SRv6 L3 Service TLV** carrying the locator and SID/behavior. On the
  originating PE (OSL-CORE1-P2, for `10.10.0.2/32` in `CUST-UIO`):

```
RP/0/RP0/CPU0:OSL-CORE1-P2# show bgp vpnv4 unicast rd 10.0.255.2:103 10.10.0.2/32
BGP routing table entry for 10.10.0.2/32, Route Distinguisher: 10.0.255.2:103
...
    SRv6-VPN SID: fd00:100:2:e001::/64
    Format: f3216
...
  65106
    10.255.2.1 from 10.255.2.1 (10.10.0.2)
      Origin IGP, metric 0, localpref 100, valid, external, best, group-best, import-candidate
      Extended community: RT:65000:103
```

  and on the remote PE (OSL-CORE1-P1) `show bgp vrf CUST-UIO 10.10.0.2/32
  detail` shows the reflected path with:

```
    fd00::2 (metric 10) from fd00::2 (10.0.255.2)
      Received Label 0xe0010            <- legacy display field, not MPLS in SRv6
      ...
      Extended community: RT:65000:103
      PSID-Type:L3, SubTLV Count:1, R:0x00,
       SID Locator: fd00:100:2::/48, RIB metric: 11 (loc_nh=...)
       SubTLV:
        T:1(Sid information), Sid:fd00:100:2::(Transposed), F:0x00, R2:0x00, Behavior:63, ...
         SubSubTLV:
          T:1(Sid structure):
           Length [Loc-blk,Loc-node,Func,Arg]:[32,16,16,0], Tpose-len:16, Tpose-offset:48
```

  Notes: "Transposed" is how the SRv6 L3 Service TLV encodes the SID
  (locator in the SID field with function/argument structure sub-TLVs; RFC
  9252). The **actual** forwarding SID is confirmed in the originating PE's
  `SRv6-VPN SID` and in CEF (`SRv6 H.Encaps.Red SID-list {fd00:100:2:e001::}`).
  Teach students to use those two, not to decode transposed fields by hand.
- **Import at the remote PE:** BGP VPNv4 path arrives from RRs with RT
  `65000:103`. The remote PE's `vrf CUST-UIO` imports it because its import RT
  matches; BGP creates the VRF route `10.10.0.2/32` with next-hop `fd00::2`
  (`nexthop in vrf default`) and the SRv6 SID association; CEF then programs
  SRv6 headend encapsulation. `show bgp vrf CUST-UIO 10.10.0.2/32` shows
  `imported`, two paths for dual-homing (OSL-CORE1-P2 metric 10; OSL-PE1-2
  metric 30).
- **Failure signatures:** SID not allocated (`show segment-routing srv6 sid`
  missing uDT4 for VRF, often `locator` missing in BGP VRF or locator Down);
  path in VPNv4 without SID; remote VRF missing RT import; CEF shows no
  `SRv6 Headend` or unresolved recursion; BGP path exists but no route in VRF
  -> RT import/export mismatch (see 5.3).

### 5.3 VRF route-target import/export (which routes belong to which customer)

- Global `vrf CUST-UIO` → `address-family ipv4 unicast` →
  `import route-target 65000:103` / `export route-target 65000:103`.
- **Export:** routes present in the VRF (including eBGP CE routes and
  `redistribute connected` subnets) acquire the export RT when exported into
  VPNv4 by BGP. (RD is `10.0.255.1:103`, unique per PE.)
- **Import:** a VPNv4 route with matching RT (`65000:103`) is installed into
  the local VRF. RT is an extended community; it is policy, not a transport
  address. Because every campus tenant reuses `10.10.0.0/24`, the RT/RD/VRF
  and per-VRF SID are the *only* thing keeping the customers apart.
- Wrong/missing RT → route visible in VPNv4 but not in VRF (`show bgp vrf`
  empty, `show route vrf` missing prefix); wrong RT (e.g. importing another
  tenant's RT) → leak/duplicate/conflict; RD not used for import selection.
- Optional knobs not used in baseline: `import route-target` with stitching
  (route-target re-write for extranets), `route-policy` import maps.

### 5.4 Neighbour policy and redistribution (what enters/leaves BGP/VRF)

- On each PE-CE eBGP neighbor:

```
neighbor 10.255.1.1
 remote-as 65105
 address-family ipv4 unicast
  route-policy PASS in
  route-policy PASS out
```

  `route-policy PASS` is `pass` on every route (permissive lab policy); in
  production these are import/export filters (prefixes, AS paths,
  communities, local-pref) — the "imports/exports" of BGP policy.
- `redistribute connected` in the BGP VRF imports the VRF's connected subnets
  (the PE-CE `/30` link subnet) into BGP; CE routes enter via eBGP sessions.
  Without `redistribute connected`, the CE-facing subnet is not advertised to
  remote sites (unless learned via CE); CE loopback/LAN routes still come from
  CE eBGP. **Import from CE = eBGP neighbor + route-policy in; export to CE =
  route-policy out + BGP best paths in the VRF; export to VPNv4 = RT export +
  VPNv4 advertisement; import from VPNv4 = RT import into VRF.**
- Global `vrf` block must exist with RT under `address-family ipv4 unicast`
  for the interface `vrf` binding and BGP VRF to import/export properly.

### 5.5 "BGP is easier but not"

**Easier than MPLS VPN in some ways:**

- No LDP/RSVP-TE/LDP-IGP sync to run, no label allocations to coordinate, no
  per-link label bindings; the IGP simply routes IPv6 locators.
- Service SID allocation is per-VRF like a VPN label; the BGP VPNv4/RR/RT/RD
  design, CE eBGP, redundancy, and route policy model are the same mental
  model as MPLS L3VPN. Skills transfer directly.
- The IPv6 underlay is a plain IPv6 IGP; adding a new PE/VRF only needs a
  locator and BGP VRF config (plus CE attachment).

**Not easier (the traps):**

- Two independent control-plane dependencies must both be healthy:
  IS-IS locator reachability (underlay) **and** BGP VPNv4 service SID/RT
  (overlay). A failure in either breaks data plane even if the other looks
  fine.
- SIDs are dynamically allocated; troubleshooting needs
  `show segment-routing srv6 sid` + `show cef vrf ...` + BGP detail, not just
  `show mpls forwarding`.
- SID structure/transposition in BGP detail is less intuitive than a label
  value; know which CLI lines are authoritative.
- MTU/PMTUD: 40-byte outer IPv6 header (+ SRH if multi-segment) is real.
- SRH/loops/security: in production, filtering SRH, protecting local SIDs,
  uRPF, max SID depth and core MTU are additional design tasks.
- BGP is still BGP: RR loop prevention, next-hop-self, route targets, best
  path, eBGP AS loops, policy. In this lab dual-homed CE best-path selection
  relies on IGP metric to the VPNv4 next hop (fd00::N), so IS-IS metric
  changes can move customer traffic.

---

## 6. Data plane in action: `show cef` is the truth

On OSL-CORE1-P1 (ingress PE for CE-UIO-1, router 1) for destination
`10.10.0.2/32` (CE-UIO-2):

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show cef vrf CUST-UIO 10.10.0.2/32
10.10.0.2/32, version 6, SRv6 Headend, ...
  ...
 LDI Update time ...

  Level 1 - Load distribution: 0
  [0] via fd00:100:2::/128, recursive

   via fd00:100:2::/128, 3 dependencies, recursive ...
    next hop VRF - 'default', table - 0xe0800000
    next hop fd00:100:2::/128 via fd00:100:2::/48
    SRv6 H.Encaps.Red SID-list {fd00:100:2:e001::}

    Load distribution: 0 (refcount 1)

    Hash  OK  Interface                 Address
    0     Y   GigabitEthernet0/0/0/3    fe80::2
```

Reading it line by line:

1. `SRv6 Headend` — this prefix is an SRv6 encapsulation/headend entry.
2. `via fd00:100:2::/128, recursive` — next hop is the remote locator endpoint
   (OSL-CORE1-P2's locator address; the route resolves recursively via the
   locator prefix).
3. `next hop VRF - 'default', table - 0xe0800000` — the recursion happens in
   the **default VRF** IPv6 table (underlay), not the customer VRF.
4. `next hop fd00:100:2::/128 via fd00:100:2::/48` — resolved through the
   IS-IS locator route `fd00:100:2::/48`.
5. `SRv6 H.Encaps.Red SID-list {fd00:100:2:e001::}` — reduced SRv6
   encapsulation with a single SID; the outer IPv6 DA will be
   `fd00:100:2:e001::`, no SRH required. (Same value as OSL-CORE1-P2's
   `uDT4 'CUST-UIO'` SID, owner `bgp-65000`.)
6. `Load distribution ... Interface GigabitEthernet0/0/0/3 Address fe80::2`
   — which underlay adjacency is used (here direct to OSL-CORE1-P2). For a
   distant locator with multiple equal-cost IS-IS paths, CEF/IS-IS distributes
   over ECMP interfaces (e.g. the 3 next hops for `fd00:100:25::/48`).

At OSL-CORE1-P2 (egress PE):

- The packet arrives with IPv6 DA `fd00:100:2:e001::`, which falls inside its
  locator `fd00:100:2::/48`. The SID table shows
  `fd00:100:2:e001:: uDT4 'CUST-UIO' bgp-65000 InUse`.
- The router executes the uDT4 behavior: decapsulates the outer IPv6 header
  and performs an IPv4 lookup in VRF `CUST-UIO`; `10.10.0.2/32` is reachable
  via the CE-facing link to CE-UIO-2 (its primary homing on OSL-CORE1-P2; you
  can verify both ends' VRF tables with `show route vrf CUST-UIO ipv4 unicast`).
- The inner IPv4 packet is forwarded unchanged to the CE.

MTU reminder: the outer IPv6 header adds 40 bytes (no SRH here). If the
customer sends full 1500-byte IPv4 packets over a 1500-byte underlay, they
would exceed MTU; production designs raise core MTU and/or clamp MSS, and must
never filter ICMPv6 Packet Too Big. In the lab, pings are small and pass.

---

## 7. Design and operations notes

### 7.1 Locator design

- **One locator per router** `/48` here, with 32-bit block + 16-bit node
  encoding router `N`, leaving 16 bits of function + 0 argument. That is
  simple and scales to 65,536 /48s from a /32; in production consider
  aggregation/summarisation boundaries and locator size vs per-VRF/per-prefix
  SID count.
- **Locator must be reachable via IGP** and must not overlap loopbacks or
  other locators. In this lab loopbacks are `fd00::N/128` and locators are
  `fd00:100:N::/48` — disjoint.
- If locators are global (for inter-AS/global SRv6), use PA/PI global space
  and filter SRH appropriately at borders; ULA locators are fine inside one
  domain (this offline lab).
- **Locator route summarisation**: RFC 9352 says locators should be advertised
  in SRv6 Locator TLV and (for algorithms 0/1) also in prefix TLV so legacy
  routers can forward; with ULA and one domain this is not an issue here. In
  multi-area/multi-domain designs, leaking/aggregating locators is a design
  decision.

### 7.2 Per-VRF vs per-prefix SID allocation

- `alloc mode per-vrf` in this lab: one uDT4 SID per VRF per PE. All routes in
  that VRF use the same SID; the egress VRF IPv4 table resolves the final
  destination. Scales well with customer prefixes (like one VPN label per
  VRF).
- `per-prefix` allocation (not configured): one SID per advertised prefix —
  more SIDs/forwarding entries, but allows per-prefix steering/behaviors.
  Teaching point: the mode changes SID counts and what the remote PE encodes,
  while BGP RT/RD/VRF semantics stay the same.

### 7.3 Finding and verifying SIDs (never hard-code)

| What | Command |
| --- | --- |
| Local locators | `show segment-routing srv6 locator` |
| All local SIDs + behaviors + owners | `show segment-routing srv6 sid` |
| IS-IS locator state | `show isis segment-routing srv6 locators` |
| Locator in LSP/TLV | `show isis database detail <router>.00-00` |
| Locator route in RIB | `show route ipv6 unicast <locator>` |
| Service SID advertised for a prefix | `show bgp vpnv4 unicast rd <RD> <prefix>` (on originating PE: `SRv6-VPN SID: …`); `show bgp vrf <vrf> <prefix> detail` (SRv6 L3 Service TLV/locator/SID structure) |
| Actual headend encapsulation | `show cef vrf <vrf> <prefix>` (`SRv6 Headend`, `H.Encaps.Red SID-list {…}`) |
| Egress owns SID | `show segment-routing srv6 sid` on egress |

### 7.4 Security/operational hardening (production discussion)

- **SRH filtering/validation**: only accept SRH from expected underlay
  interfaces/sources; limit max segments; drop packets with routing headers on
  CE/edge links; protect the control plane (SIDs are local IPv6 endpoints —
  apply infrastructure ACLs/CoPP so only transit underlay packets can hit
  them).
- **SID/locator space**: do not leak locators outside the domain unless
  intended; use uRPF/bogon filters; monitor SID reachability.
- **MTU/ECMP**: plan core MTU, verify PMTUD; hash entropy for IPv6/SRH (ECMP
  can collapse if outer headers lack entropy; SRv6 variant/cisco uses flow
  label or inner hash).
- **SIDs change**: changes/reloads/config order can re-allocate dynamic
  function values; monitoring/policy must query SIDs or use stable allocation
  mechanisms, not hard-coded addresses. After any reload/config change,
  re-verify CEF/`show segment-routing srv6 sid` alignment end-to-end.

### 7.5 Troubleshooting ladder for "route exists but ping fails"

1. **Underlay to remote locator**: `show route ipv6 unicast fd00:100:N::/48`
   (IS-IS route present? metric/ECMP?). If not: `show isis ipv6 route`,
   `show isis database detail` (locator TLV), IS-IS troubleshooting (note 03).
2. **BGP path/SID**: `show bgp vrf <vrf> <prefix>` (is path present/imported?
   RT correct? best path? next hop fd00::N?), `show bgp vpnv4 unicast rd <RD>
   <prefix>` on originating PE (SRv6-VPN SID present?), `show bgp vrf ... detail`
   (SID Locator/behavior present?).
3. **Egress SID ownership**: `show segment-routing srv6 sid` on egress (uDT4
   for the VRF exists and `InUse`? correct locator?). If not: check BGP VRF
   `segment-routing srv6 locator`, `alloc mode per-vrf`, locator Up; check
   config commit status.
4. **Ingress CEF**: `show cef vrf <vrf> <prefix>` (SRv6 Headend? recursion
   into default VRF? `H.Encaps.Red SID-list {…}` matches egress SID? interface
   adjacency present?). If CEF missing/wrong: `show route vrf <vrf>`,
   `show bgp vrf`, `clear`/re-converge carefully, check FIB state.
5. **Egress VRF forwarding**: `show route vrf <vrf> <prefix>` on egress
   (connected/CE route? correct CE interface?), CE link up, CE route back.
6. **Reverse direction**: repeat 1–5 for the return path/prefix (asymmetric
   failures are common with dual-homing/best-path changes).
7. **MTU/ACL**: check packet size, ICMPv6 PTB not filtered, no ACL dropping
   SRv6/outer IPv6 in a production setup.

---

## 8. Hands-on exercises

1. **Inventory the SIDs.** On OSL-CORE1-P1 run
   `show segment-routing srv6 sid`. Classify each SID as uN/uA/uDT4 and note
   its owner. How many uA SIDs are there and why? Map each uA interface to its
   IS-IS neighbour (hint: `show isis neighbors`).
2. **Decode a SID.** Take `fd00:100:2:e001::` on OSL-CORE1-P2. Which router
   owns it? What is the locator, block, node, function, argument? Confirm
   with `show bgp vpnv4 unicast rd 10.0.255.2:103 10.10.0.2/32` (look for
   `SRv6-VPN SID` and `Format: f3216`) and the SID structure in
   `show bgp vrf CUST-UIO 10.10.0.2/32 detail` on OSL-CORE1-P1.
3. **Follow the encapsulation.** On OSL-CORE1-P1 run
   `show route vrf CUST-UIO ipv4 unicast` and then
   `show cef vrf CUST-UIO 10.10.0.2/32`. Explain every line of the CEF output:
   why does the next hop say `fd00::2` but the CEF gateway says
   `fd00:100:2::/128`? What is the exact SID-list? Which interface does the
   hash pick?
4. **Check the egress.** On OSL-CORE1-P2 run `show segment-routing srv6 sid`
   and find the uDT4 SID for `CUST-UIO`. Confirm it equals the SID in ingress
   CEF. Then `show route vrf CUST-UIO ipv4 unicast` to see where 10.10.0.2/32
   is forwarded.
5. **Compare locator reachability.** On OSL-CORE1-P1 run
   `show route ipv6 unicast fd00:100:25::/48` (AES-PE1-1). Explain metric 51
   and the three equal-cost next hops. Which command shows the same prefix
   before installation in RIB? (`show isis ipv6 route`).
6. **Trace the imports/exports.** For one prefix (e.g. 10.10.0.2/32 in
   CUST-UIO), write down at each step which mechanism handles it:
   CE eBGP → PE VRF (`route-policy PASS in`, BGP VRF) → `redistribute
   connected` / connected route → VPNv4 export (RD, RT, SRv6 L3 Service TLV)
   → RR reflection → remote PE import (RT match) → CEF SRv6 Headend → IS-IS
   locator route → egress uDT4 lookup.
7. **Failure reasoning (read-only).** Pretend `segment-routing srv6 locator
   LOC1` is removed from BGP VRF CUST-UIO on OSL-CORE1-P2. Which commands on
   OSL-CORE1-P1 would first show a symptom, and what would `show cef vrf
   CUST-UIO 10.10.0.2/32` look like? Compare with the healthy output above.
8. **MPLS/GRE contrast.** Write a one-paragraph explanation for a colleague
   why (a) "SRv6 is MPLS without labels" is both useful and wrong, and (b)
   "SRv6 is GRE without tunnel interfaces" is both useful and wrong. Use the
   packet shapes and control-plane mechanisms above.

---

## 9. Check yourself

1. What are the three parts of an SRv6 SID? What bounds the function bits?
   Which part does the IGP route?
2. Why does the core not install a route for every SID from every router?
3. What do `uN`, `uA`, `uDT4` mean in XR's `show segment-routing srv6 sid`,
   and which process owns each?
4. Why are the per-VRF SIDs different between OSL-CORE1-P1, OSL-CORE1-P2 and
   OSL-PE1-2? How do you find the SID actually used on a given path?
5. What is in the outer IPv6 header in this lab's VPNv4 service? Is there an
   SRH? When would an SRH be needed?
6. List the four import/export mechanisms in the SRv6/BGP L3VPN design and one
   failure symptom for each.
7. Why does `show bgp vpnv4 unicast rd 10.0.255.2:103 10.10.0.2/32` show
   `SRv6-VPN SID: fd00:100:2:e001::/64` and `Format: f3216` while
   `show bgp vrf CUST-UIO 10.10.0.2/32` on OSL-CORE1-P1 shows
   `Transposed` SID text? Which output do you trust for the exact SID?
8. Explain `SRv6 H.Encaps.Red SID-list {fd00:100:2:e001::}` in words. Why
   "Red"? Why is it a single SID?
9. What does the egress PE do when it receives a packet with destination
   `fd00:100:2:e001::`? What command proves it owns that SID?
10. Give two ways SRv6 is like MPLS, two ways it is not; two ways it is like
    GRE, two ways it is not.
11. Where does the 40-byte outer IPv6 header matter? What is the MTU rule and
    what happens if an IPv6 router receives a packet larger than the next-hop
    MTU?
12. "BGP is easier but not" — give two things that got simpler and three that
    remain/turn harder in SRv6 L3VPN.
