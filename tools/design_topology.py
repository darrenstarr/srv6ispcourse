#!/usr/bin/env python3
"""Design the nationwide backbone mesh and derive the full lab topology data.

Inputs:
  data/sites.yaml (from tools/parse_sites.py)

Outputs:
  data/topology.json        full derived topology used by tools/build_lab.py
  data/cable-plan.csv       every physical link with length / one-way latency
  data/site-distance-matrix.csv  great-circle km between all backbone sites
  docs/topology.md          generated design document (cable plan + resilience)
  docs/topology.mmd         site-level mermaid diagram

Design:
  * Backbone graph over the 18 PoP sites starts from each site's 3 nearest
    neighbours (kNN=3 by Haversine distance), then adds the shortest non-edges
    until the site graph is biconnected (no articulation point).  Removing any
    single PoP site therefore leaves the remaining 17 sites connected.
  * Each site has two routers.  Inter-site edges are balanced across the pair,
    each site pair has a local link, and every CE is dual-homed where the
    reference document says so.
  * Distances are great-circle (Haversine).  Fiber route length uses the 1.35x
    Norwegian terrain detour factor and one-way delay uses 200 km/ms, as in
    section 6 of norwegian-isp-lab-sites.md.
"""
from __future__ import annotations

import csv
import itertools
import json
import math
import pathlib
from collections import deque
from typing import Any

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
SITES_YAML = ROOT / "data" / "sites.yaml"
TOPOLOGY_JSON = ROOT / "data" / "topology.json"
CABLE_CSV = ROOT / "data" / "cable-plan.csv"
MATRIX_CSV = ROOT / "data" / "site-distance-matrix.csv"
TOPOLOGY_MD = ROOT / "docs" / "topology.md"
TOPOLOGY_MMD = ROOT / "docs" / "topology.mmd"

MGMT_NETWORK = "clab-srv6ispcourse"
MGMT_IPV4_SUBNET = "172.20.32.0/22"
MGMT_IPV6_SUBNET = "3fff:172:20:32::/64"
MGMT_GATEWAY = "172.20.32.1"
MGMT_PC = "172.20.32.250"
MGMT_SWITCH = "172.20.32.251"
BGP_AS = 65000
RR_NODES = ["OSL-CORE1-P1", "BGO-CORE1-P1", "TRD-CORE1-P1"]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def articulations(adj: dict[str, set[str]]) -> set[str]:
    """Return the set of articulation points (Tarjan, undirected graph)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    parent: dict[str, str | None] = {}
    arts: set[str] = set()
    timer = [0]

    def dfs(u: str) -> None:
        index[u] = low[u] = timer[0]
        timer[0] += 1
        children = 0
        for v in adj[u]:
            if v not in index:
                parent[v] = u
                children += 1
                dfs(v)
                low[u] = min(low[u], low[v])
                if parent.get(u) is None and children > 1:
                    arts.add(u)
                if parent.get(u) is not None and low[v] >= index[u]:
                    arts.add(u)
            elif v != parent.get(u):
                low[u] = min(low[u], index[v])

    for node in adj:
        if node not in index:
            parent[node] = None
            dfs(node)
    return arts


def connected_after_removal(adj: dict[str, set[str]], removed: str | None = None) -> bool:
    nodes = [n for n in adj if n != removed]
    if not nodes:
        return True
    seen = {nodes[0]}
    q = deque([nodes[0]])
    while q:
        u = q.popleft()
        for v in adj[u]:
            if v == removed or v in seen:
                continue
            seen.add(v)
            q.append(v)
    return len(seen) == len(nodes)


def build_backbone_graph(backbone: list[dict]) -> tuple[list[tuple[str, str]], list[dict]]:
    coords = {s["code"]: (s["latitude"], s["longitude"]) for s in backbone}

    def dist(a: str, b: str) -> float:
        return haversine_km(*coords[a], *coords[b])

    names = [s["code"] for s in backbone]
    adj: dict[str, set[str]] = {n: set() for n in names}
    edge_source: dict[frozenset[str], str] = {}

    # Step 1: each site connects to its 3 nearest neighbours.
    for a in names:
        nearest = sorted(
            (dist(a, b), b) for b in names if b != a
        )[:3]
        for d, b in nearest:
            key = frozenset((a, b))
            if key not in edge_source:
                edge_source[key] = f"kNN-3 ({d:.1f} km)"
            adj[a].add(b)
            adj[b].add(a)

    # Step 2: add shortest non-edge that reduces articulation points until none.
    while articulations(adj):
        arts = articulations(adj)
        best: tuple[float, str, str, int] | None = None
        for a, b in itertools.combinations(sorted(names), 2):
            if b in adj[a]:
                continue
            adj[a].add(b)
            adj[b].add(a)
            new_arts = articulations(adj)
            adj[a].discard(b)
            adj[b].discard(a)
            if len(new_arts) < len(arts):
                cand = (dist(a, b), a, b, len(new_arts))
                if best is None or cand < best:
                    best = cand
        if best is None:
            raise SystemExit("unable to make site graph biconnected")
        d, a, b, _ = best
        adj[a].add(b)
        adj[b].add(a)
        edge_source[frozenset((a, b))] = f"resilience ({d:.1f} km)"

    edges = []
    for key, source in edge_source.items():
        a, b = sorted(key)
        edges.append((a, b))
    edges.sort(key=lambda ab: (dist(*ab), ab))
    details = []
    for a, b in edges:
        d = dist(a, b)
        details.append(
            {
                "site_a": a,
                "site_b": b,
                "distance_km": round(d, 1),
                "fiber_km": round(d * 1.35, 1),
                "oneway_ms": round(d * 1.35 / 200.0, 3),
                "selection": edge_source[frozenset((a, b))],
            }
        )
    return edges, details


def main() -> None:
    raw = yaml.safe_load(SITES_YAML.read_text(encoding="utf-8"))
    backbone = raw["backbone_sites"]
    ce = raw["ce_sites"]

    site_by_code = {s["code"]: s for s in backbone}
    router_ids: dict[str, int] = {}
    router_site: dict[str, str] = {}
    router_slot: dict[str, int] = {}
    next_id = 1
    for s in backbone:
        for i, r in enumerate(s["routers"]):
            router_ids[r] = next_id
            router_site[r] = s["code"]
            router_slot[r] = i
            next_id += 1
    assert next_id == 37, next_id

    # Management IPs
    mgmt_ip: dict[str, str] = {}
    core_sites = [s for s in backbone if s["tier"] == "core"]
    pe_sites = [s for s in backbone if s["tier"] == "pe"]
    for base, group in ((11, core_sites), (31, pe_sites)):
        for i, s in enumerate(group):
            for j, r in enumerate(s["routers"]):
                mgmt_ip[r] = f"172.20.32.{base + 2 * i + j}"
    ce_nodes_flat: list[dict] = []
    for site in ce:
        for node in site["nodes"]:
            ce_nodes_flat.append({"node": node, "site": site})
    for i, item in enumerate(ce_nodes_flat):
        mgmt_ip[item["node"]] = f"172.20.32.{101 + i}"
    mgmt_ip["OSL-CORE1-PC"] = MGMT_PC
    mgmt_ip["OSL-CORE1-SW"] = MGMT_SWITCH
    assert len(set(mgmt_ip.values())) == len(mgmt_ip)

    # Backbone graph
    edges, edge_details = build_backbone_graph(backbone)
    coords = {s["code"]: (s["latitude"], s["longitude"]) for s in backbone}
    dist_cache = {frozenset((d["site_a"], d["site_b"])): d for d in edge_details}
    adj: dict[str, set[str]] = {s["code"]: set() for s in backbone}
    for a, b in edges:
        adj[a].add(b)
        adj[b].add(a)
    assert not articulations(adj)
    for s in backbone:
        assert connected_after_removal(adj, s["code"])
    assert connected_after_removal(adj)

    # Per-site incident edges ordered by distance then neighbour code; alternate routers
    site_edge_router: dict[tuple[str, str], str] = {}
    for s in backbone:
        code = s["code"]
        inc = sorted(
            (haversine_km(*coords[code], *coords[other]), other)
            for other in adj[code]
        )
        for idx, (_d, other) in enumerate(inc):
            router = s["routers"][idx % 2]
            site_edge_router[(code, other)] = router

    # Router records
    routers: dict[str, dict[str, Any]] = {}
    for r, rid in router_ids.items():
        site = router_site[r]
        role = "P" if site_by_code[site]["tier"] == "core" else "PE"
        routers[r] = {
            "name": r,
            "site": site,
            "role": role,
            "pair_index": router_slot[r],
            "router_id": rid,
            "mgmt_ipv4": mgmt_ip[r],
            "loopback_ipv6": f"fd00::{rid}",
            "locator": f"fd00:100:{rid}::/48",
            "locator_name": f"LOC{rid}",
            "bgp_router_id": f"10.0.255.{rid}",
            "isis_net": f"49.0001.0000.0000.{rid:04x}.00",
            "is_rr": r in RR_NODES,
            "links": [],
        }

    physical_links: list[dict[str, Any]] = []
    # Inter-site backbone links
    for d in edge_details:
        a_site, b_site = d["site_a"], d["site_b"]
        r_a = site_edge_router[(a_site, b_site)]
        r_b = site_edge_router[(b_site, a_site)]
        physical_links.append(
            {
                "link_id": f"BB-{a_site}--{b_site}",
                "type": "backbone",
                "site_a": a_site,
                "router_a": r_a,
                "site_b": b_site,
                "router_b": r_b,
                "distance_km": d["distance_km"],
                "fiber_km": d["fiber_km"],
                "oneway_ms": d["oneway_ms"],
                "selection": d["selection"],
            }
        )
    # Intra-site router-pair links
    for s in backbone:
        r1, r2 = s["routers"]
        physical_links.append(
            {
                "link_id": f"LOCAL-{s['code']}",
                "type": "intra-site",
                "site_a": s["code"],
                "router_a": r1,
                "site_b": s["code"],
                "router_b": r2,
                "distance_km": 0.0,
                "fiber_km": 0.0,
                "oneway_ms": 0.0,
                "selection": "same-site router pair patch",
            }
        )

    # CE tenants, AS numbers, addressing, homing
    # Flavor A: one tenant per campus (CUST-<prefix>), AS 65101..65109
    # Flavor B: CORP-IT, per-office AS 65201..
    # Flavor C: OT-SCADA, per-plant AS 65301..
    tenants: dict[str, dict[str, Any]] = {}
    as_by_group: dict[str, int] = {}
    # Assign tenant IDs / RTs deterministically
    campus_idx = 0
    corp_office_idx = 0
    corp_seen: dict[str, int] = {}
    ot_idx = 0
    tenant_order: list[str] = []
    for site in ce:
        if site["flavor"] == "A":
            campus_idx += 1
            prefix = site["nodes"][0][3:].rsplit("-", 1)[0]
            tname = f"CUST-{prefix}"
            tid = 100 + campus_idx
            rt = f"65000:{100 + campus_idx}"
            asn = 65100 + campus_idx
            if tname not in tenants:
                tenants[tname] = {
                    "name": tname,
                    "flavor": "A",
                    "rt": rt,
                    "tenant_num": 100 + campus_idx,
                    "ce_as": asn,
                    "ce_nodes": [],
                }
                tenant_order.append(tname)
            tenants[tname]["ce_nodes"].extend(site["nodes"])
        elif site["flavor"] == "B":
            slug = site["customer_slug"]
            if slug not in corp_seen:
                corp_office_idx += 1
                corp_seen[slug] = corp_office_idx
            tname = "CORP-IT"
            if tname not in tenants:
                tenants[tname] = {
                    "name": tname,
                    "flavor": "B",
                    "rt": "65000:201",
                    "tenant_num": 201,
                    "ce_as": None,
                    "ce_nodes": [],
                    "offices": {},
                }
                tenant_order.append(tname)
            tenants[tname]["ce_nodes"].extend(site["nodes"])
        elif site["flavor"] == "C":
            ot_idx += 1
            tname = "OT-SCADA"
            if tname not in tenants:
                tenants[tname] = {
                    "name": tname,
                    "flavor": "C",
                    "rt": "65000:202",
                    "tenant_num": 202,
                    "ce_as": None,
                    "ce_nodes": [],
                    "plants": {},
                }
                tenant_order.append(tname)
            tenants[tname]["ce_nodes"].extend(site["nodes"])

    # Per-tenant CE slot, AS, LAN, loopbacks
    ce_info: dict[str, dict[str, Any]] = {}
    # Group by tenant to assign slots in document order
    for tname in tenant_order:
        t = tenants[tname]
        if tname == "CORP-IT":
            # office slugs in order
            offices: list[str] = []
            for site in ce:
                if site["flavor"] == "B" and site["customer_slug"] not in offices:
                    offices.append(site["customer_slug"])
            for oi, office in enumerate(offices, start=1):
                t["offices"][office] = {
                    "office_index": oi,
                    "as": 65200 + oi,
                    "lan_prefix": f"10.10.{oi * 10}.0/24",
                    "ce_as": 65200 + oi,
                }
        if tname == "OT-SCADA":
            plants: list[str] = []
            for site in ce:
                if site["flavor"] == "C" and site["nodes"][0] not in plants:
                    plants.append(site["nodes"][0])
            for pi, node in enumerate(plants, start=1):
                t["plants"][node] = {
                    "plant_index": pi,
                    "as": 65300 + pi,
                    "lan_prefix": f"10.10.{pi * 10}.0/24",
                    "ce_as": 65300 + pi,
                }

    # Assign global CE slots per tenant
    tenant_slot_counter = {t: 0 for t in tenants}
    for global_idx, item in enumerate(ce_nodes_flat, start=1):
        node = item["node"]
        site = item["site"]
        if site["flavor"] == "A":
            tname = f"CUST-{site['nodes'][0][3:].rsplit('-', 1)[0]}"
            tenant_slot_counter[tname] += 1
            slot = tenant_slot_counter[tname]
            asn = tenants[tname]["ce_as"]
            lan_prefix = "10.10.10.0/24"
            lan_host = slot
            loop0 = f"10.10.0.{slot}"
            loop10 = f"10.10.10.{lan_host}"
            pairing_index = site["nodes"].index(node)
            office = None
            plant = None
        elif site["flavor"] == "B":
            tname = "CORP-IT"
            tenant_slot_counter[tname] += 1
            slot = tenant_slot_counter[tname]
            office = tenants[tname]["offices"][site["customer_slug"]]
            asn = office["as"]
            lan_prefix = office["lan_prefix"]
            lan_host = slot
            loop0 = f"10.10.0.{slot}"
            loop10 = f"10.10.{office['office_index'] * 10}.{slot}"
            pairing_index = site["nodes"].index(node)
            plant = None
        else:
            tname = "OT-SCADA"
            tenant_slot_counter[tname] += 1
            slot = tenant_slot_counter[tname]
            plant = tenants[tname]["plants"][node]
            asn = plant["as"]
            lan_prefix = plant["lan_prefix"]
            lan_host = slot
            loop0 = f"10.10.0.{slot}"
            loop10 = f"10.10.{plant['plant_index'] * 10}.{slot}"
            pairing_index = 0
            office = None

        # Every CE router gets its own private AS (65101..65131).  This keeps
        # same-site dual-homed CE pairs reachable over the VPN without needing
        # as-override/allowas-in; same-AS multihoming is a later course topic.
        asn = 65100 + global_idx

        ce_info[node] = {
            "name": node,
            "site": site["customer"],
            "flavor": site["flavor"],
            "tenant": tname,
            "tenant_num": tenants[tname]["tenant_num"],
            "rt": tenants[tname]["rt"],
            "as": asn,
            "mgmt_ipv4": mgmt_ip[node],
            "slot": slot,
            "pairing_index": pairing_index,
            "homing": site["homing"],
            "homing_model": site["homing_model"],
            "loopback0": loop0,
            "loopback10": loop10,
            "lan_prefix": lan_prefix,
            "latitude": site["latitude"],
            "longitude": site["longitude"],
            "links": [],
        }

    # Resolve CE uplinks to PE routers
    # Build link list for CEs; interface on CE: Ethernet0/1 primary, Ethernet0/2 secondary
    ce_links: list[dict[str, Any]] = []
    backbone_router_names = set(router_ids)

    def resolve(target: str, router_idx: int) -> str:
        if target in backbone_router_names:
            return target
        if target in site_by_code:
            return site_by_code[target]["routers"][router_idx]
        raise SystemExit(f"cannot resolve homing target {target!r}")

    for site in ce:
        nodes = site["nodes"]
        primary_t = site["primary"]
        secondary_t = site.get("secondary") or ""
        dual = site["homing"] == "dual"
        # Same-site explicit pair (e.g. TRD-CORE1-P1 / TRD-CORE1-P2): both CEs
        # connect to both routers; swap primary/secondary for the second CE.
        same_pair_explicit = (
            dual
            and primary_t in backbone_router_names
            and secondary_t in backbone_router_names
            and router_site[primary_t] == router_site[secondary_t]
        )
        for ce_idx, node in enumerate(nodes):
            info = ce_info[node]
            if dual:
                if same_pair_explicit:
                    if ce_idx == 0:
                        p_r, s_r = primary_t, secondary_t
                    else:
                        p_r, s_r = secondary_t, primary_t
                else:
                    p_r = resolve(primary_t, ce_idx)
                    s_r = resolve(secondary_t, ce_idx)
                # Primary link /30: 10.255.<slot>.0/30, CE .1, PE .2
                p_net = f"10.255.{info['slot']}.0/30"
                p_ce, p_pe = f"10.255.{info['slot']}.1", f"10.255.{info['slot']}.2"
                # Secondary link /30: 10.255.<slot>.4/30, CE .5, PE .6
                s_net = f"10.255.{info['slot']}.4/30"
                s_ce, s_pe = f"10.255.{info['slot']}.5", f"10.255.{info['slot']}.6"
                for role, pe_r, ce_if, net, ce_ip, pe_ip in (
                    ("primary", p_r, "Ethernet0/1", p_net, p_ce, p_pe),
                    ("secondary", s_r, "Ethernet0/2", s_net, s_ce, s_pe),
                ):
                    link = {
                        "link_id": f"ACCESS-{node}--{pe_r}-{role[0]}",
                        "type": "ce-access",
                        "site_a": router_site[pe_r],
                        "router_a": pe_r,
                        "site_b": info["site"],
                        "router_b": node,
                        "ce_interface": ce_if,
                        "ce_ip": ce_ip,
                        "pe_ip": pe_ip,
                        "subnet": net,
                        "role": role,
                        "tenant": info["tenant"],
                        "ce_as": info["as"],
                        "distance_km": 0.0,
                        "fiber_km": 0.0,
                        "oneway_ms": 0.0,
                        "selection": "CE access (customer last mile, approximate site-to-PoP)",
                    }
                    ce_links.append(link)
                    info["links"].append(
                        {
                            "role": role,
                            "pe": pe_r,
                            "ce_interface": ce_if,
                            "ce_ip": ce_ip,
                            "pe_ip": pe_ip,
                            "subnet": net,
                        }
                    )
            else:
                p_r = resolve(primary_t, 0)
                p_net = f"10.255.{info['slot']}.0/30"
                p_ce, p_pe = f"10.255.{info['slot']}.1", f"10.255.{info['slot']}.2"
                link = {
                    "link_id": f"ACCESS-{node}--{p_r}-p",
                    "type": "ce-access",
                    "site_a": router_site[p_r],
                    "router_a": p_r,
                    "site_b": info["site"],
                    "router_b": node,
                    "ce_interface": "Ethernet0/1",
                    "ce_ip": p_ce,
                    "pe_ip": p_pe,
                    "subnet": p_net,
                    "role": "primary",
                    "tenant": info["tenant"],
                    "ce_as": info["as"],
                    "distance_km": 0.0,
                    "fiber_km": 0.0,
                    "oneway_ms": 0.0,
                    "selection": "CE access (customer last mile)",
                }
                ce_links.append(link)
                info["links"].append(
                    {
                        "role": "primary",
                        "pe": p_r,
                        "ce_interface": "Ethernet0/1",
                        "ce_ip": p_ce,
                        "pe_ip": p_pe,
                        "subnet": p_net,
                    }
                )

    # Attach CE links to physical_links and router link lists
    for link in ce_links:
        physical_links.append(link)
        ce_name = link["router_b"]
        pe_name = link["router_a"]
        routers[pe_name]["links"].append(
            {
                "kind": "ce",
                "peer": ce_name,
                "role": link["role"],
                "ce_interface": link["ce_interface"],
                "pe_ip": link["pe_ip"],
                "ce_ip": link["ce_ip"],
                "subnet": link["subnet"],
                "tenant": link["tenant"],
                "ce_as": link["ce_as"],
                "ce_ip_int": link["ce_ip"],
            }
        )

    # Add backbone + intra links to router link lists
    for link in physical_links:
        if link["type"] not in ("backbone", "intra-site"):
            continue
        for side in ("a", "b"):
            r = link[f"router_{side}"]
            peer = link["router_b"] if side == "a" else link["router_a"]
            kind = "backbone" if link["type"] == "backbone" else "intra-site"
            routers[r]["links"].append(
                {
                    "kind": kind,
                    "peer": peer,
                    "peer_site": link[f"site_{'b' if side == 'a' else 'a'}"],
                    "role": "",
                    "link_id": link["link_id"],
                    "distance_km": link["distance_km"],
                    "oneway_ms": link["oneway_ms"],
                }
            )

    # Order each router's interfaces: backbone (sorted by peer site, peer),
    # intra-site, then CE links (sorted by CE name).
    ce_switch_links = [
        {
            "link_id": "SW-OSL-CORE1-SW--OSL-CORE1-PC",
            "type": "management-access",
            "site_a": "OSL-CORE1",
            "router_a": "OSL-CORE1-SW",
            "site_b": "OSL-CORE1",
            "router_b": "OSL-CORE1-PC",
            "ce_interface": "Ethernet0/1",
            "pc_interface": "eth1",
            "role": "access",
            "tenant": "",
            "distance_km": 0.0,
            "fiber_km": 0.0,
            "oneway_ms": 0.0,
            "selection": "site access switch port to jump PC",
        }
    ]
    physical_links.extend(ce_switch_links)

    max_ifaces = 0
    for rname, r in routers.items():
        def sort_key(item):
            order = {"backbone": 0, "intra-site": 1, "ce": 2}[item["kind"]]
            if item["kind"] == "backbone":
                return (order, item["peer_site"], item["peer"])
            if item["kind"] == "ce":
                return (order, item["peer"])
            return (order, item["peer"])

        r["links"].sort(key=sort_key)
        for idx, l in enumerate(r["links"]):
            l["interface"] = f"GigabitEthernet0/0/0/{idx}"
            l["endpoint"] = f"Gi0-0-0-{idx}"
        max_ifaces = max(max_ifaces, len(r["links"]))

    # Backfill interface names into physical_links
    router_iface: dict[tuple[str, str], str] = {}
    router_endpoint: dict[tuple[str, str], str] = {}
    for rname, r in routers.items():
        for l in r["links"]:
            if l["kind"] in ("backbone", "intra-site"):
                router_iface[(rname, l["link_id"])] = (
                    f"GigabitEthernet0/0/0/{int(l['interface'].rsplit('/', 1)[1])}"
                )
                router_endpoint[(rname, l["link_id"])] = l["endpoint"]
            else:
                # CE link: identify by CE name + role
                key = f"ACCESS-{l['peer']}--{rname}-{l['role'][0]}"
                router_iface[(rname, key)] = l["interface"]
                router_endpoint[(rname, key)] = l["endpoint"]

    for link in physical_links:
        if link["type"] in ("backbone", "intra-site"):
            link["interface_a"] = router_iface[(link["router_a"], link["link_id"])]
            link["endpoint_a"] = router_endpoint[(link["router_a"], link["link_id"])]
            link["interface_b"] = router_iface[(link["router_b"], link["link_id"])]
            link["endpoint_b"] = router_endpoint[(link["router_b"], link["link_id"])]
        elif link["type"] == "ce-access":
            link["interface_a"] = router_iface[(link["router_a"], link["link_id"])]
            link["endpoint_a"] = router_endpoint[(link["router_a"], link["link_id"])]
            link["interface_b"] = link["ce_interface"]
            link["endpoint_b"] = link["ce_interface"]
        elif link["type"] == "management-access":
            link["interface_a"] = "Ethernet0/1"
            link["endpoint_a"] = "Ethernet0/1"
            link["interface_b"] = "eth1"
            link["endpoint_b"] = "eth1"

    # CE ordering for docs
    ce_list = [ce_info[x["node"]] for x in ce_nodes_flat]

    # Validate interface counts
    for ce_node in ce_list:
        if len(ce_node["links"]) > 2:
            raise SystemExit(f"{ce_node['name']} has too many CE links")
    if max_ifaces > 8:
        raise SystemExit(f"router interface count exceeds 8: {max_ifaces}")

    # Write topology.json
    topology = {
        "lab": {
            "name": "srv6ispcourse",
            "mgmt_network": MGMT_NETWORK,
            "mgmt_ipv4_subnet": MGMT_IPV4_SUBNET,
            "mgmt_ipv6_subnet": MGMT_IPV6_SUBNET,
            "mgmt_gateway": MGMT_GATEWAY,
            "pc_node": "OSL-CORE1-PC",
            "pc_mgmt_ipv4": MGMT_PC,
            "switch_node": "OSL-CORE1-SW",
            "switch_mgmt_ipv4": MGMT_SWITCH,
            "bgp_as": BGP_AS,
            "route_reflectors": RR_NODES,
        },
        "sites": [
            {
                "code": s["code"],
                "tier": s["tier"],
                "routers": s["routers"],
                "latitude": s["latitude"],
                "longitude": s["longitude"],
                "address": s["address"],
                "building": s["building"],
                "region": s.get("region", ""),
                "role": s.get("role", ""),
            }
            for s in backbone
        ],
        "routers": list(routers.values()),
        "ces": ce_list,
        "tenants": list(tenants.values()),
        "links": physical_links,
        "summary": {
            "backbone_sites": len(backbone),
            "backbone_routers": len(routers),
            "ce_routers": len(ce_list),
            "ce_sites": len(ce),
            "inter_site_links": sum(1 for l in physical_links if l["type"] == "backbone"),
            "intra_site_links": sum(1 for l in physical_links if l["type"] == "intra-site"),
            "ce_access_links": sum(1 for l in physical_links if l["type"] == "ce-access"),
            "max_interfaces_per_backbone_router": max_ifaces,
            "total_fiber_km": round(
                sum(l["fiber_km"] for l in physical_links if l["type"] == "backbone"), 1
            ),
        },
    }
    TOPOLOGY_JSON.write_text(json.dumps(topology, indent=2) + "\n", encoding="utf-8", newline="\n")

    # Write cable plan CSV
    with CABLE_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(
            [
                "link_id",
                "type",
                "site_a",
                "router_a",
                "interface_a",
                "site_b",
                "router_b",
                "interface_b",
                "distance_km",
                "fiber_km",
                "oneway_ms",
                "selection",
            ]
        )
        for l in sorted(physical_links, key=lambda x: (x["type"], x["link_id"])):
            w.writerow(
                [
                    l["link_id"],
                    l["type"],
                    l["site_a"],
                    l["router_a"],
                    l.get("interface_a", ""),
                    l["site_b"],
                    l["router_b"],
                    l.get("interface_b", ""),
                    l["distance_km"],
                    l["fiber_km"],
                    l["oneway_ms"],
                    l["selection"],
                ]
            )

    # Write distance matrix
    sites_sorted = [s["code"] for s in backbone]
    with MATRIX_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["site"] + sites_sorted)
        for a in sites_sorted:
            row = [a]
            for b in sites_sorted:
                if a == b:
                    row.append("0.0")
                else:
                    row.append(
                        f"{haversine_km(*coords[a], *coords[b]):.1f}"
                    )
            w.writerow(row)

    # Mermaid site diagram
    mmd = ["flowchart LR"]
    for s in backbone:
        mmd.append(f'  {s["code"].replace("-", "_")}["{s["code"]}"]')
    for d in edge_details:
        a = d["site_a"].replace("-", "_")
        b = d["site_b"].replace("-", "_")
        mmd.append(f'  {a} ---|"{d["distance_km"]:.0f} km"| {b}')
    TOPOLOGY_MMD.write_text("\n".join(mmd) + "\n", encoding="utf-8", newline="\n")

    # Docs
    lines: list[str] = []
    lines.append("# Backbone Topology and Cable Plan\n")
    lines.append(
        "> Generated by `tools/design_topology.py` from `data/sites.yaml`. "
        "Do not edit by hand; change the generator and re-run it.\n"
    )
    s = topology["summary"]
    lines.append("## Summary\n")
    lines.append(f"- Backbone PoP sites: **{s['backbone_sites']}** (6 core P, 12 regional PE)")
    lines.append(f"- Backbone routers: **{s['backbone_routers']}** (12 P + 24 PE, XRd control-plane)")
    lines.append(f"- CE routers: **{s['ce_routers']}** across **{s['ce_sites']}** CE sites (IOS/IOL)")
    lines.append(f"- Inter-site backbone links: **{s['inter_site_links']}**")
    lines.append(f"- Intra-site router-pair links: **{s['intra_site_links']}**")
    lines.append(f"- CE access links: **{s['ce_access_links']}**")
    lines.append(f"- Inter-site fiber (1.35x terrain factor): **{s['total_fiber_km']} km**")
    lines.append(f"- Max data interfaces on one backbone router: **{s['max_interfaces_per_backbone_router']}**")
    lines.append("")
    lines.append("## Design method\n")
    lines.append(
        "1. Distances between all 18 PoP sites are great-circle Haversine distances "
        "(WGS84 coordinates from `norwegian-isp-lab-sites.md`).\n"
        "2. Initial mesh: each site connects to its **3 nearest neighbours** by "
        "as-the-bird-flies distance.\n"
        "3. Resilience augmentation: while the site graph has an articulation point, "
        "the shortest non-edge that reduces the number of articulation points is added. "
        "Two links were required: **TRD-CORE1–MQN-PE1** (366 km) and "
        "**AES-PE1–NAM-PE1** (436 km).\n"
        "4. Result: the site graph has **no articulation point** and minimum degree 3. "
        "Removing any single PoP site leaves the remaining 17 sites connected.\n"
        "5. Each site has a router pair (P1/P2 or PE1/PE2). Inter-site edges are "
        "alternated across the pair, and the pair is connected by a local link. "
        "Loss of one router or one inter-site link cannot isolate a site.\n"
        "6. Latency model: one-way delay = distance_km x 1.35 / 200 ms; fiber route "
        "length = distance_km x 1.35.\n"
    )
    lines.append("## Site graph (Mermaid)\n")
    lines.append("```mermaid")
    lines.extend(mmd)
    lines.append("```\n")
    lines.append("## Site coordinates and management addresses\n")
    lines.append("| Site | Tier | Routers (mgmt IPv4) | Latitude | Longitude | Address |")
    lines.append("| :--- | :--- | :--- | :---: | :---: | :--- |")
    for site in backbone:
        rr = ", ".join(
            f"{r} ({mgmt_ip[r]})" for r in site["routers"]
        )
        lines.append(
            f"| `{site['code']}` | {site['tier']} | {rr} | "
            f"{site['latitude']:.4f} | {site['longitude']:.4f} | {site['address']} |"
        )
    lines.append("")
    lines.append("## Inter-site cable plan (as-the-bird-flies)\n")
    lines.append(
        "| Link | Site A | Router A | Site B | Router B | Great-circle km | Fiber km | One-way ms | Selection |"
    )
    lines.append("| :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | :--- |")
    for d in sorted(edge_details, key=lambda x: x["distance_km"]):
        ida = f"``{d['site_a']}``"
        idb = f"``{d['site_b']}``"
        lines.append(
            f"| {d['site_a']}–{d['site_b']} | `{d['site_a']}` | {routers[site_edge_router[(d['site_a'], d['site_b'])]]['name']} | "
            f"`{d['site_b']}` | {routers[site_edge_router[(d['site_b'], d['site_a'])]]['name']} | "
            f"{d['distance_km']:.1f} | {d['fiber_km']:.1f} | {d['oneway_ms']:.2f} | {d['selection']} |"
        )
    lines.append("")
    lines.append("### Router-level cable endpoints\n")
    lines.append("| Link | Endpoint A | Endpoint B | km | One-way ms |")
    lines.append("| :--- | :--- | :--- | ---: | ---: |")
    for l in sorted(
        [x for x in physical_links if x["type"] == "backbone"],
        key=lambda x: x["distance_km"],
    ):
        lines.append(
            f"| {l['link_id']} | `{l['router_a']}:{l['interface_a']}` | "
            f"`{l['router_b']}:{l['interface_b']}` | {l['distance_km']:.1f} | {l['oneway_ms']:.2f} |"
        )
    lines.append("")
    lines.append("## Intra-site router-pair links\n")
    lines.append("| Site | Router 1 | Router 2 | Link |")
    lines.append("| :--- | :--- | :--- | :--- |")
    for l in [x for x in physical_links if x["type"] == "intra-site"]:
        lines.append(
            f"| `{l['site_a']}` | `{l['router_a']}:{l['interface_a']}` | "
            f"`{l['router_b']}:{l['interface_b']}` | LOCAL-{l['site_a']} |"
        )
    lines.append("")
    lines.append("## CE homing\n")
    lines.append(
        "| CE router | Flavor | Tenant | AS | Primary PE | Secondary PE | Loopback0 | LAN | Mgmt IPv4 |"
    )
    lines.append("| :--- | :---: | :--- | ---: | :--- | :--- | :--- | :--- | :--- |")
    for c in ce_list:
        prim = next((x for x in c["links"] if x["role"] == "primary"), None)
        sec = next((x for x in c["links"] if x["role"] == "secondary"), None)
        lines.append(
            f"| `{c['name']}` | {c['flavor']} | {c['tenant']} | {c['as']} | "
            f"{prim['pe'] if prim else ''} | {sec['pe'] if sec else '—'} | "
            f"{c['loopback0']}/32 | {c['lan_prefix']} | {c['mgmt_ipv4']} |"
        )
    lines.append("")
    lines.append("## Resilience check\n")
    lines.append(
        "For every backbone site, removing that site (both routers and all links) "
        "leaves the other 17 sites connected. The site graph is biconnected "
        "(0 articulation points), minimum degree 3. Router-level pairs and CE "
        "dual-homing provide the second layer of redundancy.\n"
    )
    lines.append("| Removed site | Remaining sites connected | Remaining inter-site links |")
    lines.append("| :--- | :---: | ---: |")
    total_edges = len(edges)
    for site in backbone:
        code = site["code"]
        rem_edges = sum(
            1 for a, b in edges if a != code and b != code
        )
        ok = "yes" if connected_after_removal(adj, code) else "NO"
        lines.append(
            f"| `{code}` | {ok} (17/17) | {rem_edges} of {total_edges} |"
        )
    lines.append("")
    lines.append("## All-pairs distances\n")
    lines.append(
        "The complete great-circle distance matrix (km) is in "
        "`data/site-distance-matrix.csv`; every physical link's length, fiber "
        "route length and one-way latency are in `data/cable-plan.csv`."
    )
    lines.append("")
    TOPOLOGY_MD.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    for _p in (TOPOLOGY_JSON, CABLE_CSV, MATRIX_CSV, TOPOLOGY_MMD, TOPOLOGY_MD):
        _p.write_bytes(_p.read_bytes().replace(b"\r\n", b"\n"))

    # Print summary
    print("topology written")
    print(json.dumps(topology["summary"], indent=2))
    print("RRs:", RR_NODES)
    max_r = max(routers.values(), key=lambda r: len(r["links"]))
    print(f"max interfaces: {max_r['name']} ({len(max_r['links'])})")
    print("backbone links:", len(edges))
    print("ce links:", len(ce_links))
    tc = {}
    for c in ce_list:
        tc[c["tenant"]] = tc.get(c["tenant"], 0) + 1
    print("CE per tenant:", tc)


if __name__ == "__main__":
    main()
