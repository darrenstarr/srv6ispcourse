# Course Outline (Draft) — SRv6 ISP Engineering with srv6ispcourse

> **Superseded input:** the subject deep-dives that feed the next version of
> this outline are in [`docs/course/`](course/README.md): IOS-XR for IOS
> engineers, IPv6 (link-local, ULA, internet), IS-IS single topology (CLNS,
> NETs, LSPs, wide metrics, SRv6 locators), SRv6 (vs MPLS/GRE, imports and
> exports, BGP), BGP VPNv4 over SRv6 (walkthrough, RRs, dual-homing) and
> overlay independence / EVPN. `docs/course/README.md` §4 has a session-by-
> session "course spine" table to expand into the final outline.

This baseline lab is the shared starting point for a live instructor-led course.
Students watch the instructor type; every module starts from the deployed lab
`/home/cave/.clab/srv6ispcourse` and the generated configs in this repository.

## Module 0 — Lab orientation and management plane
- Tour of the topology in the containerlab web UI (71 nodes / 111 links).
- Log in from outside: `ssh -J cave@10.2.0.3 cave@172.20.32.250`, then
  `ssh OSL-CORE1-P1` / `ssh CE-NTNU-1` / `ssh OSL-CORE1-SW`.
- Explain the OSL-CORE1 access switch + Debian jump host, key vs password auth,
  out-of-band management vs production addressing.
- Exercise: run `verify_management.sh`; inspect `show version`, `show interface brief`.

## Module 1 — Physical topology, cable plan and site resilience
- Walk through `docs/topology.md` and `data/cable-plan.csv`: great-circle distances,
  1.35× terrain factor, one-way delay.
- Explain the kNN-3 mesh + two biconnectivity augmentation links; demonstrate
  removing a PoP site from the site graph and proving the remaining 17 stay connected.
- Exercise: pick a site, list its two routers, all incident links, and why each
  CE at that site survives loss of one router or link.

## Module 2 — Underlay with IS-IS (IPv6, SRv6 locators)
- Inspect IS-IS configs on P/PE routers; verify neighbours on all 36 routers.
- Explain link-local P2P, NET/system-id scheme, wide metrics, passive loopback.
- Exercise: trace shortest IS-IS paths between OSL-CORE1 and TOS-PE1; break a link
  (shut an interface) and observe reconvergence.

## Module 3 — SRv6 fundamentals
- Locator design `fd00:100:N::/48`, locator status, End/uN behavior, SID allocation.
- Inspect `show segment-routing srv6 locator`, `show isis segment-routing srv6`,
  SRv6 SIDs for customer VRFs.
- Exercise: decode customer SIDs and verify reachability across the core.

## Module 4 — BGP VPNv4 over SRv6 and route reflectors
- Explain three RRs (`OSL-CORE1-P1`, `BGO-CORE1-P1`, `TRD-CORE1-P1`) and client sessions.
- Inspect VPNv4 sessions, VRFs, RT/RD, per-VRF SID allocation.
- Exercise: trace `show route vrf CORP-IT ipv4 unicast` on different PEs; explain
  how the same RT imports routes across the SRv6 fabric.

## Module 5 — Customer edges and overlapping addressing
- Tenants: 9 campus VRFs, `CORP-IT`, `OT-SCADA`; intentionally conflicting
  `10.10.x.x` and `10.255.x.x` blocks isolated by VRFs.
- CE eBGP, unique private AS per CE, dual-homed homing (primary/secondary), LAN
  and loopback advertisement.
- Exercise: ping Oslo HQ ↔ Alta and Kvilldal ↔ Svartisen from CE consoles; prove
  two different tenants both use `10.10.10.0/24` and remain isolated.

## Module 6 — Resilience and outage simulation
- Withdraw a router/site (stop containers or shut links) and measure:
  - IS-IS/BGP convergence and traffic failover for dual-homed CEs;
  - RR behaviour when one RR site is down (other two RRs still reflect);
  - route targets/VRFs remain intact.
- Exercise: predict and verify paths before/after failing a core site.
- Optional: apply `tc netem` delays from the cable plan to make latency realistic.

## Module 7 — Advanced service-provider topics (future labs)
- IPv6 customer VPNs (VPNv6) and dual-stack CE sites.
- EVPN over SRv6, anycast gateway, multi-homing.
- SRv6 Flex-Algo and low-latency OT/SCADA paths for hydropower sites.
- MACsec hop-by-hop for hydropower endpoints.
- Same-AS CE dual-homing with `as-override`/`allowas-in` vs unique AS per CE.
- Operations at scale: 200-router variants, measurement of XRd CPU/RAM, boot
  stagger, monitoring and automation.

## Suggested lab hygiene for class
- Instructor keeps the full 69-node lab deployed on `bob`; students use the jump PC
  or their own SSH sessions through it.
- Save/restore snapshots or redeploy from this repo between modules (destroy +
  deploy via clab-api, ~6 min).
