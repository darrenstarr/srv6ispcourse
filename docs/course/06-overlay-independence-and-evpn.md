# 06 — Overlay independence: SRv6 is IPv6, but the overlay doesn't care; and L2 is likely going to EVPN

**Audience:** IOS engineer who is about to conclude "SRv6 is IPv6, so the
customer overlay must be IPv6 (or IPv4 is special)". This note kills that
misconception and then frames the L2/EVPN future module.
**Lab anchor:** the baseline lab is the proof: an IPv6-only SRv6 underlay
(`fd00::N` loopbacks, `fd00:100:N::/48` locators, IS-IS) carries **IPv4-only**
customer VPNs (31 IPv4 CEs, overlapping `10/8` addresses, 11 VRFs) with no IPv4
in the default VRF on backbone links. EVPN is not configured in the baseline;
this note explains what it is and what a future lab would need.
**Primary outcome:** explain underlay vs overlay independence with lab
evidence; describe how a VPNv6 or EVPN L2 overlay would ride on the same
fabric; describe EVPN route types, multihoming/IRB concepts and the concrete
gap list for an EVPN lab.

---

## 1. The two layers, precisely

| Layer | What it is in this lab | Address family | Who cares |
| --- | --- | --- | --- |
| **Underlay / transport** | 36 XRd routers, P2P links with link-local IPv6, loopback `fd00::N/128`, IS-IS Level-2 IPv6 unicast, SRv6 locators `fd00:100:N::/48`, locator routes with ECMP | **IPv6 only** | Provider core; IS-IS/CEF; SRv6 SID reachability |
| **Overlay / service** | 11 BGP VPNv4 VRFs (9 campus `CUST-*`, `CORP-IT`, `OT-SCADA`), 31 eBGP CEs, RT/RD/VRF, per-VRF SRv6 uDT4 SIDs | **IPv4 only** in baseline (customer prefixes, PE-CE links, CE loopbacks/LANs) | Provider PE/CE edge; BGP VPNv4; customer |

The outer IPv6 header is the transport. The inner IPv4 header is the service
payload. They meet at the PE's VRF + SRv6 headend/endpoint, glued by BGP
VPNv4 and IS-IS. **The fact that the outer header is IPv6 says nothing about
the inner packet**: SRv6 can encapsulate IPv4, IPv6 or Ethernet frames exactly
as MPLS can carry IPv4, IPv6 or L2 VPNs.

### 1.1 The lab proves it in five places

1. **No IPv4 on the underlay** (`show ipv4 interface brief` on OSL-CORE1-P1):
   Loopback0 and every backbone `GigabitEthernet0/0/0/0-3` are `unassigned` in
   the default VRF. Only `MgmtEth` (management) and CE-facing ports in customer
   VRFs have IPv4. Backbone interfaces carry only `fe80::N` link-local IPv6
   (`show ipv6 interface brief`), with `fd00::N` loopbacks and locators routed
   by IS-IS.
2. **BGP transport is IPv6, BGP payload is IPv4:** iBGP VPNv4 sessions are
   established over `fd00::N` loopbacks (`neighbor fd00::N`, `update-source
   Loopback0`, `encapsulation-type srv6`), while the VPNv4 address family
   carries IPv4 prefixes (`10.10.0.0/8`, `10.255.0.0/16`).
3. **Remote IPv4 routes have IPv6 next hops:** `show route vrf CUST-UIO ipv4
   unicast` on OSL-CORE1-P1 shows `B 10.10.0.2/32 [200/0] via fd00::2
   (nexthop in vrf default)` — an IPv4 prefix resolved through an IPv6
   loopback in the default VRF.
4. **CEF shows the translation explicitly:** `show cef vrf CUST-UIO
   10.10.0.2/32` → `SRv6 Headend`, `next hop VRF - 'default'`, `SRv6
   H.Encaps.Red SID-list {fd00:100:2:e001::}` — IPv4 prefix, IPv6 service SID,
   default-VRF recursion.
5. **CEs know nothing about IPv6:** the IOL CE configs are IPv4 loopbacks
   `10.10.0.x/32`, IPv4 LANs `10.10.x.0/24`, IPv4 eBGP neighbors
   `10.255.x.2/.6`, AS numbers; no IPv6 addressing or routing on the CEs.
   Customer VRFs are isolated by RT/RD/VRF/SID, not by address family.

Management is a third, separate plane: IPv4 `172.20.32.0/22` and IPv6
`3fff:172:20:32::/64` on MgmtEth. It does not participate in SRv6 at all.

**Teaching conclusion:** "SRv6 is IPv6" is a statement about the *transport
encapsulation and SID addressing*. Overlay semantics — address family,
overlapping addressing, tenant isolation, L2 vs L3, unicast/broadcast —
are independent and carried by BGP address families and service SIDs.

---

## 2. Overlay family #1: IPv6 customer VPN (VPNv6 / uDT6) — not configured, but the same fabric

Nothing in the underlay needs to change to carry IPv6 customers. The minimal
conceptual extension (a future lab, to be verified on the target XR release):

1. CE sites get IPv6 addresses (e.g. an IPv6 loopback `/128` and LAN `/64`
   from a customer PA/PI or ULA space); CE eBGP peers IPv6 in the VRF.
2. PE VRF gets `address-family ipv6 unicast` on the interface and in the VRF
   definition (import/export RT), and the BGP VRF gets an IPv6 address family
   with `segment-routing srv6` + `alloc mode per-vrf` → the PE allocates a
   **uDT6** SID (End.DT6-style IPv6 table lookup) from the same locator
   (XR's micro-segment naming; verify exact syntax/SID behavior on the target
   release).
3. BGP VPNv6 address family (`vpnv6 unicast`) is enabled on the same iBGP/RR
   sessions and over the same IPv6 loopbacks; `encapsulation-type srv6` and
   RT/RD semantics are analogous to VPNv4.
4. The data plane becomes IPv6-in-IPv6: outer IPv6 header DA = remote uDT6
   SID; egress PE executes uDT6 (decapsulate, look up IPv6 VRF table) and
   forwards to the CE. The same IS-IS locators/ECMP carry it.

What stays identical: IS-IS underlay, locators, RRs, VRF/RT/RD model, per-VRF
SID allocation concept, overlapping-address isolation, operational commands
(substitute `ipv6` AF / `uDT6`).

What is genuinely new to teach: IPv6 customer addressing and delegation
(see note 02), dual-stack VRFs (same VRF carrying IPv4 and IPv6 with one or
two SIDs depending on platform/mode), PMTUD/MTU for IPv6 payloads, and the
fact that the provider's underlay address family (IPv6) no longer contrasts
with the customer's (also IPv6) — the independence is now between two IPv6
address plans (provider infrastructure vs customer PA space), which is still
a clean separation.

---

## 3. Overlay family #2: L2 services and EVPN

### 3.1 Why EVPN is the likely L2 answer

Service providers historically built L2VPN with VPLS/VPWS (LDP/BGP
auto-discovery + flood-and-learn or LDP signaling). EVPN (Ethernet VPN, BGP
EVPN, RFC 7432) replaces that with a **BGP control plane** that distributes
MAC/IP reachability and multihoming state:

- **Scale/control:** BGP RRs (which this lab already has — three of them) carry
  EVPN routes; PEs learn MAC/IP reachability from BGP instead of data-plane
  flooding; ARP/ND suppression reduces broadcast/multicast load.
- **Multihoming:** ESI-based dual-homing with all-active load sharing, fast
  failover, designated forwarder election — the L2 analogue of the lab's
  dual-homed CEs.
- **Anycast/distributed gateway:** IRB (integrated routing & bridging) lets a
  subnet be stretched across sites with a distributed anycast gateway; useful
  for campus/hospital pairs, data-centre fabrics and multi-site L2 extension.
- **Unified operational model:** same BGP/RT/RD/RR/policy/troubleshooting
  skills as the VPNv4 L3VPN already taught; EVPN can carry L2 (MAC-VRF),
  L3 (IP-VRF, symmetric IRB) and even IP prefixes (Type 5) in one address
  family.
- **Transport-independent:** EVPN can run over MPLS, VXLAN or **SRv6**; the
  control plane is the same BGP EVPN AF, only the data-plane SID/label/VNI
  encoding changes. On this lab's fabric, EVPN over SRv6 would reuse the
  existing IPv6/IS-IS/SRv6 underlay with no IGP change.

### 3.2 EVPN building blocks and route types

| Concept | Meaning in EVPN |
| --- | --- |
| EVPN instance / EVI / MAC-VRF | One L2 service (a bridge domain) on a PE; per-EVI RT import/export, RD, Ethernet Tag |
| Bridge domain (BD) | Local L2 broadcast domain on the PE; attachment circuits (ACs) map CE ports/VLANs into it |
| Ethernet Segment (ES) / ESI | A set of links from one CE/host (or LAG) to one or more PEs, identified by a 10-byte ESI; enables multihoming (all-active or single-active) |
| IP-VRF / L3 VNI | A VRF for routed traffic; in symmetric IRB, L2 and L3 VRFs are linked by a shared L3 VNI/SID |
| IRB / anycast gateway | Integrated Routing and Bridging: PE routes between subnets/VRFs and bridges MACs; anycast gateway uses the same gateway MAC/IP on all PEs for a subnet so hosts can use any PE |
| Route Target | Extended community controlling import/export of EVPN routes per EVI/EVI+ESI/IP-VRF; same RT/RD mental model as VPNv4, different granularity |
| BUM traffic | Broadcast, Unknown unicast, Multicast; handled by Type 3 (ingress replication / multicast) or EVPN multicast/BIER options |

**BGP EVPN address family:** AFI 25 (L2VPN), SAFI 70 (EVPN). Five route types
are the core vocabulary (RFC 7432; Type 5 from RFC 9136):

| Type | Name | Key fields | Used for |
| ---: | --- | --- | --- |
| 1 | Ethernet Auto-Discovery (A-D) | ESI, Ethernet Tag, label/SID | Multihoming: aliasing, fast convergence, split horizon, per-ES/per-EVI withdrawal |
| 2 | MAC/IP Advertisement | MAC, optional IP, ESI, Ethernet Tag, label/SID, RT | MAC learning, host routes (/32,/128), ARP/ND suppression, MAC mobility |
| 3 | Inclusive Multicast Ethernet Tag (IMET) | Ethernet Tag, originator IP, tunnel/SID info | BUM replication (ingress replication list or multicast) |
| 4 | Ethernet Segment | ESI, originator IP | ESI discovery and designated-forwarder (DF) election for multihoming |
| 5 | IP Prefix | IP prefix, GW IP, ESI, label/SID, RT | L3 prefix advertisement for IP-VRF / symmetric IRB (IP routing between subnets) |

**Multihoming model (why EVPN is attractive for L2):**

- A CE/switch/LAG dual-homed to two PEs advertises the same ESI on both
  attachment circuits. Types 1 and 4 carry ES state; Type 2 routes carry the
  MAC/IP reachability learned from the CE.
- **All-active:** both PEs forward traffic for the ES; remote PEs can load
  balance/alias across both (Type 1 aliasing); split-horizon prevents looping
  a packet back out the same ES; a designated forwarder (DF) is elected per
  ES/EVI for BUM traffic so it is not duplicated to the CE.
- **Single-active:** only the DF forwards for the EVI; the other PE is standby.
- **MAC mobility:** host moves from one PE/ES to another; Type 2 route carries
  a MAC mobility sequence number; BGP path selection picks the newer
  advertisement; duplicate MAC/ESI misconfigurations are visible in EVPN
  routes (great troubleshooting lab).
- **ARP/ND suppression:** PEs learn IP-MAC bindings from Type 2 routes and
  answer ARP/ND locally, reducing flooding across the fabric.

### 3.3 EVPN over SRv6 — how it would fit this fabric

EVPN over SRv6 (RFC 9252, "BGP Overlay Services Based on SRv6 Network
Programming") reuses the same BGP EVPN routes and same IS-IS/SRv6 underlay;
the service label/VNI becomes an **SRv6 SID** derived from the PE's locator:

- **Type 2 (MAC/IP unicast):** carries an SRv6 SID for unicast L2 lookup, e.g.
  an `End.DT2U`-style SID: the egress PE decapsulates and looks up the
  destination MAC in the L2/MAC-VRF table associated with the SID.
- **Type 2/3 BUM:** uses an `End.DT2M`-style SID (flood to the L2 table of the
  bridge domain/ESI filtering) or a multicast/replication list; Type 3 IMET
  distributes the replication list/SID.
- **Type 2/5 routed (IRB):** carries an `End.DT4`/`End.DT6` (uDT4/uDT6) SID
  for an IP-VRF, reusing the exact per-VRF SID concept from this lab's VPNv4
  service; symmetric IRB uses an L3 SID plus optional L2 SID.
- **Ethernet Segment routes (Type 1/4):** carry ESI and SRv6/aliasing state;
  DF election and split-horizon are control-plane/forwarding features on the
  PE.
- **Underlay:** unchanged! IS-IS Level-2 IPv6 advertises locators; BGP EVPN
  AF (AFI 25/SAFI 70) runs over the same IPv6 loopback iBGP/RR sessions; the
  SIDs are allocated from locators and routed via IS-IS exactly like uDT4 in
  the VPNv4 baseline. No MPLS/LDP/RSVP, no VXLAN required for EVPN-over-SRv6
  (though EVPN over VXLAN is another common deployment).

**Platform caution:** exact XR syntax and feature support for EVPN over SRv6
(specific End.DT2/DT2U/DT2M behavior names, SRv6 SID sub-TLVs, bridge-domain
and ESI commands, anycast IRB, all-active multihoming) depend on the IOS-XR
release and license. XRd 27.1.1.20I is the lab image; the baseline configs
here do not exercise EVPN. Treat the EVPN module as a **design + lab-
validation project**, not a copy-paste of the VPNv4 configs. First prove EVPN
over SRv6 on a scratch pair or lab copy, then codify it in `tools/build_lab.py`
and regenerate the lab.

### 3.4 What a future EVPN lab in `srv6ispcourse` needs

Current lab state: 31 CE routers are **L3 routers** (loopback + LAN
Loopback10, IPv4 eBGP only); there are no customer L2 segments, no CE switches
other than the management-only `OSL-CORE1-SW`, no ESIs, no bridge domains on
PEs. To teach EVPN properly, add:

1. **An L2 customer design** (e.g. campus/hospital pairs as one stretched L2
   segment across two sites, or a datacentre leaf-spine pair of CEs).
   Implementation options: add Linux bridge/VPCS/host nodes or repurpose some
   IOL-L2 switches as CE switches with access ports; or configure CEs with
   bridge-groups / BVI / trunk links (IOL capabilities need checking; adding
   explicit L2 nodes to `tools/build_lab.py` is cleaner and visible in the
   topology).
2. **Attachment circuits and ESIs:** dual-homed CE switch links to two PE ports
   with a shared ESI; bridge domains on PE ports; VLAN/Ethernet Tag mapping
   (all-active first, then single-active).
3. **EVPN AF on iBGP/RRs:** the 3 RRs carry EVPN routes (AFI 25/SAFI 70);
   RRs are already full-mesh control-plane hubs; configure EVPN
   `encapsulation-type srv6` on the EVPN EVPN/iBGP sessions (verify XR syntax
   on the image) and per-EVI VRF/RT/RD.
4. **SRv6 EVPN behaviors/SIDs:** allocate SIDs from existing locators for
   each bridge domain/IP-VRF; advertise them via BGP EVPN route types; verify
   `show segment-routing srv6 sid` shows the new SID owners and behaviors, and
   CEF shows EVPN/L2 encapsulations to remote SIDs (platform-specific output;
   validate).
5. **IRB/anycast gateway exercise:** add a routed subnet behind the L2 segment
   with a distributed anycast gateway on two PEs; test inter-subnet routing
   (symmetric IRB), ARP/ND suppression, and host mobility.
6. **Failure exercises:** shut one ES link/PE (all-active aliasing/fast
   convergence, split-horizon correctness, DF re-election), move a MAC between
   PEs (MAC mobility), misconfigure ESI/RT to see the failure signature.
7. **Observability:** EVPN routes on RRs/PEs (route types 1-5), MAC tables,
   SID/CEF entries, ping between hosts on L2/IRB, syslog/gNMI telemetry as
   already built (the 37-XRd gNMI gateway would automatically cover any new
   XRd target if added to inventory/provisioning).

An explicit non-goal for the first EVPN module: full VXLAN/EVPN fabric,
multicast BUM optimization, and multi-AS EVPN are advanced extensions; start
with single-AS, ingress replication, one EVI, two PEs, dual-homed CE.

---

## 4. Why "L2 is likely going to be EVPN if it becomes a thing"

- **Industry direction:** EVPN has become the common BGP control plane for L2
  VPN (service provider) and DC/VXLAN fabrics; VPLS/VPWS with LDP flood-and-
  learn is legacy. If the course adds L2, EVPN is the model students will
  meet in real networks.
- **It reuses what the course already taught:** BGP RRs, address families,
  RT/RD, policy, multihoming best path, route reflection, and SRv6
  locator/SID allocation all transfer directly; EVPN adds MAC/IP route types,
  ESI/DF, IRB/anycast behaviour.
- **It is transport-independent:** EVPN over SRv6 on this same fabric is a
  natural capstone that proves the overlay-independence thesis: IPv4 VPNv4
  today, IPv6 VPNv6 and Ethernet EVPN tomorrow — same IPv6/IS-IS/SRv6
  underlay, same BGP control-plane discipline, different service semantics.
- **Teacher framing:** MPLS taught "label = service"; SRv6 taught "SID =
  instruction/locator"; EVPN teaches "BGP becomes the MAC/IP reachability
  control plane and the PE becomes a distributed L2/L3 switch with anycast
  gateway". That is a satisfying final mental-model step after the
  XR/IPv6/IS-IS/SRv6 progression.

---

## 5. Exercises and discussion

1. **Prove overlay independence from the baseline.** On OSL-CORE1-P1 collect:
   - `show ipv4 interface brief` (no IPv4 in default VRF on backbone links)
   - `show ipv6 interface brief` (link-local + ULA only)
   - `show route vrf CUST-UIO ipv4 unicast` (IPv4 routes via `fd00::N`)
   - `show cef vrf CUST-UIO 10.10.0.2/32` (SRv6 headend over IPv6 underlay)
   - `show bgp vrf CUST-UIO 10.10.0.2/32 detail` (`Source AFI: VPNv4 Unicast;
     Source VRF: default`)
   Explain in one paragraph why none of these would change if the customer
   were IPv6 instead of IPv4 (other than the VRF/BGP tables, the uDT6 SID
   behavior and the inner header).
2. **VPNv6 design sketch.** Write the YANG/CLI-level change list (on a lab
   copy) to add one IPv6 customer VRF to the baseline:
   - CE IPv6 loopback/LAN, eBGP IPv6 neighbor;
   - PE interface IPv6 address in VRF, VRF/BGP VRF IPv6 AF, RT/RD, SRv6
     per-VRF SID (uDT6);
   - VPNv6 AF on iBGP/RR sessions with `encapsulation-type srv6`;
   - verification commands (route in VRF, VPNv6 RD entry, SID owner/behavior,
     CEF H.Encaps to remote uDT6, ping).
   Predict what stays byte-for-byte unchanged (IS-IS, locators, RRs, BGP
   policy) and why.
3. **EVPN route-type matching.** For each route type 1-5, give a packet/host
   event in a dual-homed EVPN L2 site that would cause it to be advertised
   or withdrawn (e.g. CE link down → Type 1 withdrawal; host MAC learned →
   Type 2; new PE in EVI → Type 3; ESI DF election → Type 4; subnet routed via
   IRB → Type 5).
4. **All-active vs single-active.** Draw a CE switch dual-homed to PE1/PE2
   with one ESI. Explain which PEs forward unicast, BUM and return traffic in
   each mode; which routes prevent looping (split horizon/ESI label/SID);
   what happens when PE1 fails.
5. **Anycast gateway.** Explain why the same gateway MAC/IP on all PEs allows
   a host on site A to use its local PE as default gateway while a virtual
   machine moves to site B without changing its IP; what must be true about
   the subnet/ARP/ND and the EVPN Type 2/5 routes.
6. **EVPN lab gap list.** Compare the current `tools/build_lab.py` (L3 CEs
   only) with §3.4. Write the change list for a future lab (new node types,
   bridge domains/ESIs, EVPN AF on RRs, SRv6 SID behaviors, verification
   scripts) and identify the first proof-of-concept you would run on a scratch
   pair before modifying the 71-node baseline.
7. **Design question.** The lab already has three RRs, 37 XRd routers and a
   37-target gNMI→OTLP gateway. If EVPN is added, what changes for telemetry
   (new OpenConfig paths, EVPN/BGP state, MAC tables), and what would you add
   to monitoring/troubleshooting? (No code needed — a design list.)

---

## 6. Check yourself

1. In this lab, which protocol/table proves the underlay is IPv6-only? Which
   table proves customers are IPv4-only? Where exactly do the two meet?
2. "SRv6 is IPv6" — which part of SRv6 is IPv6, and which parts are
   independent of the payload's address family?
3. What replaces the VPNv4 label and the IPv4 VRF lookup when you add an IPv6
   customer? What becomes the inner header? What does not change?
4. What is EVPN's BGP address family (AFI/SAFI), and what do Type 1, 2, 3, 4
   and 5 routes each carry?
5. What is an ESI and what problems does it solve compared to a CE with two
   independent links to two PEs?
6. Describe the data plane for EVPN over SRv6 for a unicast frame between two
   PEs: outer IPv6 DA, endpoint behavior, egress lookup. How is it different
   from the VPNv4/walkthrough in note 05? What stays identical?
7. Why is EVPN a likely direction for L2 services rather than VPLS/VPWS?
8. What does this lab lack for an EVPN module, and what would you build first
   to validate it? Why should that be done on a scratch pair/lab copy rather
   than on the 71-node baseline?
9. How could you prove that an EVPN overlay is independent of the underlying
   SRv6 transport (IPv6) — what would change if the same EVPN control plane ran
   over MPLS or VXLAN instead?
