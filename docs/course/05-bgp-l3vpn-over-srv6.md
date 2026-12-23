# 05 — BGP L3VPN over SRv6: VPNv4, route reflectors, VRFs, RT/RD and the CE edge

**Audience:** IOS engineer who knows BGP VPNv4/MPLS L3VPN and wants to see the
same service running over SRv6, with every BGP/VRF/RT/RD detail grounded in the
live lab.
**Lab anchor:** AS 65000, 36 XRd routers, 3 route reflectors, 33 clients,
11 customer VRFs, 31 eBGP CEs (unique AS 65101–65131), per-VRF uDT4 SIDs.
**Primary outcome:** trace a customer route from CE advertisement to VPNv4 to
VRF import to CEF encapsulation; explain RD vs RT vs SID; explain RR behaviour
and dual-homing best path; debug a BGP/SRv6 L3VPN failure end to end.

---

## 1. Design at a glance

| Component | Lab design |
| --- | --- |
| Provider AS | 65000 |
| iBGP speakers | All 36 XRd routers in AS 65000 |
| Address family | `vpnv4 unicast` on iBGP, `encapsulation-type srv6` on every VPNv4 neighbor |
| Loopback / update source | `Loopback0` `fd00::N/128`; VPNv4 sessions run over IPv6 (neighbor `fd00::N`) |
| Route reflectors (3) | `OSL-CORE1-P1` (RID 10.0.255.1, `fd00::1`), `BGO-CORE1-P1` (RID 10.0.255.9, `fd00::9`), `TRD-CORE1-P1` (RID 10.0.255.11, `fd00::11`) |
| Clients (33) | Every other XRd; each peers with all 3 RRs (`neighbor fd00::N`, `update-source Loopback0`, `address-family vpnv4 unicast`, `encapsulation-type srv6`, `next-hop-self`) |
| RR-to-RR | RRs peer with each other as non-clients (no `route-reflector-client`), full mesh; 35 neighbors total on an RR (33 clients + 2 RRs) |
| VRF service SID | Per PE, per VRF: `segment-routing srv6 locator LOCN`, `alloc mode per-vrf` → one uDT4 SID per VRF |
| CE edge | eBGP IPv4 in the VRF, PE–CE links `10.255.x.x/30`, unique CE AS `65101`–`65131`, `route-policy PASS in/out`, `redistribute connected` |
| Customers | 9 campus/hospital VRFs `CUST-*` (2 CEs each), `CORP-IT` (8 CEs), `OT-SCADA` (5 CEs); overlapping IPv4 ranges by design |

**Why three RRs at different core sites?** Full-mesh iBGP across 36 routers is
1,260 sessions (35 per router) and grows quadratically; RRs reduce clients to
3 sessions each. Three RRs at OSL-CORE1, BGO-CORE1 and TRD-CORE1 spread the
control plane across three PoP sites, and RRs peer with each other so every RR
has the complete VPNv4 table. Lose one RR (or its site) and every client still
has two RR sessions carrying the full table.

**Why all clients peer all RRs, and RRs peer each other?** A client learns all
VPNv4 routes from any of its RRs; a route from a client of RR-A reaches
clients of RR-B because RR-A reflects it to RR-B (non-client peer) and RR-B
reflects it to its clients. RR-A gets routes from clients not attached to it
through the RR mesh. That is why `show bgp vpnv4 unicast summary` on an RR
shows 35 established sessions and a full table, and a client shows 3.

---

## 2. Tenants, VRFs, RD and RT

### 2.1 Tenants in this lab

| VRF | RT (import & export) | RD on PE with RID `10.0.255.N` | CEs |
| --- | --- | --- | --- |
| `CUST-NTNU` … `CUST-UIT` (9 VRFs) | `65000:101` … `65000:109` | `10.0.255.N:101` … `:109` | 2 each (campus/hospital pairs) |
| `CORP-IT` | `65000:201` | `10.0.255.N:201` | 8 (Oslo/Trondheim dual pairs + 4 regional singles) |
| `OT-SCADA` | `65000:202` | `10.0.255.N:202` | 5 hydropower plants, single-homed |

- **RD (Route Distinguisher)** makes otherwise identical customer prefixes
  unique in the VPNv4 table: `10.10.0.2/32` with RD `10.0.255.2:103` (from
  OSL-CORE1-P2) is distinct from `10.10.0.2/32` with RD `10.0.255.14:103`
  (from OSL-PE1-2). RD is **not** used to decide which VRF imports a route.
- **RT (Route Target)** is an extended community (`RT:65000:103`): a route
  exported from a VRF carries the VRF's export RT; a remote PE imports it if
  the local VRF's import RT matches. RT is the policy that stitches the L3VPN
  together; it is the isolation boundary between overlapping customer
  addresses.
- **SID**: each VRF on each PE gets its own uDT4 SID from that PE's locator.
  The SID is the data-plane service instruction for the VRF; the RT/RD are
  control-plane semantics.
- **CE addressing**: every campus tenant reuses `10.10.0.0/24` loopbacks,
  `10.10.10.0/24` LAN and `10.255.x.x/30` PE-CE links. See
  `docs/addressing.md` for the full table. That reuse is deliberate: a single
  missing RT/VRF binding would immediately collide visibly.

### 2.2 Example: `CUST-UIO` (used throughout this note)

| CE | AS | Loopback0 | Loopback10 (LAN) | Uplinks |
| --- | ---: | --- | --- | --- |
| `CE-UIO-1` | 65105 | `10.10.0.1/32` | `10.10.10.1/24` | primary OSL-CORE1-P1 `Eth0/1 10.255.1.1/30` (PE `.2`); secondary OSL-PE1-1 `Eth0/2 10.255.1.5/30` (PE `.6`) |
| `CE-UIO-2` | 65106 | `10.10.0.2/32` | `10.10.10.2/24` | primary OSL-CORE1-P2 `Eth0/1 10.255.2.1/30` (PE `.2`); secondary OSL-PE1-2 `Eth0/2 10.255.2.5/30` (PE `.6`) |

Both CEs are dual-homed to two different PEs (and, for CE-UIO-2, two PEs at
different sites OSL-CORE1/OSL-PE1). The two CEs advertise the same LAN
`10.10.10.0/24` and their own loopback `/32`; unique AS numbers allow each PE
to accept and re-advertise both CEs' routes to the other CE over the VPN.

---

## 3. Annotated configuration (actual generated configs)

### 3.1 Ingress PE / RR `OSL-CORE1-P1` (router 1)

```
vrf CUST-UIO
 address-family ipv4 unicast
  import route-target
   65000:103
  export route-target
   65000:103
!
interface GigabitEthernet0/0/0/5
 description to-CE-UIO-1 (CUST-UIO primary)
 vrf CUST-UIO
 ipv4 address 10.255.1.2 255.255.255.252
 no shutdown
!
router bgp 65000
 bgp router-id 10.0.255.1
 address-family vpnv4 unicast
 !
 neighbor fd00::2                       ! client OSL-CORE1-P2 -> client of this RR
  remote-as 65000
  update-source Loopback0
  address-family vpnv4 unicast
   encapsulation-type srv6
   route-reflector-client
 !
 neighbor fd00::9                       ! RR BGO-CORE1-P1 -> non-client RR peer
  remote-as 65000
  update-source Loopback0
  address-family vpnv4 unicast
   encapsulation-type srv6
 !
 neighbor fd00::11                      ! RR TRD-CORE1-P1 -> non-client RR peer
  ...
 !
 vrf CUST-UIO
  rd 10.0.255.1:103
  address-family ipv4 unicast
   segment-routing srv6
    locator LOC1
    alloc mode per-vrf
   redistribute connected
  neighbor 10.255.1.1                  ! CE-UIO-1
   remote-as 65105
   address-family ipv4 unicast
    route-policy PASS in
    route-policy PASS out
```

### 3.2 Non-RR PE `AES-PE1-1` (router 25)

```
router bgp 65000
 bgp router-id 10.0.255.25
 neighbor fd00::1                       ! RR OSL-CORE1-P1
  remote-as 65000
  update-source Loopback0
  address-family vpnv4 unicast
   encapsulation-type srv6
   next-hop-self                      ! every non-RR neighbor session has this
 neighbor fd00::9                       ! RR BGO-CORE1-P1
  ...
 neighbor fd00::11                      ! RR TRD-CORE1-P1
  ...
 vrf CORP-IT
  rd 10.0.255.25:201
  address-family ipv4 unicast
   segment-routing srv6
    locator LOC25
    alloc mode per-vrf
   redistribute connected
  neighbor 10.255.7.1                  ! CE-NGRID-SUN1
   remote-as 65125
   address-family ipv4 unicast
    route-policy PASS in
    route-policy PASS out
```

### 3.3 A CE `CE-UIO-1` (IOL, IOS-XE-family)

```
interface Loopback0
 ip address 10.10.0.1 255.255.255.255
interface Loopback10
 ip address 10.10.10.1 255.255.255.0
interface Ethernet0/1
 description to-OSL-CORE1-P1 (primary)
 ip address 10.255.1.1 255.255.255.252
 no shutdown
interface Ethernet0/2
 description to-OSL-PE1-1 (secondary)
 ip address 10.255.1.5 255.255.255.252
 no shutdown
router bgp 65105
 bgp router-id 10.10.0.1
 network 10.10.0.1 mask 255.255.255.255
 network 10.10.10.0 mask 255.255.255.0
 neighbor 10.255.1.2 remote-as 65000
 neighbor 10.255.1.2 description OSL-CORE1-P1
 neighbor 10.255.1.6 remote-as 65000
 neighbor 10.255.1.6 description OSL-PE1-1
```

Every CE router in the lab follows this pattern with its own AS
(`65101`–`65131`), own loopback `.1`/`.2`/…, and uplinks. Containerlab
prepends the CE management header (admin user, `Ethernet0/0` in `clab-mgmt`);
the generated data config is the `.partial` file above.

---

## 4. Route lifecycle: from CE to VPNv4 and into remote VRFs

### 4.1 CE advertises to PE (eBGP in the VRF)

On `CE-UIO-1` (IOS-XE/IOL CLI):

```
CE-UIO-1# show ip bgp summary
BGP router identifier 10.10.0.1, local AS number 65105
...
Neighbor        V           AS MsgRcvd MsgSent   TblVer  InQ OutQ Up/Down  State/PfxRcd
10.255.1.2      4        65000     571     620        8    0    0 09:22:50        5
10.255.1.6      4        65000     565     621        8    0    0 09:17:49        5
```

Both PE neighbors are Established; it receives 5 prefixes from each (remote
customer prefixes imported into CUST-UIO), and advertises its own `/32` and
LAN `/24`. Its forwarding table shows the remote prefixes via the primary PE:

```
CE-UIO-1# show ip route bgp
...
B        10.10.0.2/32 [20/0] via 10.255.1.2, 09:20:01
B        10.255.2.0/30 [20/0] via 10.255.1.2, 09:20:01
B        10.255.2.4/30 [20/0] via 10.255.1.2, 09:15:28
```

(The secondary path via `10.255.1.6` exists in BGP but is not installed while
the primary is best; see §5.)

On the PE, eBGP CE routes land in the VRF:

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show bgp vrf CUST-UIO summary
BGP Route Distinguisher: 10.0.255.1:103
BGP router identifier 10.0.255.1, local AS number 65000
...
Neighbor        Spk    AS MsgRcvd MsgSent       TblVer  InQ OutQ  Up/Down  St/PfxRcd
10.255.1.1        0 65105     610     562          217    0    0 09:13:25          2
```

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show route vrf CUST-UIO ipv4 unicast
B    10.10.0.1/32 [20/0] via 10.255.1.1, 09:06:28                  <- CE-UIO-1 loopback (eBGP)
B    10.10.0.2/32 [200/0] via fd00::2 (nexthop in vrf default)     <- remote CE-UIO-2 loopback (VPNv4 import)
B    10.10.10.0/24 [20/0] via 10.255.1.1                           <- CE LAN (eBGP)
C    10.255.1.0/30 ... GigabitEthernet0/0/0/5                     <- connected PE-CE subnet
L    10.255.1.2/32 ... GigabitEthernet0/0/0/5
B    10.255.1.4/30 [200/0] via fd00::13 (nexthop in vrf default)   <- remote PE's PE-CE subnet, imported via VPNv4
B    10.255.2.0/30 [200/0] via fd00::2 (nexthop in vrf default)
B    10.255.2.4/30 [200/0] via fd00::14 (nexthop in vrf default)
```

Notice the **two kinds of next hop in one VRF table**:

- Local eBGP routes next hop = the CE's IPv4 address on the directly connected
  `/30` (`10.255.1.1`).
- VPNv4-imported routes next hop = the originating PE's **IPv6 loopback**
  (`fd00::2`, `fd00::13`, `fd00::14`) and marked `(nexthop in vrf default)` —
  resolution happens in the default VRF via IS-IS, not in the customer VRF.

### 4.2 PE exports into VPNv4 (originating PE `OSL-CORE1-P2`, router 2)

On OSL-CORE1-P2, CE-UIO-2 (AS 65106) is attached in VRF `CUST-UIO` with
`redistribute connected` and the BGP VRF SRv6 per-VRF SID allocation. The
originating VPNv4 entry for `10.10.0.2/32` is:

```
RP/0/RP0/CPU0:OSL-CORE1-P2# show bgp vpnv4 unicast rd 10.0.255.2:103 10.10.0.2/32
BGP routing table entry for 10.10.0.2/32, Route Distinguisher: 10.0.255.2:103
Versions:
  Process           bRIB/RIB   SendTblVer
  Speaker                 24           24
    SRv6-VPN SID: fd00:100:2:e001::/64
    Format: f3216
Last Modified: Dec 23 10:43:40.677 for 09:12:32
Paths: (2 available, best #1)
...
  Path #1: Received by speaker 0
  Advertised to update-groups ...
  65106
    10.255.2.1 from 10.255.2.1 (10.10.0.2)
      Origin IGP, metric 0, localpref 100, valid, external, best, group-best, import-candidate
      Received Path ID 0, Local Path ID 1, version 24
      Extended community: RT:65000:103
  Path #2: Received by speaker 0
  ...
  65106
    fd00::14 (metric 20) from fd00::1 (10.0.255.14)
      Received Label 0xe0020
      ...
      Extended community: RT:65000:103
      Originator: 10.0.255.14, Cluster list: 10.0.255.1
      PSID-Type:L3, SubTLV Count:1
       SID Locator: fd00:100:14::/48, RIB metric: 21
```

Learning points:

- **Path #1** is locally originated (from CE-UIO-2's eBGP advertisement) and
  gets the local SRv6-VPN SID `fd00:100:2:e001::/64` (uDT4 for `CUST-UIO` on
  router 2), RD `10.0.255.2:103`, RT `65000:103`.
- **Path #2** arrived from another PE (OSL-PE1-2, `fd00::14`) via a RR
  (`Cluster list: 10.0.255.1` = OSL-CORE1-P1); it has SID Locator
  `fd00:100:14::/48` and its own SID. Both are imported into CUST-UIO on
  OSL-CORE1-P2 (dual-homed CE-UIO-2); BGP picks the local eBGP path (#1).
- The RD is `<PE BGP RID>:<tenant number>`; the RT is the extended community
  `RT:65000:103`; the SRv6 service instruction is the SID (`SRv6-VPN SID`).
- `Format: f3216` and the SID structure sub-TLV (shown in detail output as
  `Length [Loc-blk,Loc-node,Func,Arg]:[32,16,16,0]`) document the SID layout.

### 4.3 RR reflection

On RR `OSL-CORE1-P1`:

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show bgp vpnv4 unicast summary
BGP router identifier 10.0.255.1, local AS number 65000
...
Neighbor        Spk    AS MsgRcvd MsgSent       TblVer  InQ OutQ  Up/Down  St/PfxRcd
fd00::2           0 65000     561     678          217    0    0 09:14:33          6
fd00::3           0 65000     559     678          217    0    0 09:14:19          3
...
fd00::9           0 65000     664     642          217    0    0 09:10:20        136
...
fd00::11          0 65000     644     640          217    0    0 09:07:14        143
...
fd00::36          0 65000     551     653          217    0    0 09:06:50          3
```

35 neighbors, all Established; prefix counts `0` on a couple of pure P routers
that have no CE attachments and therefore no VRF routes to reflect (they still
need VPNv4 sessions to carry transit/reflect for others? They are clients; the
RR just reflects 0 prefixes for them). `fd00::9`/`fd00::11` are the other two
RRs (non-client peers).

On the RR for a specific remote RD:

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show bgp vpnv4 unicast rd 10.0.255.2:103 10.10.0.2/32
BGP routing table entry for 10.10.0.2/32, Route Distinguisher: 10.0.255.2:103
...
Paths: (3 available, best #1)
  Path #1: Received by speaker 0
  65106, (Received from a RR-client)
    fd00::2 (metric 10) from fd00::2 (10.0.255.2)
      ... Extended community: RT:65000:103 ...
      SID Locator: fd00:100:2::/48, RIB metric: 11
  Path #2: Received by speaker 0
  65106
    fd00::2 (metric 10) from fd00::9 (10.0.255.2)
      ... Originator: 10.0.255.2, Cluster list: 10.0.255.9
      SID Locator: fd00:100:2::/48, RIB metric: 11
  Path #3: Received by speaker 0
  65106
    fd00::2 (metric 10) from fd00::11 (10.0.255.2)
      ... Originator: 10.0.255.2, Cluster list: 10.0.255.11
      SID Locator: fd00:100:2::/48, RIB metric: 11
```

- Path #1 came directly from RR-client OSL-CORE1-P2 (`from fd00::2`).
- Paths #2/#3 are the same route reflected by the other two RRs (`from
  fd00::9` = BGO-CORE1-P1, `from fd00::11` = TRD-CORE1-P1) with
  `Originator: 10.0.255.2` and each RR's `Cluster list`. Three copies exist
  because all three RRs carry all routes; BGP chooses one best. This is **RR
  redundancy in action** — lose two RRs and the remaining one still has the
  route.
- **Loop prevention**: RR adds `Originator` (originator router-id) and
  `Cluster list` (its own cluster-id — default = RR router-id since none is
  configured). An RR never reflects a route back to its originator or to a
  cluster whose ID is already in the cluster list. That is why the same
  prefix can exist three times without looping, and why a client learns the
  route with its originating next hop `fd00::2` (not the RR's address).

On a client PE, e.g. OSL-PE1-2 (`show bgp vrf CUST-UIO 10.10.0.1/32 detail`):

```
Paths: (2 available, best #2)
  Path #1: ...
  65105
    fd00::1 (metric 30) from fd00::1 (10.0.255.1)
      Received Label 0xe0020
      ... Extended community: RT:65000:103
      Originator? (origin path via RR cluster)
  Path #2: ...
  65105
    fd00::13 (metric 10) from fd00::1 (10.0.255.13)
      ... Originator: 10.0.255.13, Cluster list: 10.0.255.1
      Extended community: RT:65000:103
      PSID-Type:L3 ...
       SID Locator: fd00:100:13::/48, RIB metric: 11
```

(Trimmed; the key lines are next hop `fd00::13` = OSL-PE1-1, metric 10, best
#2; `Originator: 10.0.255.13`, `Cluster list: 10.0.255.1`.) The client sees
the route reflected by OSL-CORE1-P1 (`Cluster list 10.0.255.1`) originating
from OSL-PE1-1; the next hop is the originator's loopback because RRs preserve
next-hop and clients set `next-hop-self` toward RRs. **If an RR changed the
next hop to itself, encapsulation would target the RR (which does not own the
uDT4 SID) and the VPN would break.** This is the practical reason for the
`next-hop-self` on clients / no `next-hop-self` on RRs split.

### 4.4 Remote PE imports into the VRF

```
RP/0/RP0/CPU0:OSL-CORE1-P1# show bgp vrf CUST-UIO 10.10.0.2/32
BGP routing table entry for 10.10.0.2/32, Route Distinguisher: 10.0.255.1:103
Paths: (2 available, best #1)
  Advertised to CE peers (in unique update groups):
    10.255.1.1
  Path #1: Received by speaker 0
  65106, (Received from a RR-client)
    fd00::2 (metric 10) from fd00::2 (10.0.255.2)
      Received Label 0xe0010
      Origin IGP, metric 0, localpref 100, valid, internal, best, group-best,
        import-candidate, imported
      Extended community: RT:65000:103
      PSID-Type:L3, SubTLV Count:1
       SID Locator: fd00:100:2::/48, RIB metric: 11
       SubTLV:
        T:1(Sid information), Sid:fd00:100:2::(Transposed), Behavior:63 ...
         SubSubTLV:
          T:1(Sid structure):
           Length [Loc-blk,Loc-node,Func,Arg]:[32,16,16,0], Tpose-len:16, Tpose-offset:48
      Source AFI: VPNv4 Unicast, Source VRF: default,
        Source Route Distinguisher: 10.0.255.2:103
  Path #2: Received by speaker 0
  Not advertised to any peer
  65106, (Received from a RR-client)
    fd00::14 (metric 30) from fd00::14 (10.0.255.14)
      ... RT:65000:103 ...
      SID Locator: fd00:100:14::/48, RIB metric: 31
      ... Source RD: 10.0.255.14:103
```

- The local VRF's own RD is `10.0.255.1:103` (that's the VRF BGP table); the
  imported routes carry the source RD from remote PEs (`10.0.255.2:103`,
  `10.0.255.14:103`) and the shared RT `65000:103`.
- **Two paths for the dual-homed CE-UIO-2**:
  - Path #1 via `fd00::2` (OSL-CORE1-P2, CE-UIO-2 primary) metric 10 → best;
  - Path #2 via `fd00::14` (OSL-PE1-2, CE-UIO-2 secondary) metric 30 → backup.
- Best path selection when AS-path, origin, local-pref and MED tie uses the
  **IGP metric to the BGP next hop** (the IPv6 loopback, resolved by IS-IS in
  the default VRF): 10 beats 30, so the nearer PE wins. That is an important
  and real effect: **IS-IS metric changes can shift customer traffic** between
  dual-homed PEs.
- On OSL-CORE1-P1, `show cef vrf CUST-UIO 10.10.0.2/32` turns this best path
  into the SRv6 headend entry (`SRv6 H.Encaps.Red SID-list {fd00:100:2:e001::}`)
  — see §6 and note 04.

### 4.5 CE receives the remote prefixes back through the VRF

Because the VRF BGP process advertises its BGP paths to CE peers (route-policy
`PASS out`, no filtering), CE-UIO-1 learns `10.10.0.2/32` and remote PE-CE
subnets from both its PE neighbors. On CE-UIO-1 both `10.255.1.2`
(OSL-CORE1-P1) and `10.255.1.6` (OSL-PE1-1) advertise 5 prefixes; BGP best
path (`show ip route bgp`) picks `10.255.1.2`; the secondary path stays as
backup. This bidirectional loop (CE → PE VRF → VPNv4 → remote PE VRF → CE)
is the complete L3VPN route exchange.

---

## 5. Dual-homing, best path and CE-AS gotchas

### 5.1 Dual-homed CE routing

- **CE side**: CE-UIO-1 peers with two PEs, both in AS 65000, same remote AS;
  it advertises its own `/32` + LAN `/24` to both; it receives the same remote
  prefixes from both. One is best (here primary `10.255.1.2`), one backup. If
  the primary eBGP session or its link fails, BGP withdraws the primary path
  and the secondary becomes best; the CE installs the backup next hop.
- **PE side**: CE-UIO-2 is advertised into VPNv4 by both PE pairs (primary
  OSL-CORE1-P2 and secondary OSL-PE1-2). Every remote PE has two imported
  paths for CE-UIO-2's prefixes and picks the nearer next hop. If the primary
  PE or its link fails, BGP withdraws/re-selects the backup path; traffic
  reconverges to the other PE.
- **Both directions matter**: forward traffic (to CE-UIO-2) selects based on
  remote PEs' paths; return traffic (from CE-UIO-2) depends on CE-UIO-2's own
  best eBGP path and on how remote PEs advertise CE-UIO-1. In this lab,
  primary/secondary pairs are symmetric in intent, but after a partial failure
  asymmetry is normal and valid.
- **No BGP multipath/ECMP is configured** in this lab: each prefix chooses one
  best path per device (the alternate is a backup, not load-balanced). A
  useful discussion: enabling multipath/ECMP on the PE or CE changes behavior;
  the lab's `maximum-paths` defaults mean single active path.

### 5.2 Why every CE has a unique AS (`65101`–`65131`)

CE-UIO-1 is AS 65105; CE-UIO-2 is AS 65106. Both are in the same VRF
`CUST-UIO`; each PE advertises the other CE's prefix to its local CE over
eBGP. If both CEs shared an AS (say 65105), then CE-UIO-1 would receive
CE-UIO-2's prefix via eBGP with AS path `65000 65105` (or `65105` depending on
PE policy) and **reject it due to AS-loop detection** — the two sides of the
same campus would not exchange loopbacks/LANs over the VPN. The lab avoids
this by giving every CE its own private AS. In production, same-AS
multihoming is possible with:

- **eBGP `as-override`** on the PE VRF neighbor (replace the CE's own AS in
  AS_PATH for that CE), or
- **`allowas-in`** on the CE (accept its own AS in AS_PATH, with duplicate
  count control), or
- unique AS per CE (as this lab does) / confederation designs.

### 5.3 Why `redistribute connected` and `route-policy PASS`

- The CE-facing `/30` subnet (`10.255.1.0/30`) is a connected route in the
  VRF; `redistribute connected` imports it into BGP so remote PEs can reach
  the PE-CE link subnet (visible in `show route vrf` as routes via `fd00::N`).
  CE loopback/LAN routes come from CE eBGP advertisements, not from
  `redistribute connected`.
- `route-policy PASS in/out` is a permissive RPL policy that passes all
  routes. It exists so the lab mirrors production policy attachment points
  and gives students a place to add filtering (`prefix-set`, `as-path-set`,
  communities, etc.). In production you would never leave permissive in/out
  policy on a customer edge without customer prefix limits/filters.

---

## 6. Packet walkthrough: CE-UIO-1 → CE-UIO-2 (verified live)

This is the complete story in commands, using the live lab evidence collected
in this repository.

**Step 0 — baseline ping (CE console, IOL):**

```
CE-UIO-1# ping 10.10.0.2 repeat 3
Type escape sequence to abort.
Sending 3, 100-byte ICMP Echos to 10.10.0.2, timeout is 2 seconds:
!!!
Success rate is 100 percent (3/3), round-trip min/avg/max = 2/2/4 ms
```

**Step 1 — CE-UIO-1 route lookup.** `CE-UIO-1# show ip route bgp`:

```
B        10.10.0.2/32 [20/0] via 10.255.1.2, 09:20:01
```

Primary next hop is the directly connected OSL-CORE1-P1 CE-facing interface
`GigabitEthernet0/0/0/5` (`10.255.1.2/30`). CE sends an IPv4 packet with
source `10.10.0.1` (or LAN) and destination `10.10.0.2` to OSL-CORE1-P1.

**Step 2 — ingress PE VRF lookup.** On OSL-CORE1-P1:
`show route vrf CUST-UIO ipv4 unicast`:

```
B    10.10.0.2/32 [200/0] via fd00::2 (nexthop in vrf default), 09:10:35
```

The customer route was imported from VPNv4; its next hop is IPv6 `fd00::2`
(the originating/selected remote PE loopback, OSL-CORE1-P2). `show bgp vrf
CUST-UIO 10.10.0.2/32` shows the two dual-homed paths (OSL-CORE1-P2 metric 10
best; OSL-PE1-2 metric 30 backup), RT `65000:103`, SID Locator
`fd00:100:2::/48`, uDT4 SID encoded from OSL-CORE1-P2.

**Step 3 — CEF encapsulation.** On OSL-CORE1-P1:
`show cef vrf CUST-UIO 10.10.0.2/32`:

```
10.10.0.2/32, version 6, SRv6 Headend, ...
  [0] via fd00:100:2::/128, recursive

   via fd00:100:2::/128, 3 dependencies, recursive ...
    next hop VRF - 'default', table - 0xe0800000
    next hop fd00:100:2::/128 via fd00:100:2::/48
    SRv6 H.Encaps.Red SID-list {fd00:100:2:e001::}

    Load distribution: 0 (refcount 1)
    Hash  OK  Interface                 Address
    0     Y   GigabitEthernet0/0/0/3    fe80::2
```

- The inner IPv4 packet is encapsulated in an outer IPv6 header with DA
  `fd00:100:2:e001::` (the remote PE's uDT4 SID for CUST-UIO), source the
  ingress PE address; no SRH (single SID, H.Encaps.Red), next header IPv4.
- Recursion resolves `fd00:100:2::/128` via the IS-IS locator prefix
  `fd00:100:2::/48` in the **default VRF**; the hash selects the direct link
  `GigabitEthernet0/0/0/3` to `fe80::2` (OSL-CORE1-P2), because OSL-CORE1-P2
  owns locator `fd00:100:2::/48`.

**Step 4 — underlay forwarding to the egress PE.** Core routers along the
path route on the locator prefix (`show route ipv6 unicast fd00:100:2::/48`,
an IS-IS route) using ordinary IPv6 ECMP. They do not process the customer
IPv4 header or the uDT4 SID; they just forward to the next hop toward
`fd00:100:2::/48`. (For a distant PE, you can see ECMP next hops with
`show route ipv6 unicast fd00:100:N::/48`, e.g. 3 equal paths for router 25.)

**Step 5 — egress PE uDT4 decapsulation.** On OSL-CORE1-P2:

```
RP/0/RP0/CPU0:OSL-CORE1-P2# show segment-routing srv6 sid
*** Locator: 'LOC2' ***
SID                         Behavior          Identification                    Owner
fd00:100:2::                uN (PSP/USD)      'default':2                       sidmgr
fd00:100:2:e000::           uA (PSP/USD)      [Gi0/0/0/3, Link-Local]:0         isis-1
fd00:100:2:e001::           uDT4              'CUST-UIO'                        bgp-65000
fd00:100:2:e002::           uDT4              'CORP-IT'                         bgp-65000
...
```

The packet's IPv6 destination matches the local uDT4 SID for `CUST-UIO`. The
router decapsulates the outer IPv6 header and performs an IPv4 lookup in VRF
`CUST-UIO`:

```
RP/0/RP0/CPU0:OSL-CORE1-P2# show route vrf CUST-UIO ipv4 unicast
B    10.10.0.1/32 [200/0] via fd00::1 (nexthop in vrf default), 09:15:56
B    10.10.0.2/32 [20/0] via 10.255.2.1, 09:20:03         <- CE-UIO-2 loopback via eBGP
B    10.10.10.0/24 [20/0] via 10.255.2.1, 09:15:56
...
C    10.255.2.0/30 is directly connected, ... GigabitEthernet0/0/0/5
L    10.255.2.2/32 is directly connected, ... GigabitEthernet0/0/0/5
```

`10.10.0.2/32` is via CE-UIO-2 (`10.255.2.1`) on the directly connected
`GigabitEthernet0/0/0/5` (`10.255.2.2/30`); the inner IPv4 packet is forwarded
to CE-UIO-2.

**Step 6 — return path.** CE-UIO-2 replies to `10.10.0.1`; its VRF lookup on
OSL-CORE1-P2 sends it via the imported VPNv4 route `10.10.0.1/32`. On
OSL-CORE1-P2 that route is best via `fd00::1` (OSL-CORE1-P1), as shown in
`show route vrf CUST-UIO ipv4 unicast` above: `10.10.0.1/32 [200/0] via
fd00::1 (nexthop in vrf default)`. CEF on OSL-CORE1-P2 therefore encapsulates
with OSL-CORE1-P1's uDT4 SID for `CUST-UIO` (`fd00:100:1:e002::`); IS-IS
routes to locator `fd00:100:1::/48`; OSL-CORE1-P1 decapsulates uDT4, looks up
VRF `CUST-UIO` and forwards to CE-UIO-1. Confirm the headend with
`show cef vrf CUST-UIO 10.10.0.1/32` on OSL-CORE1-P2 and the egress SID
ownership in `show segment-routing srv6 sid` on OSL-CORE1-P1
(`fd00:100:1:e002:: uDT4 'CUST-UIO' bgp-65000`).

Note the perspective difference: on OSL-PE1-2 (a different PE), the best path
for `10.10.0.1/32` was via `fd00::13` (OSL-PE1-1, the nearer PE) rather than
`fd00::1`; on OSL-CORE1-P2 it is via `fd00::1`. Always read the per-router
table rather than memorising SIDs/paths.

**What this walkthrough teaches:** the customer packet never sees IPv6; the
core never sees customer IPv4; the two worlds meet at the PE's VRF + SRv6
headend/endpoint, glued by BGP VPNv4 (RT/RD/SID) and IS-IS (locator).

---

## 7. Route reflectors, redundancy and convergence

### 7.1 What is redundant

- **RRs**: 3 at OSL-CORE1-P1, BGO-CORE1-P1, TRD-CORE1-P1; all clients peer
  all 3; RRs are full-mesh non-client peers. Loss of one RR (or its router)
  leaves 2 RR sessions per client and 2 copies of every route. Loss of a whole
  core site (both routers) removes one RR; the other two continue.
- **Dual-homed CEs**: two PE attachments (in many cases two different sites);
  two eBGP sessions on CE; two imported VPNv4 paths at remote PEs. Loss of one
  uplink/PE/link triggers BGP reconvergence to the other path.
- **IS-IS/underlay**: site graph is biconnected (no articulation point, min
  degree 3, 38 inter-site links + 18 pair links); each site has two routers
  with inter-site links alternated and a local patch; ECMP in IS-IS; SRv6
  locators follow IS-IS reconvergence.
- **What is not automatically fast/guaranteed:** BGP convergence timers, BFD
  not configured on CE peering, no BGP PIC/FRR configured, CE best-path
  selection; a site loss affects many sessions simultaneously. This is a rich
  failure-lab topic (and a place where production would add BFD, BGP
  PIC/FRR, `bestpath` tuning, timers, graceful restart/NSR).

### 7.2 Failure scenarios to teach (predict → observe → explain)

- **CE uplink failure**: shut `Ethernet0/1` on a CE (IOL CLI). Check CE BGP
  table (`show ip bgp summary`, `show ip route bgp`), PE VRF BGP/route, remote
  PE paths, ping. Restore and verify. (Use a non-critical CE or be ready to
  restore; ensure your management path is not affected — CEs are only reachable
  via management, not the data link.)
- **PE failure/link failure**: shut a CE-facing interface on a PE (or a
  backbone link) — check BGP best path shifts, SRv6 SID/CEF changes, IS-IS
  ECMP, ping. Use a spare lab window or redeploy afterward.
- **RR failure**: shut BGP/IS-IS on one RR (or stop it) — observe clients
  drop from 3 to 2 BGP VPNv4 sessions but retain routes learned via the other
  two RRs (each RR has full table); check `show bgp vpnv4 unicast summary` on
  another RR and on a client. Explain why a single-RR design would be a single
  point of failure for control plane.
- **AS-loop experiment (design discussion / isolated lab)**: changing two CEs
  in one tenant to the same AS would cause each CE to reject the other's
  route; verify with `show ip bgp <prefix>` showing AS path loop and compare
  with the unique-AS baseline. Do not mutate the shared baseline unless you
  can restore; it is a great optional lab-copy exercise.

---

## 8. Troubleshooting runbook

### 8.1 Command ladder for "CE A cannot ping CE B" (VRF X)

| Layer | Command | Healthy expectation / what to look for |
| --- | --- | --- |
| CE local | CE: `show ip bgp summary`, `show ip route bgp` | eBGP neighbors Established; expected remote prefixes present with next hop on uplink |
| CE-PE link | PE: `show ipv4 interface brief`, `show running-config interface <intf>` (XR); CE: `show ip interface brief` | CE-facing interface up/up, correct `/30`, correct VRF |
| PE VRF BGP | PE: `show bgp vrf X summary`, `show bgp vrf X <prefix>` | eBGP CE neighbor Established; prefixes present; RD local `<rid>:<tenant>`; RT extended community matches |
| PE VRF RIB | PE: `show route vrf X ipv4 unicast` | Local CE routes via CE IPv4 next hop; remote routes via `fd00::N (nexthop in vrf default)` |
| VPNv4 session | PE/RR: `show bgp vpnv4 unicast summary` | Client: 3 RR sessions Established; RR: 35 neighbors Established |
| VPNv4 route | Originating PE: `show bgp vpnv4 unicast rd <RD> <prefix>`; RR: same | SRv6-VPN SID present; RT, AS path; RR reflection/originator; path exists |
| RT import | PE: `show bgp vrf X <prefix>` (is path imported? `imported` flag); compare global `vrf X` import/export RT; `show bgp vpnv4 unicast rd <remote-RD> <prefix>` | RT match both ends; path flagged `imported`; best path chosen as expected |
| next hop/locator | `show route ipv6 unicast fd00:100:N::/48`; `show isis ipv6 route` | Remote locator present in RIB via IS-IS; ECMP next hops |
| egress SID | Egress: `show segment-routing srv6 sid` | uDT4 for VRF exists `InUse`, owner `bgp-65000`, from correct locator |
| ingress CEF | Ingress: `show cef vrf X <prefix>` | `SRv6 Headend`, recursive via remote locator, `H.Encaps.Red SID-list {remote uDT4 SID}`, hashed interface |
| egress VRF | Egress: `show route vrf X <prefix>` | Connected/CE route exists via CE interface |
| reverse path | repeat from the other side | Both directions have valid paths; asymmetric failures caught here |
| data-plane packet | CE `ping`, XR `ping vrf X <ipv4>`? / from PE `ping` (use CE for L3VPN path; XR `ping vrf X ipv4 <addr>` syntax can be checked with `?` on the release) | Ping works; MTU/ACL/CEF drops checked if not |

### 8.2 Common faults → first checks

| Symptom | Likely cause | Check |
| --- | --- | --- |
| CE eBGP down | link/interface down, wrong IP/remote-AS, VRF binding missing on PE interface, IOL quirk | PE `show bgp vrf X summary`, `show interface`, CE `show ip bgp summary` |
| CE prefix not in VPNv4 | `redistribute connected` irrelevant for CE routes; route-policy in/out wrong; eBGP not Established; BGP VRF not configured | `show bgp vrf X`, `show bgp vpnv4 unicast rd <local-RD> <prefix>` on PE |
| VPNv4 session down | IPv6 loopback unreachable (IS-IS adj/locator), `update-source Loopback0` missing, wrong neighbor, `encapsulation-type srv6` missing | `ping ipv6 fd00::N`, `show isis neighbors`, `show bgp vpnv4 unicast summary`, `show bgp vpnv4 unicast neighbors <ip>` |
| Route in VPNv4 but not in VRF | RT mismatch import/export, RD/VRF missing, import policy | `show bgp vrf X` (look for imported flag), compare RT config both ends; `show bgp vpnv4 unicast rd <RD> <prefix>` |
| Route in VRF but ping fails | SRv6 SID/locator issue, CEF not SRv6 Headend, egress route missing, return path missing, CE-AS loop, MTU | `show cef vrf X <prefix>`, egress `show segment-routing srv6 sid`, egress `show route vrf X`, CE `show ip route bgp` / AS path, `show route ipv6 unicast <locator>` |
| Wrong/blackholed path on dual-homed CE | BGP best path changed (metric/AS path/local-pref), one side still old path; asymmetric failover | `show bgp vrf X <prefix>` on all PEs; compare metrics/next hops; `show cef vrf` on ingress and egress; check CE BGP best path both sides |
| Same subnet in another tenant not reachable (or leaking) | Expected isolation vs accidental RT leak; check VRFs | `show route vrf X` vs `show route vrf Y`; RTs; `show bgp vpnv4 unicast rd ...` |
| RR redundancy concern | Verify 3 sessions per client, 35 neighbors/RR, RR full mesh | `show bgp vpnv4 unicast summary` on client and RR |
| Wrong SID used | Dynamic SID changed after reload/config; stale assumption | `show segment-routing srv6 sid`, `show bgp vpnv4 unicast rd ...` (`SRv6-VPN SID`), `show cef vrf ...` (`H.Encaps.Red SID-list`) |

### 8.3 XR vs IOS-XE/IOL BGP command differences

| Purpose | XR (XRd) | IOS-XE/IOL (CEs, XE1) |
| --- | --- | --- |
| IPv4 BGP in VRF | `show bgp vrf X summary`, `show bgp vrf X <prefix>` | `show ip bgp vrf X summary`, `show ip bgp vrf X <prefix>` (CE has no VRF; `show ip bgp summary`) |
| VPNv4 | `show bgp vpnv4 unicast summary`, `show bgp vpnv4 unicast rd <RD> <prefix>` | platform/role-dependent; CEs don't run VPNv4 |
| BGP neighbors | `show bgp vpnv4 unicast neighbors <ip>`, `show bgp vrf X neighbors` | `show ip bgp summary`, `show ip bgp neighbors <ip>` |
| routes | `show route vrf X ipv4 unicast`, `show route ipv6 unicast` | `show ip route` / `show ip route vrf X` |
| CEF | `show cef vrf X <prefix>`, `show cef vrf X <prefix> detail` | no SRv6/CEF equivalent on IOL |

---

## 9. Hands-on exercises

1. **CE view.** On CE-UIO-1 run `show ip bgp summary` and
   `show ip bgp` (or `show ip bgp 10.10.0.2/32`): identify both PE neighbors,
   AS path(s), local preference, next hop, and why the primary (`10.255.1.2`)
   is installed. Repeat on a secondary-homed CE such as CE-NTNU-1 or
   CE-NGRID-OSL1.
2. **PE VRF view.** On OSL-CORE1-P1 run `show bgp vrf CUST-UIO summary`,
   `show bgp vrf CUST-UIO 10.10.0.2/32`, and
   `show route vrf CUST-UIO ipv4 unicast`. Identify: RD of the local VRF,
   source RDs of remote paths, RT, SID locator, next hops, best path, backup
   path, and which routes are local eBGP vs imported.
3. **RR view.** On OSL-CORE1-P1, pick any remote prefix/RD and run
   `show bgp vpnv4 unicast rd <RD> <prefix>`; find the three paths and explain
   the `Originator` and `Cluster list` fields. Then run
   `show bgp vpnv4 unicast summary` and count neighbors (35); compare with a
   non-RR PE (3).
4. **Originating PE view.** On OSL-CORE1-P2 run
   `show bgp vpnv4 unicast rd 10.0.255.2:103 10.10.0.2/32` and find
   `SRv6-VPN SID`, `Format`, `Extended community`, and AS path. Why is the
   local path best over the reflected path? Which neighbor is the originating
   CE?
5. **Isolation proof.** Run `show route vrf CUST-UIO ipv4 unicast` and
   `show route vrf CUST-NMBU ipv4 unicast` on the same PE. Both contain
   `10.10.0.1/32` (CE loopback) from different sites/VRFs. Show that they map
   to different remote PEs/SIDs and explain which fields keep them apart
   (RT, RD, VRF, SID). Then run `show route 10.10.0.1` (default VRF) and
   explain the empty result.
6. **Packet walkthrough.** Reproduce the six steps of §6 with live commands
   (CE-UIO-1 ping; OSL-CORE1-P1 `show route vrf`, `show bgp vrf
   ... detail`, `show cef vrf ...`; OSL-CORE1-P2 `show segment-routing srv6
   sid`, `show route vrf ...`). Write the SID you expect in each direction and
   verify.
7. **Dual-homing failover (supervised).** Shut CE-UIO-1's primary interface
   (`Ethernet0/1`) on a lab window or a class copy; watch:
   CE `show ip bgp summary`/`show ip route bgp` switch to `10.255.1.6`;
   remote CE ping continues (or briefly drops then recovers); `show route vrf
   CUST-UIO`/CEF on a remote PE for 10.10.0.1/32 changes next hop/SID once the
   secondary path is advertised/chosen. Restore the interface and verify
   return to primary. Record timings.
8. **RR loss (supervised).** On a lab copy, disable one RR (or shut its BGP
   process); verify remaining VPNv4 sessions and customer reachability; observe
   that RR is control-plane only (traffic already installed does not path
   through the RR). Restore.
9. **Design review question.** The dual-homed CE's traffic is controlled by
   the remote PE's BGP best-path selection, which uses IGP metric to the
   IPv6 next hop. If you changed IS-IS link metrics to reflect fiber latency,
   which customer flows would move? How would you verify before/after?
10. **AS-loop thought experiment.** Explain why two CEs in the same tenant
    sharing an AS would fail to exchange their loopbacks given the current PE
    config. What exact command on the CE would show the rejected route? What
    three configuration fixes exist (unique AS, `as-override`, `allowas-in`)?

---

## 10. Check yourself

1. What are the three RRs in this lab, why are there three, and how many BGP
   VPNv4 sessions does a client vs an RR show?
2. What is the difference between RD and RT? Which one must match for import?
   Which one makes overlapping prefixes unique in VPNv4?
3. What does `encapsulation-type srv6` do on a VPNv4 neighbor, and what
   replaces the MPLS VPN label in the advertisement?
4. Why do client PEs have `next-hop-self` on their sessions to RRs, while RRs
   do not? What would break if the RR rewrote the next hop?
5. What do `Originator` and `Cluster list` do? Which command output shows them
   in this lab?
6. Explain the two paths for 10.10.0.2/32 on OSL-CORE1-P1: why is one preferred
   over the other, and what BGP tie-breaker decides it?
7. Why does CE-UIO-1 show `10.10.0.2/32 via 10.255.1.2` while the same prefix
   on OSL-CORE1-P1 shows `via fd00::2 (nexthop in vrf default)`? What does
   `(nexthop in vrf default)` mean for resolution?
8. What does `show cef vrf CUST-UIO 10.10.0.2/32` tell you that
   `show route vrf CUST-UIO ipv4 unicast` does not? Name at least three lines
   and what each proves.
9. Why is every CE given a unique AS? What would happen to two CEs in the
   same tenant with the same AS, and what alternatives exist?
10. Name three things `redistribute connected` does and does not import into
    BGP in this lab. Why is `route-policy PASS` present?
11. Describe the failure signatures for: (a) RT import mismatch, (b) missing
    locator in IS-IS, (c) missing per-VRF SID, (d) missing `next-hop-self` on
    a client, (e) missing `redistribute connected`. For each: which command
    reveals it?
12. On OSL-CORE1-P1, what is the SID for CUST-UIO, and on OSL-CORE1-P2 what is
    the SID for CUST-UIO? Why are they different, and how do you find each
    from CLI? (Hint: `show segment-routing srv6 sid` and `show bgp`/`show cef`.)
