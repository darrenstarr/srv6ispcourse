# Network Design — Norwegian Mock ISP (srv6ispcourse)

## 1. Goals

1. Model a nationwide Norwegian ISP with real site coordinates from
   `norwegian-isp-lab-sites.md`: 6 core P PoP sites, 12 regional PE PoP sites,
   20 customer/edge sites.
2. Build a **partial mesh** from meaningful great-circle shortest paths, with enough
   redundancy that **loss of any single PoP site does not disconnect the rest**.
3. Run modern service-provider building blocks for teaching: IS-IS IPv6 underlay,
   SRv6 locators/SIDs, iBGP route reflectors, BGP VPNv4 L3VPN over SRv6, BGP customer
   edges, overlapping customer addressing isolated by VRFs.
4. Provide realistic out-of-band management via an OSL-CORE1 site switch and a
   Debian jump PC that can reach every router's management interface.

## 2. Physical / site topology

### 2.1 Backbone sites and routers

| Tier | Sites | Routers per site | Role |
| :--- | ---: | ---: | :--- |
| Core P | 6 (`OSL-CORE1`, `OSL-CORE2`, `KRS-CORE1`, `SVG-CORE1`, `BGO-CORE1`, `TRD-CORE1`) | 2 (`-P1`, `-P2`) | Core transit, RR/ASBR hubs, some PE services for local CEs |
| Regional PE | 12 (`OSL-PE1/2/3`, `HAM-PE1`, `RJU-PE1`, `BGO-PE1`, `AES-PE1`, `NAM-PE1`, `MQN-PE1`, `GLO-PE1`, `BOO-PE1`, `TOS-PE1`) | 2 (`-1`, `-2`) | Regional aggregation / customer edge attachment |

Platform: `sbezverk/xrd-control-plane:27.1.1.20I` (Cisco IOS XRd control-plane
variant, wrapped with a boot-stagger delay locally — see `deployment.md`).

All 36 backbone routers are configured uniformly as SRv6-capable BGP speakers.
Routers with customer-facing links additionally carry customer VRFs; this includes
some core P routers because several CE sites home to core sites in the reference
document.

### 2.2 Customer Edge sites

| Flavor | Tenant model | Sites | CE routers | Homing |
| :--- | :--- | ---: | ---: | :--- |
| A — Campus/hospital | One VRF per customer (`CUST-NTNU`, `CUST-STOLAV`, `CUST-UIO`, `CUST-UIB`, `CUST-UIS`, `CUST-UIA`, `CUST-NMBU`, `CUST-GJOVIK`, `CUST-UIT`) | 9 | 18 (pairs) | Dual-homed to primary/secondary PE or P router |
| B — Utility corporate VPN | Single VRF `CORP-IT` across 6 offices | 6 | 8 | Oslo/Trondheim pairs dual-homed, four regional offices single-homed |
| C — Hydropower OT/SCADA | Single VRF `OT-SCADA` across 5 plants | 5 | 5 | Single-homed (MACsec/Flex-Algo are future course modules) |

CE platform: `vrnetlab/cisco_iol:17.12.01` (IOS-XE train; used because no licensed
IOS-XE QEMU image is installed on the lab host — see README).

### 2.3 Mesh and cable plan

Algorithm (implemented in `tools/design_topology.py`):

1. Compute Haversine great-circle distances between all 18 PoP site coordinates.
2. Connect each site to its **3 nearest neighbour sites** (undirected) — initial
   36 inter-site links.
3. While the site graph has an articulation point, add the shortest non-edge that
   reduces the number of articulation points. Two links were required:
   - `TRD-CORE1` ↔ `MQN-PE1` — 366 km (alternative north–south path)
   - `AES-PE1` ↔ `NAM-PE1` — 436 km (second connection for the far-north cluster)
4. Result: **38 inter-site links**, minimum site degree 3, **0 articulation points**
   (biconnected). Removing any one of the 18 sites leaves the other 17 connected
   (`docs/topology.md` has the per-site proof table).
5. Router-level homing: each site's inter-site edges are sorted by distance and
   alternated between the two routers (`P1`/`P2` or `PE1-1`/`PE1-2`), and each site
   pair has a local patch link. Losing one router or any single inter-site link
   cannot isolate a site.
6. Cable metrics for every link: great-circle km, fiber route km = km × 1.35
   (Norwegian terrain detour), one-way propagation ms = fiber km / 200. Full tables:
   `docs/topology.md`, `data/cable-plan.csv`, `data/site-distance-matrix.csv`.

## 3. Logical design

### 3.1 Underlay

- **IS-IS** process 1, level-2-only, wide metrics, IPv6 address-family.
- All data interfaces are point-to-point IS-IS interfaces with IPv6 link-local
  addresses `fe80::<router-id>`; Loopback0 is passive.
- Each router `N` (1..36):
  - Loopback0 `fd00::N/128`
  - IS-IS NET `49.0001.0000.0000.XXXX.00` (XXXX = hex N)
  - BGP router-id `10.0.255.N`
  - SRv6 locator `fd00:100:N::/48`, name `LOCN`, `micro-segment behavior unode psp-usd`,
    enabled under IS-IS IPv6 address-family.

No global IPv4 addressing is needed on the underlay; the SRv6 locators are
reachable via IS-IS IPv6.

### 3.2 Overlay — BGP VPNv4 over SRv6

- ISP AS **65000**.
- **Route reflectors**: `OSL-CORE1-P1`, `BGO-CORE1-P1`, `TRD-CORE1-P1` (the P1 router
  at three geographically spread core sites). Each RR treats the other 33 routers as
  clients; the three RRs peer with each other as non-clients. Loss of any one RR
  site leaves two RRs for all clients.
- Every non-RR router peers with all three RRs using Loopback0 IPv6, VPNv4
  address-family with `encapsulation-type srv6` and `next-hop-self`.
- Each PE-role router with CE attachments defines:
  - global `vrf <TENANT>` import/export route-target `65000:<tenant_num>`;
  - BGP `vrf <TENANT>` with RD `<bgp-router-id>:<tenant_num>`, per-VRF SRv6 SID
    allocation (`alloc mode per-vrf`), `redistribute connected`, and eBGP neighbors
    for each attached CE.
- `vrf` names intentionally contain hyphens (`CORP-IT`, `OT-SCADA`, `CUST-NTNU`).

### 3.3 Customer edge routing

- Each CE router runs eBGP AS `651xx` (unique private AS per CE router, `65101`..`65131`)
  toward the PE address on each uplink (`10.255.<slot>.<2 or 6>`).
- CE advertises its Loopback0 `/32` and its customer LAN `/24` (Loopback10).
- Duplicate LAN prefixes between the two CEs of a campus/office pair are intentional
  multihoming; using unique per-CE AS avoids AS-loop suppression on the PE so each
  pair member can reach the other's loopback through the VPN.
- Flavor B/C tenants have several CE routers in the same VRF, giving real inter-site
  L3VPN reachability tests (e.g., Oslo HQ ↔ Alta, Kvilldal ↔ Svartisen).

## 4. Intentional conflicting addressing

The lab is offline; it deliberately uses RFC1918/ULA space everywhere and repeats
the same customer prefixes in different VRFs (`docs/addressing.md`):

- Infrastructure: unique IPv6 ULA underlay; BGP router-ids `10.0.255.N`.
- Customers: every VRF reuses `10.10.0.0/24` loopbacks, `10.10.10.0/24`…
  `10.10.60.0/24` LANs, and `10.255.x.x/30` PE-CE links. E.g., `10.10.0.1/32`
  exists in every campus VRF; `10.255.1.0/30` repeats across tenants.
- Isolation is purely via VRF/RT/RD and SRv6 L3VPN. Route leaks or missing VRFs are
  immediately visible as address conflicts — a deliberate teaching aid.

## 5. Resilience properties

- Site graph is biconnected (0 articulation points, min degree 3). Verified by the
  per-site removal table in `docs/topology.md`.
- Each site's inter-site links alternate across two routers; pair local link gives
  intra-site redundancy.
- Dual-homed CEs (all Flavor A campuses and CORP-IT Oslo/Trondheim pairs) have two
  uplinks; the primary/secondary PEs are chosen at different sites where the
  reference document specifies that (e.g., NTNU → TRD-CORE1 + HAM-PE1, UiO →
  OSL-CORE1 + OSL-PE1, UiT → TOS-PE1 + BOO-PE1).
- Three route reflectors at different core sites.
- Single-homed CEs and single-site dual-homed CEs (e.g., St. Olav's at TRD-CORE1)
  are inherently single-site customers per the reference document.

## 6. Management architecture

- Out-of-band management network: `clab-srv6ispcourse`, `172.20.32.0/22`
  (IPv6 `3fff:172:20:32::/64`), gateway `172.20.32.1`.
- Static mgmt addresses are pinned in the topology (see `docs/management.md`).
- `OSL-CORE1-SW` (Cisco IOL-L2) provides the OSL-CORE1 site access switch;
  `OSL-CORE1-PC` (Debian 12) has `eth1` plugged into `OSL-CORE1-SW` `Ethernet0/1`.
- The jump PC sits on the same management network with address `172.20.32.250`,
  SSH server, user `cave` / `Minions12345`, authorized keys for both personal keys,
  and the host's private keys mounted at `/home/cave/.ssh` (from a host-only secrets
  directory, never from Git). It is reachable from `bob` or via SSH ProxyJump.
- Device auth: username `cave` / password `Minions12345`, plus RSA key auth on all
  P/PE XRd routers (and IOL key-hash auth on all CEs + switch).
