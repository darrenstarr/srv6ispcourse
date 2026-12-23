# Course subject notes — from "IOS IPv4 MPLS/OSPF god" to IOS-XR, IPv6, IS-IS, SRv6 and EVPN

These notes are the **subject-matter deep dives** that feed the course outline.
They are written for an engineer who is fluent in classic IOS, IPv4, OSPF and
MPLS, and who is now sitting in front of a Cisco IOS-XR router, an IPv6-only
IS-IS underlay and an SRv6 L3VPN fabric.

Each note is grounded in the **live `srv6ispcourse` lab** on host `bob`
(`/home/cave/.clab/srv6ispcourse`): the generated configurations, the actual
CLI output, and the checks in this repository. Student-facing exercises and
instructor verification commands are included, so the final outline can be cut
directly from these notes.

> `docs/course-outline.md` is still the earlier draft outline. Use these notes
> as the source material and rebuild the weekly/module outline from the
> "Course spine" table below.

---

## 1. The teaching thesis

Each part of the course fixes one specific **mental-model break** for an IOS
engineer. Keep them distinct; do not let "it's all just routing" hide the new
concepts.

| # | The engineer arrives with | What actually changes | Note |
| --- | --- | --- | --- |
| 1 | IOS CLI, `wr mem`, single image, interface = port | **IOS-XR is a different operating system**: commit model, process model, RP/LC naming, address-family-centric config, long-lived committed config, telemetry built in | [01 — IOS-XR for IOS engineers](01-ios-xr-for-ios-engineers.md) |
| 2 | IPv4 everywhere, ARP, addresses on every link | **IPv6 is link-local first**: adjacent links can be routed with `fe80::/10` only; `fc00::/7` when you need internal routed addresses; global internet routing is a different allocation/filtering discipline | [02 — IPv6 for MPLS engineers](02-ipv6-for-mpls-engineers.md) |
| 3 | OSPF over IPv4, LSA types, router-ids | **IS-IS is a CLNS-native link-state protocol** with NETs, LSPs and TLVs, single-topology IPv6, wide metrics, and the SRv6 locator TLV. XR's database is very readable; XE needs care with metric style | [03 — IS-IS single topology](03-isis-single-topology.md) |
| 4 | MPLS labels, LDP/RSVP-TE, GRE tunnels | **SRv6 is source routing in the IPv6 data plane**: 128-bit SIDs, endpoint behaviors (uN/uA/uDT4), locator + function, no LDP/RSVP, no GRE tunnel interfaces, SRH only when a segment list is needed. The "imports and exports" are where the real work is | [04 — SRv6 explained](04-srv6-explained.md) |
| 5 | BGP VPNv4 over MPLS, route reflectors, VRF/RT/RD | **BGP VPNv4 survives unchanged in shape** (RRs, VRF, RD/RT, eBGP CEs), but carries an SRv6 L3 Service TLV/uDT4 SID instead of a VPN label. BGP is easier but not easy | [05 — BGP L3VPN over SRv6](05-bgp-l3vpn-over-srv6.md) |
| 6 | "The overlay is the same protocol as the transport" | **The overlay does not care that SRv6 is IPv6**: IPv4 customer prefixes ride inside IPv6 outer headers, and EVPN L2/L3 services can use the same SRv6 underlay. L2 services are most likely going to EVPN | [06 — Overlay independence and EVPN](06-overlay-independence-and-evpn.md) |

---

## 2. The lab at a glance

| Item | Value |
| --- | --- |
| Backbone PoP sites | 18 (6 core P sites, 12 regional PE sites) |
| Backbone routers | 36 Cisco IOS XRd control-plane, `27.1.1.20I` |
| Customer / edge sites | 20 (9 campus/hospital pairs, 6 utility offices, 5 hydropower OT sites) |
| CE routers | 31 Cisco IOL (IOS-XE-family stand-in, 17.15.1) |
| Extra lab nodes | `OSL-CORE1-SW` (IOL-L2 access switch), `OSL-CORE1-PC` (Debian 12 jump PC), `OSL-CORE1-XE1` (c8000v IOS-XE), `OSL-CORE1-XR1` (dedicated XRd) |
| Total nodes / links | **71 nodes / 111 links** |
| Links | 38 inter-site backbone + 18 same-site router-pair + 53 CE access |
| Routing baseline | IS-IS L2 IPv6-only underlay, SRv6 locators, 3 BGP RRs, BGP VPNv4 over SRv6, eBGP CEs |
| BGP AS | 65000 (provider); CEs use unique private ASes 65101–65131 |
| Management | `clab-srv6ispcourse`, IPv4 `172.20.32.0/22`, IPv6 `3fff:172:20:32::/64` (RFC 9637 documentation space), OOB from the data plane |
| Jump PC | `172.20.32.250`, user `cave` / `Minions12345` (lab-only credentials), also SSH key auth |
| Lab host | `cave@10.2.0.3` ("bob"), clab-api `https://127.0.0.1:8090` |
| Source of truth | `data/topology.json` (generated), `labs/srv6ispcourse/configs/`, `tools/*.py` |

### 2.1 Underlay addressing scheme (all 36 XRd, router number `N` = 1..36)

| Object | Value | Why |
| --- | --- | --- |
| Loopback0 | `fd00::N/128` | Unique ULA loopback used by iBGP (`update-source Loopback0`, RR peer addresses) and as the IS-IS router address |
| SRv6 locator | `fd00:100:N::/48` (name `LOCN`) | Routable prefix containing all SIDs of router `N`; advertised by IS-IS |
| Link-local | `fe80::N` on every P2P data interface | IS-IS adjacency, IPv6 next hops; no global prefix on backbone links |
| IS-IS NET | `49.0001.0000.0000.00NN.00` (`NN` = hex `N`) | Area 49.0001, 6-byte system-id derived from `N`, NSEL 00 |
| BGP router-id | `10.0.255.N` | Unique per router; also appears in RD (`<rid>:<tenant>`) |
| Management | `172.20.32.<...>` / `3fff:172:20:32::...` | Out-of-band, unique, never used for customer traffic |

Router roles: 12 core P routers (`*-CORE1-P1/P2`: OSL-CORE1, OSL-CORE2,
KRS-CORE1, SVG-CORE1, BGO-CORE1, TRD-CORE1) and 24 PE routers (12 regional
sites × 2). Some P routers also have local CE attachments, so "P" vs "PE" is a
homing role, not a strict capability boundary in this lab.

### 2.2 Tenants and intentional address conflicts

| Tenant / VRF | Route target | Tenant # | CE routers |
| --- | --- | ---: | --- |
| `CUST-NTNU`, `CUST-STOLAV`, `CUST-UIO`, `CUST-UIB`, `CUST-UIS`, `CUST-UIA`, `CUST-NMBU`, `CUST-GJOVIK`, `CUST-UIT` | `65000:101` … `65000:109` | 101–109 | 2 each (9 campus/hospital pairs) |
| `CORP-IT` | `65000:201` | 201 | 8 (Oslo/Trondheim pairs dual-homed, 4 regional singles) |
| `OT-SCADA` | `65000:202` | 202 | 5 hydropower plants, single-homed |

Every customer VRF **deliberately reuses** `10.10.0.0/24`, `10.10.10.0/24`…
`10.10.60.0/24`, and `10.255.x.x/30` PE–CE blocks. Isolation comes only from
VRF + RT + RD + per-VRF SRv6 SID. A missing RT or wrong VRF binding shows up
immediately as visible address conflict/leak — that is the teaching point.

---

## 3. How to use these notes

| File | Question it answers |
| --- | --- |
| [01-ios-xr-for-ios-engineers.md](01-ios-xr-for-ios-engineers.md) | How do I think and work in IOS-XR when I know IOS? What is different in XR vs IOS-XE/IOL? What is XRd? |
| [02-ipv6-for-mpls-engineers.md](02-ipv6-for-mpls-engineers.md) | What do I need from IPv6 to run this ISP: link-local, ULA `fc00::/7`, global `2000::/3`, ND, headers, MTU, internet routing and filtering? |
| [03-isis-single-topology.md](03-isis-single-topology.md) | What is CLNS/NET/LSP/TLV, what does the database actually contain, what is single-topology IS-IS, why wide metrics, how do I troubleshoot it on XR/XE? |
| [04-srv6-explained.md](04-srv6-explained.md) | What is SRv6, why is it like MPLS but not, like GRE but not, what are locators/SIDs/behaviors, where are the imports/exports, why is BGP easier but not? |
| [05-bgp-l3vpn-over-srv6.md](05-bgp-l3vpn-over-srv6.md) | How does BGP VPNv4 + route reflectors + VRF/RT/RD + per-VRF SID actually work here, and how do I walk a packet and debug it? |
| [06-overlay-independence-and-evpn.md](06-overlay-independence-and-evpn.md) | If SRv6 is IPv6, why does the customer not care? How would IPv6 VPNs and EVPN (L2) fit on the same fabric? |
| [07-lab-command-reference.md](07-lab-command-reference.md) | What commands and scripts work in this lab, what fails on XR/XE/IOL, and where is the evidence? |

Suggested reading order for an instructor preparing the course is 01 → 02 →
03 → 04 → 05 → 06 → 07. Suggested classroom order follows the same progression
with labs embedded at each step.

---

## 4. Course spine (pre-outline input)

This table is the bridge to the final course outline: each row is a
single-session candidate with one primary learning outcome, the lab evidence
that proves it, and the note to teach from.

| Session idea | Learner can … | Lab evidence / exercise | Note |
| --- | --- | --- | --- |
| 1. IOS-XR bootcamp | commit, roll back and verify config in XR; explain process model and interface naming | `configure terminal` → change a description → `commit`; `show configuration commit list`; `rollback configuration last 1`; compare XR and XE show outputs | 01 |
| 2. Reading the XR paper cuts | navigate XR to find state (interfaces, routes, AF, VRF, BGP, IS-IS, SRv6) | run the command reference on `OSL-CORE1-P1`, `OSL-PE1-1`, `CE-NTNU-1` | 01, 07 |
| 3. IPv6 link-local and ULA | explain and verify why backbone links have no global addresses; read NDP and IPv6 interface state | `show ipv6 interface brief`, `show ipv6 neighbors`, `show isis neighbors detail`; ping `fd00::25` | 02 |
| 4. IPv6 on the internet | allocate from a /32, route/summarise, filter bogon/ULA/docs, explain RPKI/ROA and MTU/PMTUD | design an 18-site /48 plan; inspect `3fff:172:20:32::/64` as docs space; discuss SRv6 overhead | 02 |
| 5. IS-IS from the database up | identify NET parts, read an LSP, explain IIH/LSP/CSNP/PSNP, wide vs narrow, single vs multi-topology | `show isis database`, `show isis database detail OSL-CORE1-P1.00-00`, `show isis neighbors detail`, `show isis ipv6 topology` | 03 |
| 6. IS-IS troubleshooting + XR/XE | localise adjacency, prefix and locator problems; list XR/XE command/config differences | `show isis interface`, `show isis ipv6 route`, locator TLV check, compare `show clns neighbors` (invalid on XR) with XE | 03 |
| 7. SRv6 mental model, SIDs and behaviors | decode a SID (`locator/function/arg`), explain uN/uA/uDT4, find SIDs and their owners | `show segment-routing srv6 locator`, `show segment-routing srv6 sid`, `show isis segment-routing srv6 locators`, `show cef vrf CUST-UIO 10.10.0.2/32` | 04 |
| 8. SRv6 imports/exports and BGP | explain how locator advertisement, BGP VRF SID allocation, RT import/export and redistribution fit together | `show isis database detail` (locator TLV), `show bgp vpnv4 unicast rd 10.0.255.2:103 10.10.0.2/32`, `show bgp vrf CUST-UIO 10.10.0.2/32 detail` | 04, 05 |
| 9. VPNv4 walkthrough | trace a customer packet across ingress PE, IS-IS core, egress PE and CE with commands | follow the CUST-UIO/CE-UIO-1 walkthrough; predict the SID on the remote PE and confirm in CEF | 05 |
| 10. Route reflectors, dual-homing and resilience | explain RR redundancy, best-path selection among dual-homed paths, CE failover, and test it | `show bgp vpnv4 unicast summary` (35 on RR, 3 on client), inspect the same prefix from 3 RRs, fail one CE uplink and restore | 05 |
| 11. VRF isolation and overlapping addresses | prove the same `10.10.0.1/32` exists in different VRFs without leaking; explain RT/RD/SID separation | compare `show route vrf CUST-UIO` and `show route vrf CUST-NMBU`; deliberately mis-scope a command | 05, 06 |
| 12. Overlay independence and EVPN outlook | explain why SRv6's IPv6 transport is invisible to IPv4/L2 overlays; describe EVPN route types and how EVPN over SRv6 would extend the lab | inspect default-VRF `show ipv4 interface brief` vs VRF routes; sketch EVPN multi-homing/IRB design | 06 |
| 13. Operations and telemetry (optional) | show how the same devices are observed: TLS syslog, SNMPv3/Prometheus, OTLP collector, gNMI gateway | `docs/graylog.md`, `docs/monitoring.md`, `docs/opentelemetry.md`, `docs/mdt-gateway.md`; gateway logs show 37/37 sync | 07 |

---

## 5. Teaching traps worth calling out early

These are real behaviours observed in this lab. Each one makes a memorable
five-minute "why did that fail?" exercise.

1. **`commit` is the save.** There is no `write memory` step in IOS-XR; an
   uncommitted change is just candidate config (`show configuration failed` /
   `abort` leaves the running config alone). `commit` persists the config.
2. **`show isis route` on XR asks for IPv4 by default** and returns
   `% No IS-IS instances are configured to run IPv4 Unicast` — because this is
   an **IPv6-only** IS-IS instance. Use `show isis ipv6 route` and
   `show isis ipv6 topology`.
3. **There is no `show clns neighbors` on XRd 27.1.1.20I** (it fails with
   `% Invalid input detected`). XR uses `show isis neighbors` /
   `show isis interface`; IOS-XE keeps the CLNS commands.
4. **Unix pipes do not work in XR CLI** (`show ... | head` fails); XR uses its
   own filter syntax: `show ... | include <regex>`.
5. **`show bgp vpnv4 unicast 10.10.0.2/32` is empty** because the prefix is
   not a bare IPv4 prefix in the VPNv4 table; it is RD-qualified:
   `show bgp vpnv4 unicast rd 10.0.255.2:103 10.10.0.2/32`, or look in the VRF
   with `show bgp vrf CUST-UIO 10.10.0.2/32`.
6. **Link-local ping with an interface scope does not work on XRd-CP** in this
   image (`ping ipv6 fe80::19%GigabitEthernet0/0/0/0` fails with
   `unknown getaddrinfo() error` / host not known). `ping ipv6 fd00::25` works.
   Use `show isis neighbors detail` and `show ipv6 neighbors` to verify
   link-local state on XR.
7. **Per-VRF SRv6 SIDs are dynamically allocated**, so they differ from router
   to router and even per VRF order: on OSL-CORE1-P2 `CUST-UIO` is
   `fd00:100:2:e001::`; on OSL-CORE1-P1 `CUST-UIO` is `fd00:100:1:e002::`.
   Never hard-code them; verify in `show segment-routing srv6 sid`,
   `show bgp vpnv4 unicast rd …`, and `show cef vrf …` (`SRv6 H.Encaps.Red
   SID-list {…}`).
8. **Every tenant reuses the same IPv4 blocks.** Running `show route 10.10.0.1`
   without a VRF shows nothing useful; always include the VRF context. The
   isolation is real but only because RT/RD/VRF/per-VRF SID line up.
9. **CE AS numbers are unique per CE (65101–65131).** If two CEs in the same
   VRF/tenant share an AS, eBGP AS-loop prevention breaks loopback exchange;
   the alternatives are `as-override`/`allowas-in`/unique AS as discussed in
   the CE section of note 05.
10. **IOS-XR is wide by default; IOS-XE is not always wide.** The lab config
    explicitly sets `metric-style wide` under IS-IS; SRv6 locator advertisements
    and consistent IPv6 metrics assume wide TLVs. On IOS-XE/classic platforms,
    verify/configure `metric-style wide` explicitly rather than assuming it.
11. **XRd is a container, not a hardware router.** It takes ~6 minutes for all
    36 routers to boot because of the wrapper-image stagger (`XR_BOOT_DELAY`),
    uses ~2.5 GiB RAM per XRd, and needs the `XR_RLIMIT=4096` bind-mount for
    Go-based processes (`docs/deployment.md`, `AGENTS.md`).
12. **SSH rate limit**: keep ~2 s between repeated XRd logins (this is why the
    provisioning scripts use low worker counts). IOL CE sessions close if stdin
    hits EOF immediately after a command, so scripts hold stdin open.

---

## 6. Live verification and evidence

| Artifact | What it proves |
| --- | --- |
| `labs/srv6ispcourse/configs/xrd/*.cfg` | Generated config for every XRd: IS-IS, SRv6, BGP VPNv4/RRs/VRFs, syslog TLS |
| `labs/srv6ispcourse/configs/ce/*.partial` | Generated IOL CE configs: eBGP AS, loopbacks, LANs, uplinks |
| `labs/srv6ispcourse/scripts/verify_management.sh` | 36 XRd × (password + key) = `RESULT pass=72 fail=0` |
| `labs/srv6ispcourse/scripts/verify_network.sh` | XRd mgmt pings, IS-IS neighbours, SRv6 locators, BGP VPNv4 baseline, six CE-to-CE pings |
| `docs/verification.md` | Running evidence log, including the 37-XRd gNMI→OTLP gateway |
| `docs/evidence/network-baseline.out` | Baseline IS-IS/BGP/CE ping transcript |
| `docs/evidence/mdt-gateway-all-xrd-verification.out` | 37/37 XRd gNMI subscriptions in sync, 0 errors/dropped |
| `docs/topology.md`, `docs/addressing.md`, `docs/network-design.md` | Topology, cable plan, addressing, intentional-conflict rationale |
| `docs/course/` (this directory) | Subject notes for building the course outline |

Repository generators (`python tools/parse_sites.py`, `design_topology.py`,
`build_lab.py`, `gen_docs.py`) regenerate all lab definitions; generated files
must not be hand-edited. The live lab is deployed through clab-api; see
`docs/deployment.md` and `AGENTS.md` for lifecycle rules (no `reconfigure=true`,
no concurrent lifecycle operations, XRd is provisioned post-boot by the scripts
in `labs/srv6ispcourse/scripts/`).

---

## 7. Open items for the course build (not yet in the baseline lab)

- **EVPN over SRv6 L2 lab**: current CEs are L3 routers only; an EVPN module
  needs L2 segments, ESIs, dual-homed CE switches/hosts and bridge domains —
  see note 06 for a concrete design sketch.
- **IPv6 customer VPN (VPNv6 / uDT6)**: the underlay is ready; the overlay
  needs VPNv6 VRF/BGP config and IPv6 CE addressing.
- **Latency-aware metrics / Flex-Algo**: IS-IS currently uses default metric
  10 on every link; cable-plan km/ms values exist in `data/cable-plan.csv` for
  a future metric/netem/Flex-Algo exercise.
- **MACsec, TCP-AO/BGPsec, RPKI**: discussed as production hardening ideas in
  the security-minded sections; not configured in the baseline.
- **IOS-XE gNMI**: `OSL-CORE1-XE1` (c8000v 17.10.01a) lacks `gnxi`; a 17.14+
  or cat9kv image is needed before IOS-XE can join the gNMI gateway (see
  `docs/mdt-gateway.md`).
