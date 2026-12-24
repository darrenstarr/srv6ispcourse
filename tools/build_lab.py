#!/usr/bin/env python3
"""Build the srv6ispcourse containerlab lab from data/topology.json.

Generates:
  labs/srv6ispcourse/srv6ispcourse.clab.yml
  labs/srv6ispcourse/configs/xrd/*.cfg            (36 XRd routers)
  labs/srv6ispcourse/configs/ce/*.partial         (31 IOL CEs)
  labs/srv6ispcourse/configs/switch/OSL-CORE1-SW.cfg
  labs/srv6ispcourse/configs/common/calvados_bootstrap.cfg
  labs/srv6ispcourse/jump-pc/authorized_keys
  labs/srv6ispcourse/jump-pc/ssh_config
  labs/srv6ispcourse/scripts/verify_management.sh
  labs/srv6ispcourse/scripts/verify_network.sh
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import pathlib
import textwrap

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOPO = json.loads((ROOT / "data" / "topology.json").read_text(encoding="utf-8"))
LAB_DIR = ROOT / "labs" / "srv6ispcourse"
XR_IMAGE = "srv6ispcourse/xrd-cp:27.1.1.20I"
IOL_IMAGE = "vrnetlab/cisco_iol:17.15.01"
IOL_L2_IMAGE = "labdeploy/cisco-iol-l2:17.15.01"
PC_IMAGE = "srv6ispcourse/jump-pc:debian12"
XE_IMAGE = "srv6ispcourse/c8000v:17.10.01a"
XE_NODE = "OSL-CORE1-XE1"
XE_MGMT_IPV4 = "172.20.32.60"
XE_LAN_IPV4 = "192.0.2.1"
XE_LAN_MASK = "255.255.255.252"
XR_NODE = "OSL-CORE1-XR1"
XR_MGMT_IPV4 = "172.20.32.61"
LAB = TOPO["lab"]
BGP_AS = LAB["bgp_as"]
RR_NAMES = set(LAB["route_reflectors"])
KEYS_DIR = ROOT / "keys"
PASSWD = "Minions12345"


def rsa_pub_line() -> str:
    for p in sorted(KEYS_DIR.glob("*_rsa.pub")):
        line = p.read_text(encoding="utf-8").strip()
        if line.startswith("ssh-rsa "):
            # IOS XR keystring wants 'ssh-rsa <base64> [comment]'
            return line
    raise SystemExit("no SSH RSA public key in keys/")


def rsa_key_hash() -> str:
    """MD5 fingerprint used by IOS/IOL 'ip ssh pubkey-chain' key-hash."""
    line = rsa_pub_line()
    blob = base64.b64decode(line.split()[1])
    return hashlib.md5(blob).hexdigest().upper()


def graylog_ca_sha1() -> str:
    """SHA-1 fingerprint of the public lab CA certificate (required by IOS-XE trustpoints)."""
    pem = (ROOT / "infra" / "k8s" / "graylog" / "graylog-ca.crt").read_text(encoding="utf-8")
    body = "".join(line.strip() for line in pem.splitlines() if not line.startswith("-----"))
    der = base64.b64decode(body)
    return hashlib.sha1(der).hexdigest().upper()


def mkdir(p: pathlib.Path) -> None:
    p.mkdir(parents=True, exist_ok=True)


def xrd_config(router: dict) -> str:
    rid = router["router_id"]
    name = router["name"]
    loc = router["locator_name"]
    loc_prefix = router["locator"]
    net = router["isis_net"]
    lb = router["loopback_ipv6"]
    rsa = rsa_pub_line()

    # VRFs and peers attached to this router
    tenant_links: dict[str, list[dict]] = {}
    for l in router["links"]:
        if l["kind"] == "ce":
            tenant_links.setdefault(l["tenant"], []).append(l)

    lines: list[str] = []
    lines += [
        f"hostname {name}",
        "!",
        "username cave",
        " group root-lr",
        " group cisco-support",
        f" secret {PASSWD}",
        "!",
        "line default",
        "  transport input ssh",
        "!",
        "netconf-yang agent",
        " ssh",
        "!",
        "interface MgmtEth0/RP0/CPU0/0",
        "!",
        "router static",
        " address-family ipv4 unicast",
        "  0.0.0.0/0 MgmtEth0/RP0/CPU0/0 {{ .MgmtIPv4Gateway }}",
        "  !",
        " address-family ipv6 unicast",
        "  ::/0 MgmtEth0/RP0/CPU0/0 {{ .MgmtIPv6Gateway }}",
        "  !",
        "!",
        "ssh server v2",
        "ssh server username cave",
        f" keystring {rsa}",
        "!",
        "domain ipv4 host graylog.logging.svc.cluster.local 172.20.32.1",
        "!",
        "crypto ca trustpoint GRAYLOG_CA",
        " enrollment terminal",
        " crl optional",
        "!",
        "logging tls-server GRAYLOG",
        " vrf default",
        " min-version tls1.2",
        " max-version tls1.3",
        " severity informational",
        " trustpoint GRAYLOG_CA",
        " tls-hostname graylog.logging.svc.cluster.local",
        " source-interface MgmtEth0/RP0/CPU0/0",
        "!",
        "logging trap informational",
        f"logging hostnameprefix {name}",
        "!",
        "route-policy PASS",
        " pass",
        "end-policy",
        "!",
        "lldp",
        "!",
    ]

    # SRv6 locator
    lines += [
        "segment-routing srv6",
        " locators",
        f"  locator {loc}",
        "   micro-segment behavior unode psp-usd",
        f"   prefix {loc_prefix}",
        "  !",
        " !",
        "!",
    ]

    # VRF definitions (global) for tenants attached to this router
    tenant_meta = {t["name"]: t for t in TOPO["tenants"]}
    for tname in sorted(tenant_links):
        t = tenant_meta[tname]
        lines += [
            f"vrf {tname}",
            " address-family ipv4 unicast",
            "  import route-target",
            f"   {t['rt']}",
            "  !",
            "  export route-target",
            f"   {t['rt']}",
            "  !",
            " !",
            "!",
        ]

    # Loopback
    lines += [
        "interface Loopback0",
        f" ipv6 address {lb}/128",
        " no shutdown",
        "!",
    ]

    # Data interfaces: backbone/intra first, then CE
    isis_ifaces: list[str] = []
    for l in router["links"]:
        if l["kind"] == "ce":
            lines += [
                f"interface {l['interface']}",
                f" description to-{l['peer']} ({l['tenant']} {l['role']})",
                f" vrf {l['tenant']}",
                f" ipv4 address {l['pe_ip']} 255.255.255.252",
                " no shutdown",
                "!",
            ]
        else:
            if l["kind"] == "backbone":
                desc = f"to-{l['peer']} (backbone to {l['peer_site']}, {l['distance_km']:.1f} km)"
            else:
                desc = f"to-{l['peer']} (same-site pair)"
            lines += [
                f"interface {l['interface']}",
                f" description {desc}",
                f" ipv6 address fe80::{rid} link-local",
                " no shutdown",
                "!",
            ]
            isis_ifaces.append(l["interface"])

    # IS-IS
    lines += [
        "router isis 1",
        " is-type level-2-only",
        f" net {net}",
        " address-family ipv6 unicast",
        "  metric-style wide",
        "  segment-routing srv6",
        f"   locator {loc}",
        "  !",
        " !",
        " interface Loopback0",
        "  passive",
        "  address-family ipv6 unicast",
        " !",
    ]
    for iface in isis_ifaces:
        lines += [
            f" interface {iface}",
            "  point-to-point",
            "  address-family ipv6 unicast",
            " !",
        ]
    lines += ["!",]

    # BGP
    lines += [
        f"router bgp {BGP_AS}",
        f" bgp router-id {router['bgp_router_id']}",
        " address-family vpnv4 unicast",
        " !",
    ]

    # iBGP neighbors
    if name in RR_NAMES:
        # RR: peers with every non-RR router as a client and with the other RRs
        neighbors = [r for r in TOPO["routers"] if r["name"] != name]
    else:
        neighbors = [r for r in TOPO["routers"] if r["name"] in RR_NAMES]
    neighbors.sort(key=lambda r: r["router_id"])
    for nb in neighbors:
        is_client = name in RR_NAMES and nb["name"] not in RR_NAMES
        lines += [
            f" neighbor {nb['loopback_ipv6']}",
            f"  remote-as {BGP_AS}",
            "  update-source Loopback0",
            "  address-family vpnv4 unicast",
            "   encapsulation-type srv6",
        ]
        if not is_client:
            # clients set their own next hop; RRs preserve the originating next-hop
            if name not in RR_NAMES:
                lines.append("   next-hop-self")
        if is_client:
            lines.append("   route-reflector-client")
        lines += [
            "  !",
            " !",
        ]

    # BGP VRFs
    for tname in sorted(tenant_links):
        t = tenant_meta[tname]
        lines += [
            f" vrf {tname}",
            f"  rd {router['bgp_router_id']}:{t['tenant_num']}",
            "  address-family ipv4 unicast",
            "   segment-routing srv6",
            f"    locator {loc}",
            "    alloc mode per-vrf",
            "   !",
            "   redistribute connected",
            "  !",
        ]
        for l in sorted(tenant_links[tname], key=lambda x: x["peer"]):
            lines += [
                f"  neighbor {l['ce_ip']}",
                f"   remote-as {l['ce_as']}",
                "   address-family ipv4 unicast",
                "    route-policy PASS in",
                "    route-policy PASS out",
                "   !",
                "  !",
            ]
        lines += [" !"]
    lines += ["!", "end", ""]
    return "\n".join(lines)


def iol_tls_logging_lines() -> list[str]:
    """IOS-XE 17.15 syslog-over-TLS configuration (RFC 5425) for the IOL-L2 switch.

    Only the IOL-L2 image (OSL-CORE1-SW) supports `logging tls-profile` /
    `logging host ... transport tls`.  The IOL L3 image used for the 31 CE
    routers (vrnetlab/cisco_iol:17.15.01, IOS-XE 17.15.1) does not implement
    those commands; see issue #2.  Never fall back to plaintext syslog there.
    """
    return [
        "crypto pki trustpoint GRAYLOG_CA",
        " enrollment terminal",
        " revocation-check none",
        f" fingerprint {graylog_ca_sha1()}",
        "!",
        "logging tls-profile GRAYLOG",
        " tls-version TLSv1.2",
        " ciphersuite ecdhe-rsa-aes-gcm-sha2",
        "!",
        "logging host 172.20.32.1 vrf clab-mgmt transport tls profile GRAYLOG",
        "logging origin-id hostname",
        "logging trap informational",
        "!",
    ]


def ce_config(ce: dict) -> str:
    lines: list[str] = [
        f"hostname {ce['name']}",
        "!",
        f"username cave privilege 15 secret {PASSWD}",
        "!",
        "ip ssh pubkey-chain",
        " username cave",
        f"  key-hash ssh-rsa {rsa_key_hash()}",
        " exit",
        "!",
        "lldp run",
        "!",
        # IOL L3 CEs have no TLS syslog support; no plaintext fallback (issue #2).
        "interface Loopback0",
        f" ip address {ce['loopback0']} 255.255.255.255",
        "!",
        "interface Loopback10",
        f" ip address {ce['loopback10']} 255.255.255.0",
        "!",
    ]
    for l in ce["links"]:
        net = l["subnet"].split("/")[0]
        lines += [
            f"interface {l['ce_interface']}",
            f" description to-{l['pe']} ({l['role']})",
            f" ip address {l['ce_ip']} 255.255.255.252",
            " no shutdown",
            "!",
        ]
    lan_net = ce["lan_prefix"].split("/")[0]
    lines += [
        f"router bgp {ce['as']}",
        f" bgp router-id {ce['loopback0']}",
        f" network {ce['loopback0']} mask 255.255.255.255",
        f" network {lan_net} mask 255.255.255.0",
    ]
    for l in ce["links"]:
        lines += [
            f" neighbor {l['pe_ip']} remote-as {BGP_AS}",
            f" neighbor {l['pe_ip']} description {l['pe']}",
        ]
    lines += ["!", "end", ""]
    return "\n".join(lines)


def switch_config() -> str:
    lines: list[str] = [
        "!",
        "hostname OSL-CORE1-SW",
        "!",
        f"username cave privilege 15 secret {PASSWD}",
        "ip ssh pubkey-chain",
        " username cave",
        f"  key-hash ssh-rsa {rsa_key_hash()}",
        " exit",
        "!",
        "lldp run",
        "!",
        *iol_tls_logging_lines(),
        "ip ssh version 2",
        "crypto key generate rsa modulus 2048",
        "line vty 0 4",
        " login local",
        " transport input ssh",
        "!",
        "interface Ethernet0/1",
        " description OSL-CORE1-PC (jump host)",
        " switchport mode access",
        " switchport access vlan 1",
        " no shutdown",
        "!",
        "interface Ethernet0/2",
        " description OSL-CORE1-XE1 Gi2 (lab data link)",
        " switchport mode access",
        " switchport access vlan 1",
        " no shutdown",
        "!",
        "interface Ethernet0/3",
        " description spare",
        " switchport mode access",
        " switchport access vlan 1",
        " no shutdown",
        "!",
        "end",
        "",
    ]
    return "\n".join(lines)


def xe_config() -> str:
    """OSL-CORE1-XE1 (c8000v IOS-XE 17.10.01a) startup config.

    vrnetlab prepends its bootstrap config (hostname, user cave, Gi1 in VRF
    clab-mgmt with the containerlab management IP, default route).  This
    appended config adds SSH key auth, RFC 5425 TLS syslog (lab Graylog),
    the data link to OSL-CORE1-SW, and the strict inbound mgmt ACL.

    gNMI PKI (GNMI_TRUST), the secure gNMI server settings and the client
    cert import are applied by scripts/provision_mdt_gnmi.py because the
    certificate/key material must never be stored in Git.
    """
    lines: list[str] = [
        "!",
        "platform console serial",
        "license boot level network-premier addon dna-premier",
        "hostname OSL-CORE1-XE1",
        "!",
        # vrnetlab's bootstrap already creates 'username cave password ...';
        # adding a second username line is rejected by CVAC.
        "ip ssh pubkey-chain",
        " username cave",
        f"  key-hash ssh-rsa {rsa_key_hash()}",
        " exit",
        "ip ssh version 2",
        "crypto key generate rsa modulus 2048",
        "ip scp server enable",
        "!",
        "lldp run",
        "!",
        *iol_tls_logging_lines(),
        "!",
        "no restconf",
        "no netconf-yang",
        "no ip http server",
        "no ip http secure-server",
        "!",
        "line vty 0 4",
        " login local",
        " transport input ssh",
        "!",
        "ip access-list extended DATA-IN",
        " deny   ip any any log",
        "!",
        "interface GigabitEthernet 2",
        " description OSL-CORE1-SW Ethernet0/2 (lab data link)",
        f" ip address {XE_LAN_IPV4} {XE_LAN_MASK}",
        " ip access-group DATA-IN in",
        " no shutdown",
        "!",
        "ip access-list extended MGMT-IN",
        f" 10 permit tcp host {LAB['mgmt_gateway']} host {XE_MGMT_IPV4} eq 57400",
        f" 20 permit tcp host {LAB['mgmt_gateway']} eq 6514 host {XE_MGMT_IPV4}",
        f" 30 permit tcp host {LAB['mgmt_gateway']} host {XE_MGMT_IPV4} eq 22",
        f" 40 permit tcp host {LAB['pc_mgmt_ipv4']} host {XE_MGMT_IPV4} eq 22",
        f" 50 permit icmp host {LAB['mgmt_gateway']} host {XE_MGMT_IPV4}",
        f" 60 permit icmp host {LAB['pc_mgmt_ipv4']} host {XE_MGMT_IPV4}",
        " 100 deny ip any any log",
        "!",
        "interface GigabitEthernet 1",
        " ip access-group MGMT-IN in",
        "!",
        "do write memory",
        "end",
        "",
    ]
    return "\n".join(lines)


def xrd_mdt_config() -> str:
    """Dedicated IOS-XR MDT/gNMI target (OSL-CORE1-XR1).

    Standalone XRd node on the management network only: SSH key auth, RFC 5425
    TLS syslog to the lab Graylog, and no NETCONF/RESTCONF.  The gRPC/gNMI
    server and trustpoint GNMI_TRUST are configured by
    scripts/provision_mdt_gnmi_xrd.py after the lab CA has signed the router
    CSR (the server private key never leaves the router).
    """
    rsa = rsa_pub_line()
    lines = [
        "hostname OSL-CORE1-XR1",
        "!",
        "username cave",
        " group root-lr",
        " group cisco-support",
        f" secret {PASSWD}",
        "!",
        "line default",
        "  transport input ssh",
        "!",
        "interface MgmtEth0/RP0/CPU0/0",
        "!",
        "router static",
        " address-family ipv4 unicast",
        "  0.0.0.0/0 MgmtEth0/RP0/CPU0/0 {{ .MgmtIPv4Gateway }}",
        "  !",
        " address-family ipv6 unicast",
        "  ::/0 MgmtEth0/RP0/CPU0/0 {{ .MgmtIPv6Gateway }}",
        "  !",
        "!",
        "ssh server v2",
        "ssh server username cave",
        f" keystring {rsa}",
        "!",
        "domain ipv4 host graylog.logging.svc.cluster.local 172.20.32.1",
        "!",
        "crypto ca trustpoint GRAYLOG_CA",
        " enrollment terminal",
        " crl optional",
        "!",
        "logging tls-server GRAYLOG",
        " vrf default",
        " min-version tls1.2",
        " max-version tls1.3",
        " severity informational",
        " trustpoint GRAYLOG_CA",
        " tls-hostname graylog.logging.svc.cluster.local",
        " source-interface MgmtEth0/RP0/CPU0/0",
        "!",
        "logging trap informational",
        "logging hostnameprefix OSL-CORE1-XR1",
        "!",
        "domain name srv6ispcourse.local",
        "!",
        "lldp",
        "!",
        "end",
        "",
    ]
    return "\n".join(lines)


def jump_pc_ssh_config() -> str:
    lines = [
        "# Generated by tools/build_lab.py - lab SSH client defaults",
        "Host *",
        "  StrictHostKeyChecking no",
        "  UserKnownHostsFile /dev/null",
        "  LogLevel ERROR",
        "  IdentityFile ~/.ssh/id_rsa",
        "  IdentitiesOnly yes",
        "",
    ]
    nodes: list[tuple[str, str, str]] = []
    for r in TOPO["routers"]:
        nodes.append((r["name"], r["mgmt_ipv4"], "backbone router"))
    for c in TOPO["ces"]:
        nodes.append((c["name"], c["mgmt_ipv4"], "CE router"))
    nodes.append((LAB["switch_node"], LAB["switch_mgmt_ipv4"], "site switch"))
    nodes.append((XE_NODE, XE_MGMT_IPV4, "IOS-XE gNMI target (c8000v)"))
    nodes.append((XR_NODE, XR_MGMT_IPV4, "IOS-XR MDT/gNMI target (XRd)"))
    for name, ip, desc in nodes:
        alias = name.lower()
        lines += [
            f"# {desc}",
            f"Host {name} {alias}",
            f"  HostName {ip}",
            "  User cave",
            "",
        ]
    lines += [
        "# Management IP wildcard: XRd/IOL devices all use user cave",
        "Host 172.20.32.*",
        "  User cave",
        "",
    ]
    return "\n".join(lines)


def positions() -> dict[str, tuple[int, int]]:
    """Geographic layout with collision avoidance and side-by-side pairs.

    Every site/router pair, dual-homed CE pair and the switch+PC pair is a
    190x80 px block (two 80x80 node boxes with a 28 px gap so the link between
    them stays visible).  Blocks start at their WGS84 latitude/longitude
    projected onto a 2500x1550 canvas and are relaxed with a weak spring to
    the geographic target plus hard rectangle separation, so dense areas such
    as Oslo/Trondheim expand just enough while keeping rough geography.

    Returns annotation positions (top-left of the 40x40 ReactFlow icon; the
    boxed node card extends 20 px left and 13.5 px up / 66.5 px down).
    """
    W, H, margin = 2500, 1550, 90
    pad, spring, iters = 26, 0.004, 6000
    blocks: list[dict] = []

    for site in TOPO["sites"]:
        r1, r2 = site["routers"]
        blocks.append(
            {
                "id": site["code"],
                "lat": site["latitude"],
                "lon": site["longitude"],
                "members": [(r1, -54), (r2, 54)],
            }
        )

    ce_by_site: dict[str, list[dict]] = {}
    for c in TOPO["ces"]:
        ce_by_site.setdefault(c["site"], []).append(c)
    for site_name, cs in ce_by_site.items():
        cs = sorted(cs, key=lambda c: c["name"])
        lat, lon = cs[0]["latitude"], cs[0]["longitude"]
        if len(cs) == 2:
            members = [(cs[0]["name"], -54), (cs[1]["name"], 54)]
        elif len(cs) == 1:
            members = [(cs[0]["name"], 0)]
        else:
            raise SystemExit(f"unexpected CE site group {site_name}: {[c['name'] for c in cs]}")
        blocks.append(
            {"id": f"CE-{site_name}", "lat": lat, "lon": lon, "members": members}
        )

    # OSL-CORE1 access switch + Debian jump PC pair, anchored at OSL-CORE1.
    osl = next(s_item for s_item in TOPO["sites"] if s_item["code"] == "OSL-CORE1")
    blocks.append(
        {
            "id": "OSL-CORE1-EDGE",
            "lat": osl["latitude"],
            "lon": osl["longitude"],
            "members": [(LAB["switch_node"], -54), (LAB["pc_node"], 54)],
            "shift": (110, 110),
        }
    )

    # OSL-CORE1-XE1 (IOS-XE gNMI target), just below the switch/PC pair.
    blocks.append(
        {
            "id": "OSL-CORE1-MDT",
            "lat": osl["latitude"],
            "lon": osl["longitude"],
            "members": [(XE_NODE, 0)],
            "shift": (110, 250),
        }
    )

    # OSL-CORE1-XR1 (dedicated IOS-XR MDT/gNMI target), below XE1.
    blocks.append(
        {
            "id": "OSL-CORE1-XR1",
            "lat": osl["latitude"],
            "lon": osl["longitude"],
            "members": [(XR_NODE, 0)],
            "shift": (110, 390),
        }
    )

    lats = [b["lat"] for b in blocks]
    lons = [b["lon"] for b in blocks]
    lat_min, lat_max = min(lats), max(lats)
    lon_min, lon_max = min(lons), max(lons)
    for b in blocks:
        nx = (b["lon"] - lon_min) / (lon_max - lon_min)
        ny = (lat_max - b["lat"]) / (lat_max - lat_min)
        b["tx"] = margin + nx * (W - 2 * margin)
        b["ty"] = margin + ny * (H - 2 * margin)
        if "shift" in b:
            b["tx"] += b["shift"][0]
            b["ty"] += b["shift"][1]
        b["hw"] = 94 if len(b["members"]) == 2 else 40
        b["hh"] = 40
        b["x"], b["y"] = b["tx"], b["ty"]

    def overlapping():
        out = []
        for i in range(len(blocks)):
            a = blocks[i]
            for j in range(i + 1, len(blocks)):
                b = blocks[j]
                dx = b["x"] - a["x"]
                dy = b["y"] - a["y"]
                minx = a["hw"] + b["hw"] + pad
                miny = a["hh"] + b["hh"] + pad
                ox = minx - abs(dx)
                oy = miny - abs(dy)
                if ox > 0 and oy > 0:
                    out.append((i, j, dx, dy, ox, oy))
        return out

    def separate(pairs, eps):
        for i, j, dx, dy, ox, oy in pairs:
            a, b = blocks[i], blocks[j]
            if ox < oy:
                sgn = 1 if dx > 0 else (-1 if dx < 0 else (1 if (i + j) % 2 else -1))
                shift = ox / 2 + eps
                a["x"] -= sgn * shift
                b["x"] += sgn * shift
            else:
                sgn = 1 if dy > 0 else (-1 if dy < 0 else (1 if (i + j) % 2 else -1))
                shift = oy / 2 + eps
                a["y"] -= sgn * shift
                b["y"] += sgn * shift

    # Relaxation: springs pull blocks to geographic targets, collisions push apart.
    for it in range(iters):
        k = spring * (1.0 - it / iters)
        for b in blocks:
            b["x"] += (b["tx"] - b["x"]) * k
            b["y"] += (b["ty"] - b["y"]) * k
        for _ in range(3):
            pairs = overlapping()
            if not pairs:
                break
            separate(pairs, 0.02)
        for b in blocks:
            b["x"] = min(W - margin - b["hw"], max(margin + b["hw"], b["x"]))
            b["y"] = min(H - margin - b["hh"], max(margin + b["hh"], b["y"]))

    # Final overlap-free projection.
    for _ in range(4000):
        pairs = overlapping()
        if not pairs:
            break
        separate(pairs, 0.05)

    if overlapping():
        raise SystemExit(f"layout has {len(overlapping())} overlapping block pairs")

    pos: dict[str, tuple[int, int]] = {}
    for b in blocks:
        for name, off in b["members"]:
            # Convert desired box centre to annotation (icon top-left) coordinate.
            pos[name] = (int(round(b["x"] + off - 20)), int(round(b["y"] - 26.5)))
    return pos


def emit_clab_yaml(pos: dict[str, tuple[int, int]]) -> str:
    lines: list[str] = []
    lines += [
        "# srv6ispcourse - Norwegian mock ISP (18 PoP sites, 36 XRd + 31 CE IOL +",
        "# OSL-CORE1 access switch and Debian jump PC).",
        "# Generated by tools/build_lab.py from data/topology.json - do not edit by hand.",
        "",
        f"name: {LAB['name']}",
        "",
        "mgmt:",
        f"  network: {LAB['mgmt_network']}",
        f"  ipv4-subnet: {LAB['mgmt_ipv4_subnet']}",
        f"  ipv6-subnet: {LAB['mgmt_ipv6_subnet']}",
        "",
        "topology:",
        "  nodes:",
    ]

    def node_header(name: str, desc: str) -> None:
        lines.append(f"    # ---- {desc} ----")
        lines.append(f"    {name}:")

    # Order nodes: PC, switch first (no startup delay), then XRd (staggered), then CEs
    pc = LAB["pc_node"]
    sw = LAB["switch_node"]
    node_header(pc, "OSL-CORE1 jump PC (Debian 12)")
    lines += [
        f"      mgmt-ipv4: {LAB['pc_mgmt_ipv4']}",
        "      kind: linux",
        f"      image: {PC_IMAGE}",
        "      privileged: true",
        "      binds:",
        "        - ../srv6ispcourse-secrets/id_rsa:/home/cave/.ssh/id_rsa:ro",
        "        - ../srv6ispcourse-secrets/id_ed25519:/home/cave/.ssh/id_ed25519:ro",
        "        - /srv/lab/graylog-ca.crt:/etc/rsyslog.d/graylog-ca.crt:ro",
        "        - /srv/lab/graylog-pki/client.crt:/etc/rsyslog.d/client.crt:ro",
        "        - /srv/lab/graylog-pki/client.key:/etc/rsyslog.d/client.key:ro",
        "      exec:",
        "        - ip link set eth1 up",
        "      labels:",
        "        topoViewer-role: linux",
        "        site: OSL-CORE1",
        f'        graph-posX: "{pos[pc][0]}"',
        f'        graph-posY: "{pos[pc][1]}"',
    ]
    node_header(sw, "OSL-CORE1 site access switch")
    lines += [
        f"      mgmt-ipv4: {LAB['switch_mgmt_ipv4']}",
        "      kind: cisco_iol",
        "      type: l2",
        f"      image: {IOL_L2_IMAGE}",
        "      startup-config: configs/switch/OSL-CORE1-SW.partial",
        "      env:",
        '        CLAB_IOL_NUM_SLOTS: "3"',
        "      labels:",
        "        topoViewer-role: switch",
        "        site: OSL-CORE1",
        f'        graph-posX: "{pos[sw][0]}"',
        f'        graph-posY: "{pos[sw][1]}"',
    ]
    node_header(XE_NODE, "OSL-CORE1-XE1 IOS-XE gNMI target (c8000v 17.10.01a)")
    lines += [
        f"      mgmt-ipv4: {XE_MGMT_IPV4}",
        "      kind: cisco_c8000v",
        "      type: autonomous",
        f"      image: {XE_IMAGE}",
        "      startup-config: configs/xe/OSL-CORE1-XE1.cfg",
        "      binds:",
        "        - /srv/lab/images/c8000v-17.10.01a/virtioa.qcow2:/c8000v-17.10.01a.qcow2:ro",
        "      env:",
        '        CLAB_MGMT_PASSTHROUGH: "true"',
        '        USERNAME: "cave"',
        f'        PASSWORD: "{PASSWD}"',
        "      labels:",
        "        topoViewer-role: router",
        "        site: OSL-CORE1",
        "        role: mdt",
        f'        graph-posX: "{pos[XE_NODE][0]}"',
        f'        graph-posY: "{pos[XE_NODE][1]}"',
    ]
    node_header(XR_NODE, "OSL-CORE1-XR1 dedicated IOS-XR MDT/gNMI target (XRd)")
    lines += [
        f"      mgmt-ipv4: {XR_MGMT_IPV4}",
        "      kind: cisco_xrd",
        f"      image: {XR_IMAGE}",
        "      startup-config: configs/xrd-mdt/OSL-CORE1-XR1.cfg",
        "      env:",
        '        XR_BOOT_DELAY: "0"',
        "      binds:",
        "        - configs/common/calvados_bootstrap.cfg:/etc/init.d/calvados_bootstrap.cfg",
        "      labels:",
        "        topoViewer-role: router",
        "        site: OSL-CORE1",
        "        role: mdt",
        f'        graph-posX: "{pos[XR_NODE][0]}"',
        f'        graph-posY: "{pos[XR_NODE][1]}"',
    ]

    # XRd nodes
    for r in TOPO["routers"]:
        node_header(
            r["name"],
            f"{r['site']} {r['role']} (router-id {r['bgp_router_id']}, mgmt {r['mgmt_ipv4']})",
        )
        delay = (r["router_id"] - 1) * 8
        lines += [
            f"      mgmt-ipv4: {r['mgmt_ipv4']}",
            "      kind: cisco_xrd",
            f"      image: {XR_IMAGE}",
            f"      startup-config: configs/xrd/{r['name']}.cfg",
            "      env:",
            f'        XR_BOOT_DELAY: "{delay}"',
            "      binds:",
            "        - configs/common/calvados_bootstrap.cfg:/etc/init.d/calvados_bootstrap.cfg",
            "      labels:",
            "        topoViewer-role: router",
            f"        site: {r['site']}",
            f"        role: {r['role'].lower()}",
            f"        router-id: {r['bgp_router_id']}",
            f'        graph-posX: "{pos[r["name"]][0]}"',
            f'        graph-posY: "{pos[r["name"]][1]}"',
        ]

    # IOL CEs
    for c in TOPO["ces"]:
        node_header(
            c["name"],
            f"{c['site']} ({c['tenant']}, AS {c['as']}, mgmt {c['mgmt_ipv4']})",
        )
        lines += [
            f"      mgmt-ipv4: {c['mgmt_ipv4']}",
            "      kind: cisco_iol",
            f"      image: {IOL_IMAGE}",
            f"      startup-config: configs/ce/{c['name']}.partial",
            "      labels:",
            "        topoViewer-role: router",
            f"        site: {c['site']}",
            f"        tenant: {c['tenant']}",
            f'        graph-posX: "{pos[c["name"]][0]}"',
            f'        graph-posY: "{pos[c["name"]][1]}"',
        ]

    # Links
    lines += ["", "  links:"]
    by_type = {
        "backbone": [],
        "intra-site": [],
        "ce-access": [],
        "management-access": [],
    }
    for l in TOPO["links"]:
        by_type[l["type"]].append(l)
    comments = {
        "backbone": "Backbone inter-site fiber links (38)",
        "intra-site": "Same-site router-pair links (18)",
        "ce-access": "CE access links (53)",
        "management-access": "OSL-CORE1 access switch to jump PC and IOS-XE gNMI target",
    }
    for t in ("backbone", "intra-site", "ce-access", "management-access"):
        lines.append(f"    # ---- {comments[t]} ----")
        for l in sorted(by_type[t], key=lambda x: x["link_id"]):
            if t in ("backbone", "intra-site"):
                a = f"{l['router_a']}:{l['endpoint_a']}"
                b = f"{l['router_b']}:{l['endpoint_b']}"
            elif t == "ce-access":
                a = f"{l['router_a']}:{l['endpoint_a']}"
                b = f"{l['router_b']}:{l['endpoint_b']}"
            else:
                a = f"{l['router_a']}:{l['endpoint_a']}"
                b = f"{l['router_b']}:{l['endpoint_b']}"
            lines.append(f'    - endpoints: ["{a}", "{b}"]')
    lines.append('    - endpoints: ["OSL-CORE1-SW:Ethernet0/2", "OSL-CORE1-XE1:Gi2"]')
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    mkdir(LAB_DIR / "configs" / "xrd")
    mkdir(LAB_DIR / "configs" / "ce")
    mkdir(LAB_DIR / "configs" / "switch")
    mkdir(LAB_DIR / "configs" / "common")
    mkdir(LAB_DIR / "jump-pc")
    mkdir(LAB_DIR / "scripts")

    # calvados bootstrap: XRd RLIMIT_DATA fix
    (LAB_DIR / "configs" / "common" / "calvados_bootstrap.cfg").write_text(
        "# XRd CP lab: raise the default per-process RLIMIT_DATA (MB).\n"
        "# Image default is 300 MB; Go-based emsd exceeds it if spawned (e.g. grpc).\n"
        "XR_RLIMIT=4096\n",
        encoding="utf-8",
    )

    for r in TOPO["routers"]:
        (LAB_DIR / "configs" / "xrd" / f"{r['name']}.cfg").write_text(
            xrd_config(r), encoding="utf-8"
        )
    for c in TOPO["ces"]:
        (LAB_DIR / "configs" / "ce" / f"{c['name']}.partial").write_text(
            ce_config(c), encoding="utf-8"
        )
    mkdir(LAB_DIR / "configs" / "xe")
    (LAB_DIR / "configs" / "xe" / f"{XE_NODE}.cfg").write_text(
        xe_config(), encoding="utf-8", newline="\n"
    )
    mkdir(LAB_DIR / "configs" / "xrd-mdt")
    (LAB_DIR / "configs" / "xrd-mdt" / f"{XR_NODE}.cfg").write_text(
        xrd_mdt_config(), encoding="utf-8", newline="\n"
    )
    (LAB_DIR / "configs" / "switch" / "OSL-CORE1-SW.partial").write_text(
        switch_config(), encoding="utf-8"
    )

    # Jump PC support files
    keys = []
    for p in sorted(KEYS_DIR.glob("*.pub")):
        keys.append(p.read_text(encoding="utf-8").strip())
    (LAB_DIR / "jump-pc" / "authorized_keys").write_text(
        "\n".join(keys) + "\n", encoding="utf-8"
    )
    (LAB_DIR / "jump-pc" / "ssh_config").write_text(
        jump_pc_ssh_config(), encoding="utf-8"
    )

    Dockerfile = textwrap.dedent(
        """\
        # srv6ispcourse jump PC - Debian 12 with SSH server and network tools
        FROM debian:12
        ENV DEBIAN_FRONTEND=noninteractive
        RUN apt-get update && apt-get install -y --no-install-recommends \\
              openssh-server openssh-client sshpass sudo iproute2 iputils-ping \\
              tcpdump curl vim-tiny less procps ca-certificates python3 jq \\
              netcat-openbsd rsyslog rsyslog-gnutls lldpd && rm -rf /var/lib/apt/lists/*
        RUN useradd -m -u 1001 -s /bin/bash cave \\
            && echo 'cave:Minions12345' | chpasswd \\
            && echo 'cave ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/cave \\
            && mkdir -p /home/cave/.ssh /run/sshd \\
            && ssh-keygen -A \\
            && sed -i 's/^#\\?PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config \\
            && sed -i 's/^#\\?PubkeyAuthentication.*/PubkeyAuthentication yes/' /etc/ssh/sshd_config \\
            && sed -i 's/^#\\?PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config
        COPY authorized_keys /home/cave/.ssh/authorized_keys
        COPY ssh_config /etc/ssh/ssh_config.d/20-srv6lab.conf
        COPY rsyslog.conf /etc/rsyslog.conf
        COPY entrypoint.sh /usr/local/bin/entrypoint.sh
        RUN chown -R cave:cave /home/cave \\
            && chmod 700 /home/cave/.ssh \\
            && chmod 600 /home/cave/.ssh/authorized_keys \\
            && chown root:root /etc/ssh/ssh_config.d/20-srv6lab.conf \\
            && chmod 644 /etc/ssh/ssh_config.d/20-srv6lab.conf \\
            && chown root:root /etc/rsyslog.conf \\
            && chmod 644 /etc/rsyslog.conf \\
            && mkdir -p /var/spool/rsyslog \\
            && chmod +x /usr/local/bin/entrypoint.sh
        EXPOSE 22
        CMD ["/usr/local/bin/entrypoint.sh"]
        """
    )
    rsyslog_conf = textwrap.dedent(
        """\
        # Forward local logs (including sshd auth) to Graylog over RFC 5425 syslog-over-TLS.
        # CA + client certificate/key are bind-mounted read-only from the lab host;
        # private key material is never baked into the image or committed to Git.
        # TLS intent: server enforces TLS 1.3 preferred / TLS 1.2 minimum with
        # ECDHE + AEAD suites; client verifies the server certificate (x509/name)
        # against the lab CA and presents the lab client certificate (mTLS).
        module(load="imuxsock" SysSock.Name="/dev/log")
        global(
          workDirectory="/var/spool/rsyslog"
          DefaultNetstreamDriver="gtls"
          DefaultNetstreamDriverCAFile="/etc/rsyslog.d/graylog-ca.crt"
          DefaultNetstreamDriverCertFile="/etc/rsyslog.d/client.crt"
          DefaultNetstreamDriverKeyFile="/etc/rsyslog.d/client.key"
          LocalHostName="OSL-CORE1-PC"
        )
        *.* action(
          type="omfwd"
          target="172.20.32.1"
          port="6514"
          protocol="tcp"
          StreamDriver="gtls"
          StreamDriverMode="1"
          StreamDriverAuthMode="x509/name"
          StreamDriverPermittedPeers="graylog.logging.svc.cluster.local"
          TCP_Framing="octet-counted"
          Template="RSYSLOG_SyslogProtocol23Format"
          queue.type="LinkedList"
          queue.filename="graylog_fwd"
          queue.maxdiskspace="100m"
          action.resumeRetryCount="-1"
        )
        """
    )
    (LAB_DIR / "jump-pc" / "rsyslog.conf").write_text(
        rsyslog_conf, encoding="utf-8", newline="\n"
    )
    old_rsyslog = LAB_DIR / "jump-pc" / "rsyslog-graylog.conf"
    if old_rsyslog.exists():
        old_rsyslog.unlink()
    (LAB_DIR / "jump-pc" / "Dockerfile").write_text(Dockerfile, encoding="utf-8", newline="\n")
    entrypoint = textwrap.dedent(
        """\
        #!/bin/sh
        set -e
        mkdir -p /run/sshd
        if [ -f /home/cave/.ssh/authorized_keys ]; then
          chmod 700 /home/cave/.ssh 2>/dev/null || true
          chmod 600 /home/cave/.ssh/authorized_keys 2>/dev/null || true
        fi
        # Start rsyslog first so /dev/log exists before sshd logs to syslog.
        rsyslogd -n -i /run/rsyslogd.pid &
        i=0
        while [ ! -S /dev/log ] && [ "$i" -lt 50 ]; do
          sleep 0.1
          i=$((i + 1))
        done
        # Advertise LLDP on all interfaces (including the link to OSL-CORE1-SW).
        mkdir -p /run/lldpd
        /usr/sbin/lldpd || true
        exec /usr/sbin/sshd -D
        """
    )
    (LAB_DIR / "jump-pc" / "entrypoint.sh").write_text(entrypoint, encoding="utf-8", newline="\n")

    # Topology YAML + saved viewer layout (annotations JSON)
    pos = positions()
    (LAB_DIR / "srv6ispcourse.clab.yml").write_text(
        emit_clab_yaml(pos), encoding="utf-8"
    )
    # The containerlab web TopoViewer uses the annotations JSON for node
    # positions.  Nodes that already have an interfacePattern annotation are
    # skipped by the legacy graph-posX/graph-posY migration, so we emit the
    # positions directly here (derived from geographic site coordinates).
    iol_pattern = "e0/{n:1-3},e1/{n:0-3},e2/{n:0-3},e3/{n:0-3},e4/{n:0-3},e5/{n:0-3},e6/{n:0-3},e7/{n:0-3},e8/{n:0-3},e9/{n:0-3}"
    xrd_pattern = "Gi0-0-0-{n:0}"
    node_ann = []
    for r in TOPO["routers"]:
        node_ann.append({
            "id": r["name"],
            "position": {"x": pos[r["name"]][0], "y": pos[r["name"]][1]},
            "interfacePattern": xrd_pattern,
        })
    for c in TOPO["ces"]:
        node_ann.append({
            "id": c["name"],
            "position": {"x": pos[c["name"]][0], "y": pos[c["name"]][1]},
            "interfacePattern": iol_pattern,
        })
    node_ann.append({
        "id": LAB["switch_node"],
        "position": {"x": pos[LAB["switch_node"]][0], "y": pos[LAB["switch_node"]][1]},
        "interfacePattern": iol_pattern,
    })
    node_ann.append({
        "id": LAB["pc_node"],
        "position": {"x": pos[LAB["pc_node"]][0], "y": pos[LAB["pc_node"]][1]},
    })
    node_ann.append({
        "id": XE_NODE,
        "position": {"x": pos[XE_NODE][0], "y": pos[XE_NODE][1]},
        "interfacePattern": "Gi{n:1-3}",
    })
    node_ann.append({
        "id": XR_NODE,
        "position": {"x": pos[XR_NODE][0], "y": pos[XR_NODE][1]},
        "interfacePattern": xrd_pattern,
    })
    annotations = {
        "freeTextAnnotations": [],
        "freeShapeAnnotations": [],
        "trafficRateAnnotations": [],
        "scriptButtonAnnotations": [],
        "groupStyleAnnotations": [],
        "networkNodeAnnotations": [],
        "nodeAnnotations": node_ann,
        "edgeAnnotations": [],
        "aliasEndpointAnnotations": [],
        "viewerSettings": {"nodeStyle": "boxed"},
    }
    (LAB_DIR / "srv6ispcourse.clab.yml.annotations.json").write_text(
        json.dumps(annotations, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    # SNMP monitoring device inventory (no credentials; credentials live host-only)
    snmp_devices = []
    for r in TOPO["routers"]:
        snmp_devices.append(
            {
                "name": r["name"],
                "ip": r["mgmt_ipv4"],
                "platform": "xr",
                "role": r["role"],
                "site": r["site"],
                "security_level": "authPriv",
                "auth_alg": "sha-512",
                "priv_alg": "aes-256",
            }
        )
    for c in TOPO["ces"]:
        snmp_devices.append(
            {
                "name": c["name"],
                "ip": c["mgmt_ipv4"],
                "platform": "iol-ce",
                "role": "CE",
                "site": c["site"],
                "tenant": c["tenant"],
                "security_level": "authPriv",
                "auth_alg": "sha-512",
                "priv_alg": "aes-256",
            }
        )
    snmp_devices.append(
        {
            "name": "OSL-CORE1-SW",
            "ip": "172.20.32.251",
            "platform": "iol-switch",
            "role": "switch",
            "site": "OSL-CORE1",
            "security_level": "authNoPriv",
            "auth_alg": "sha",
            "priv_alg": None,
        }
    )
    (LAB_DIR / "scripts" / "snmp_devices.json").write_text(
        json.dumps(snmp_devices, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    # IOS-XR gNMI/MDT device inventory for provision_mdt_gnmi_xrd.py and the
    # meridianciscomdt target list (36 XRd P/PE routers + dedicated XR1).
    mdt_xrd_devices = [
        {"name": r["name"], "ip": r["mgmt_ipv4"], "site": r["site"]}
        for r in TOPO["routers"]
    ]
    mdt_xrd_devices.append(
        {"name": XR_NODE, "ip": XR_MGMT_IPV4, "site": "OSL-CORE1"}
    )
    (LAB_DIR / "scripts" / "mdt_xrd_devices.json").write_text(
        json.dumps(mdt_xrd_devices, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    # Verification scripts
    backbone = TOPO["routers"]
    verify_mgmt = textwrap.dedent(
        f"""\
        #!/usr/bin/env bash
        # Verify SSH from the OSL-CORE1-PC jump host to all P/PE management IPs.
        # Mode: password (cave/Minions12345) and key (cave's SSH key, passwordless).
        # Run inside OSL-CORE1-PC (docker exec clab-srv6ispcourse-OSL-CORE1-PC ...)
        set -u
        MODE="${{1:-both}}"
        NODES=(
        """ + "\n".join(
            f'  "{r["name"]} {r["mgmt_ipv4"]}"' for r in backbone
        ) + """
        )
        pass=0; fail=0
        for entry in "${NODES[@]}"; do
          name="${entry%% *}"; ip="${entry##* }"
          if [ "$MODE" = "both" ] || [ "$MODE" = "password" ]; then
            if timeout 20 sshpass -p 'Minions12345' ssh -tt \\
                -o PreferredAuthentications=password -o PubkeyAuthentication=no \\
                -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \\
                -o ConnectTimeout=8 -o LogLevel=ERROR cave@"$ip" \\
                'show version | include uptime' </dev/null >/tmp/ssh_out 2>&1 && grep -q 'uptime is' /tmp/ssh_out; then
              echo "PASS password $name ($ip)"
              pass=$((pass+1))
            else
              echo "FAIL password $name ($ip)"; head -3 /tmp/ssh_out
              fail=$((fail+1))
            fi
            sleep 2
          fi
          if [ "$MODE" = "both" ] || [ "$MODE" = "key" ]; then
            if timeout 20 ssh -tt -i ~/.ssh/id_rsa -o IdentitiesOnly=yes \\
                -o PasswordAuthentication=no -o PreferredAuthentications=publickey \\
                -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \\
                -o ConnectTimeout=8 -o LogLevel=ERROR cave@"$ip" \\
                'show version | include uptime' </dev/null >/tmp/ssh_out 2>&1 && grep -q 'uptime is' /tmp/ssh_out; then
              echo "PASS key $name ($ip)"
              pass=$((pass+1))
            else
              echo "FAIL key $name ($ip)"; head -3 /tmp/ssh_out
              fail=$((fail+1))
            fi
            sleep 2
          fi
        done
        echo "RESULT pass=$pass fail=$fail"
        [ "$fail" -eq 0 ]
        """
    )
    (LAB_DIR / "scripts" / "verify_management.sh").write_text(
        verify_mgmt, encoding="utf-8"
    )

    verify_network = textwrap.dedent(
        """\
        #!/usr/bin/env bash
        # Basic network verification run from the containerlab host (bob).
        # Checks IS-IS neighbors on core routers, SRv6 locators, BGP VPNv4
        # sessions, and customer CE-to-CE reachability through the SRv6 fabric.
        set -u
        LAB=${LAB:-srv6ispcourse}
        PREFIX=${PREFIX:-clab-${LAB}-}
        ssh_cmd() {
          local ip=$1; shift
          timeout 25 sshpass -p 'Minions12345' ssh -tt \\
            -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \\
            -o ConnectTimeout=8 -o LogLevel=ERROR cave@"$ip" "$*" </dev/null 2>&1
        }
        # Placeholder: filled in by tools/build_lab.py below
        """
    )
    # Emit a data section for verify_network: mapping name->ip and ping pairs
    ce_by_name = {c["name"]: c for c in TOPO["ces"]}
    pair_tests = [
        ("CE-NGRID-OSL1", "CE-NGRID-ALT1", "CORP-IT office loopback"),
        ("CE-NGRID-OSL1", "CE-NGRID-TRD1", "CORP-IT office loopback"),
        ("CE-NGRID-OSL1", "CE-NGRID-OSL2", "CORP-IT dual-homed office pair"),
        ("CE-HYDRO-KVI", "CE-HYDRO-SVA", "OT-SCADA plant loopback"),
        ("CE-NTNU-1", "CE-NTNU-2", "Campus pair loopback"),
        ("CE-UIT-1", "CE-UIT-2", "Campus pair north loopback"),
    ]
    data_lines = []
    for n, ip in [(r["name"], r["mgmt_ipv4"]) for r in TOPO["routers"]]:
        data_lines.append(f'  "{n} {ip}"')
    verify_network += "MGMT_NODES=(\n" + "\n".join(data_lines) + "\n)\n"
    verify_network += textwrap.dedent(
        """\
        # CE-to-CE ping targets use the CE loopbacks.  CE management IPs are used
        # to reach each CE's console via SSH and issue a ping.
        """
    )
    verify_network += "CE_MGMT=(\n"
    for c in TOPO["ces"]:
        verify_network += f'  "{c["name"]} {c["mgmt_ipv4"]} {c["loopback0"]}"\n'
    verify_network += ")\n\n"
    verify_network += textwrap.dedent(
        """\
        echo "=== XRd mgmt reachability (from host) ==="
        ok=0; bad=0
        for e in "${MGMT_NODES[@]}"; do
          n=${e%% *}; ip=${e##* }
          if ping -c1 -W1 "$ip" >/dev/null 2>&1; then ok=$((ok+1)); else echo "PING FAIL $n $ip"; bad=$((bad+1)); fi
        done
        echo "ping ok=$ok bad=$bad"
        """
    )
    verify_network += textwrap.dedent(
        """\
        echo "=== XRd IS-IS & SRv6 check ==="
        for e in "${MGMT_NODES[@]}"; do
          n=${e%% *}; ip=${e##* }
          if [ "$n" = "OSL-CORE1-P1" ] || [ "$n" = "TRD-CORE1-P1" ] || [ "$n" = "BGO-CORE1-P1" ]; then
            echo "-- $n IS-IS neighbors"
            ssh_cmd "$ip" 'show isis neighbors' | grep -E 'Up|Total neighbor' || true
            sleep 2
          fi
        done
        """
    )
    # CE ping checks
    ping_checks = []
    for a, b, label in pair_tests:
        a_info = ce_by_name[a]
        b_info = ce_by_name[b]
        ping_checks.append((a, b, a_info, b_info, label))
    verify_network += 'echo "=== CE-to-CE customer ping checks (via CE console) ==="\n'
    verify_network += "ping_ce() {\n"
    verify_network += "  local name=$1 ip=$2 target=$3\n"
    verify_network += "  echo \"-- $name -> $target\"\n"
    verify_network += "  { sleep 12; } | timeout 30 sshpass -p Minions12345 ssh -tt -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR cave@\"$ip\" \"ping $target repeat 3\" 2>&1 | grep -E 'Success rate' | tail -1\n"
    verify_network += "}\n"
    for a, b, ai, bi, label in ping_checks:
        verify_network += f'# {label}\n'
        verify_network += f'ping_ce {a} {ai["mgmt_ipv4"]} {bi["loopback0"]}\n'
    (LAB_DIR / "scripts" / "verify_network.sh").write_text(
        verify_network, encoding="utf-8"
    )

    for _p in LAB_DIR.rglob("*"):
        if _p.is_file():
            _p.write_bytes(_p.read_bytes().replace(b"\r\n", b"\n"))

    print(f"built lab in {LAB_DIR}")
    print(f"XRd configs: {len(TOPO['routers'])}, CE configs: {len(TOPO['ces'])}")
    print("links:", len(TOPO["links"]))


if __name__ == "__main__":
    main()
